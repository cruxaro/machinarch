"""Integrity-tracked Parquet storage and bounded local analytical reads."""

import hashlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, cast

import duckdb
from pydantic import Field

from machinarch.config import ResourceLimits
from machinarch.telemetry.acquire import (
    ASSET,
    DATASET,
    MANIFEST_LIMIT,
    DatasetError,
    FileDigest,
    Manifest,
    hash_file,
    read_manifest,
    registry,
)
from machinarch.telemetry.metropt import (
    CHANNEL_NAMES,
    Ambiguity,
    clock_seconds,
    get_zone,
    logical_bytes,
)
from machinarch.telemetry.quality import BASE_COLUMNS, OUTPUT_COLUMNS, PhysicalRange

MAX_PARTS = 2048
MAX_PART_BYTES = 64 * 1024**2
MAX_ARTIFACT_BYTES = 512 * 1024**2
SPILL_MIB = 512
MAX_QUERY_ROWS = 1000
MAX_QUERY_SECONDS = 31 * 86400
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
OUTPUT_SQL_TYPES = (
    "BIGINT",
    "BIGINT",
    "VARCHAR",
    "BIGINT",
    "BOOLEAN",
    *("DOUBLE" for _ in CHANNEL_NAMES),
    *("UTINYINT" for _ in CHANNEL_NAMES),
    "BOOLEAN",
    "BOOLEAN",
    "BIGINT",
    "UTINYINT",
    "VARCHAR",
)


class Part(Manifest):
    file: Annotated[str, Field(pattern=r"^part-[0-9]{5}\.parquet$")]
    content: FileDigest
    rows: Annotated[int, Field(gt=0)]
    first_clock_s: int
    last_clock_s: int


class Normalized(Manifest):
    schema_version: Literal[1] = 1
    dataset: Literal["metropt3"] = DATASET
    asset: Literal["metropt3.train_apu"] = ASSET
    source: FileDigest
    timezone: str | None
    ambiguity: Ambiguity
    flatline_after: Annotated[int, Field(ge=2, le=100_000)]
    ranges: dict[str, PhysicalRange]
    parts: Annotated[list[Part], Field(min_length=1, max_length=MAX_PARTS)]
    rows: Annotated[int, Field(gt=0)]
    replay_sha256: Annotated[str, Field(pattern=DIGEST_PATTERN)]
    report: FileDigest
    annotations: FileDigest


@contextmanager
def engine(
    limits: ResourceLimits, spill: Path, files: Sequence[Path]
) -> Iterator[duckdb.DuckDBPyConnection]:
    with duckdb.connect(
        config={
            "threads": str(limits.max_workers),
            "memory_limit": f"{limits.max_memory_mib}MiB",
            "temp_directory": str(spill),
            "max_temp_directory_size": f"{SPILL_MIB}MiB",
            "autoload_known_extensions": "false",
            "autoinstall_known_extensions": "false",
            "allow_unsigned_extensions": "false",
            "preserve_insertion_order": "false",
        }
    ) as connection:
        connection.execute("SET allowed_paths = ?", [[str(path) for path in files]])
        connection.execute("SET enable_external_access = false")
        connection.execute("SET lock_configuration = true")
        yield connection


def normalized_dir(root: Path) -> Path:
    return registry(root / DATASET / "normalized")


def open_normalized(root: Path) -> tuple[Path, Normalized]:
    folder = normalized_dir(root)
    manifest = Normalized.model_validate_json(read_manifest(folder / "manifest.json"))
    if sum(part.content.bytes for part in manifest.parts) > MAX_ARTIFACT_BYTES:
        raise DatasetError("Parquet dataset exceeds its storage budget")
    for index, part in enumerate(manifest.parts):
        if part.file != part_name(index) or part.first_clock_s > part.last_clock_s:
            raise DatasetError("invalid registry part metadata")
        if index and part.first_clock_s < manifest.parts[index - 1].last_clock_s:
            raise DatasetError("registry parts are out of replay order")
        if hash_file(folder / part.file, MAX_PART_BYTES) != part.content:
            raise DatasetError(f"normalized part integrity mismatch: {part.file}")
    for file, expected in (
        ("report.json", manifest.report),
        ("annotations.json", manifest.annotations),
    ):
        if hash_file(folder / file, MANIFEST_LIMIT) != expected:
            raise DatasetError(f"manifest integrity mismatch: {file}")
    if sum(part.rows for part in manifest.parts) != manifest.rows:
        raise DatasetError("registry row count mismatch")
    return folder, manifest


def part_name(index: int) -> str:
    if not 0 <= index < MAX_PARTS:
        raise DatasetError("batch size exceeds the registry part count budget for this dataset")
    return f"part-{index:05d}.parquet"


def iter_replay(
    folder: Path, parts: Sequence[Part], limits: ResourceLimits
) -> Iterator[list[tuple[object, ...]]]:
    """Read verified parts in logical order without materializing the replay."""
    files = [folder / part.file for part in parts]
    previous: tuple[int, int] | None = None
    with TemporaryDirectory(prefix="machinarch-query-") as temp:
        with engine(limits, Path(temp) / "spill", files) as connection:
            for part, path in zip(parts, files, strict=True):
                connection.execute(
                    "SELECT * FROM read_parquet(?) ORDER BY clock_s, source_row", [str(path)]
                )
                schema = tuple((column[0], str(column[1])) for column in connection.description)
                if schema != tuple(zip(OUTPUT_COLUMNS, OUTPUT_SQL_TYPES, strict=True)):
                    raise DatasetError(f"Parquet schema mismatch: {part.file}")
                rows = 0
                while batch := connection.fetchmany(min(limits.max_batch_rows, 16_384)):
                    typed_batch = cast(list[tuple[object, ...]], batch)
                    for row in typed_batch:
                        clock, ordinal = row[3], row[0]
                        assert isinstance(clock, int) and isinstance(ordinal, int)
                        key = (clock, ordinal)
                        if (previous is not None and key <= previous) or not (
                            part.first_clock_s <= clock <= part.last_clock_s
                        ):
                            raise DatasetError("unstable replay order or part clock bounds")
                        previous = key
                    rows += len(batch)
                    yield typed_batch
                if rows != part.rows:
                    raise DatasetError(f"Parquet row count mismatch: {part.file}")


def replay_digest(folder: Path, parts: Sequence[Part], limits: ResourceLimits) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    for batch in iter_replay(folder, parts, limits):
        count += len(batch)
        for row in batch:
            digest.update(logical_bytes(row))
    return count, digest.hexdigest()


def verify_replay(folder: Path, manifest: Normalized, limits: ResourceLimits) -> tuple[int, str]:
    result = replay_digest(folder, manifest.parts, limits)
    if result != (manifest.rows, manifest.replay_sha256):
        raise DatasetError("logical replay integrity mismatch")
    return result


def query(
    folder: Path,
    manifest: Normalized,
    limits: ResourceLimits,
    start: str,
    end: str,
    channels: Sequence[str],
    limit: int,
    *,
    after: tuple[int, int] | None = None,
) -> list[dict[str, object]]:
    if (
        not channels
        or len(set(channels)) != len(channels)
        or not set(channels) <= set(CHANNEL_NAMES)
    ):
        raise DatasetError("query requires unique registered channels")
    if not 1 <= limit <= MAX_QUERY_ROWS:
        raise DatasetError(f"query limit must be in 1..{MAX_QUERY_ROWS}")
    zone = get_zone(manifest.timezone) if manifest.timezone is not None else None
    first = clock_seconds(start, zone, manifest.ambiguity)
    last = clock_seconds(end, zone, manifest.ambiguity)
    if not 0 < last - first <= MAX_QUERY_SECONDS:
        raise DatasetError("query must be an increasing half-open interval of at most 31 days")
    files = [
        folder / part.file
        for part in manifest.parts
        if part.first_clock_s < last and part.last_clock_s >= first
    ]
    if not files:
        return []
    columns = (
        *BASE_COLUMNS,
        "duplicate",
        "conflicting_duplicate",
        "gap_seconds",
        "flatline_mask",
        "regime",
        *(name for channel in channels for name in (channel, f"{channel}_quality")),
    )
    selected = ", ".join(f'"{column}"' for column in columns)
    predicate = " AND (clock_s > ? OR (clock_s = ? AND source_row > ?))" if after else ""
    parameters: list[object] = [[str(path) for path in files], first, last]
    if after is not None:
        parameters.extend((after[0], after[0], after[1]))
    parameters.append(limit)
    with TemporaryDirectory(prefix="machinarch-query-") as temp:
        with engine(limits, Path(temp) / "spill", files) as connection:
            connection.execute(
                f"SELECT {selected} FROM read_parquet(?) WHERE clock_s >= ? AND clock_s < ? "
                f"{predicate} ORDER BY clock_s, source_row LIMIT ?",
                parameters,
            )
            result: list[dict[str, object]] = []
            while batch := connection.fetchmany(min(limit, limits.max_batch_rows)):
                result.extend(dict(zip(columns, row, strict=True)) for row in batch)
            return result
