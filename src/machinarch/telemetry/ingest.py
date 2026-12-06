"""Bounded MetroPT-3 ingestion and atomic publication."""

import hashlib
import os
import platform
import sys
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict
from importlib.metadata import version
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, cast

import numpy as np
from pydantic import Field, JsonValue

from machinarch.config import ResourceLimits
from machinarch.telemetry.acquire import (
    ASSET,
    DATASET,
    MANIFEST_LIMIT,
    SOURCE,
    DatasetError,
    FileDigest,
    Manifest,
    hash_file,
    read_manifest,
    registry,
    staging,
    verify_raw,
    write_manifest,
)
from machinarch.telemetry.metropt import (
    CHANNELS,
    Ambiguity,
    Quality,
    Regime,
    SourceRow,
    get_zone,
    logical_bytes,
    source_rows,
)
from machinarch.telemetry.quality import (
    BASE_COLUMNS,
    MEASUREMENTS,
    OUTPUT_COLUMNS,
    ClockStats,
    OrderedQuality,
    PhysicalRange,
    measurement,
    physical_ranges,
)
from machinarch.telemetry.storage import (
    DIGEST_PATTERN,
    MAX_ARTIFACT_BYTES,
    MAX_PART_BYTES,
    Normalized,
    Part,
    engine,
    normalized_dir,
    part_name,
    replay_digest,
)

# Polars builds its native thread pool once, on first use.
os.environ.setdefault("POLARS_MAX_THREADS", "1")
import polars as pl  # noqa: E402

INPUT_COLUMNS = (*BASE_COLUMNS, *MEASUREMENTS, "invalid_token_sha256")
INPUT_TYPES = (
    pl.Int64,
    pl.Int64,
    pl.String,
    pl.Int64,
    pl.Boolean,
    *(pl.Float64 for _ in CHANNELS),
    *(pl.UInt8 for _ in CHANNELS),
    pl.String,
)
OUTPUT_TYPES = (*INPUT_TYPES[:-1], pl.Boolean, pl.Boolean, pl.Int64, pl.UInt8, pl.String)


class ImportOptions(Manifest):
    timezone: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    ambiguity: Ambiguity = "reject"
    flatline_after: Annotated[int, Field(ge=2, le=100_000)] = 60
    ranges: dict[str, PhysicalRange] = Field(default_factory=dict)
    revision: Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")] | None = None


class Note(Manifest):
    annotation_id: str
    source_report_id: str
    start_source: str
    end_source: str
    failure_source: str
    severity_source: str = "High stress"
    maintenance_source: str | None = None


class Annotations(Manifest):
    schema_version: Literal[1] = 1
    source: str = SOURCE
    source_timezone: None = None
    alignment: str = "unresolved_source_timezone"
    unlabeled: Literal["unknown"] = "unknown"
    notes: list[Note]


def annotations() -> Annotations:
    return Annotations(
        notes=[
            Note(
                annotation_id="air-leak-1",
                source_report_id="#1",
                start_source="4/18/2020 0:00",
                end_source="4/18/2020 23:59",
                failure_source="Air leak",
            ),
            Note(
                annotation_id="air-leak-2",
                source_report_id="#1",
                start_source="5/29/2020 23:30",
                end_source="5/30/2020 6:00",
                failure_source="Air Leak",
                maintenance_source="Maintenance on 30Apr at 12:00",
            ),
            Note(
                annotation_id="air-leak-3",
                source_report_id="#3",
                start_source="6/5/2020 10:00",
                end_source="6/7/2020 14:30",
                failure_source="Air Leak",
                maintenance_source="Maintenance on 8Jun at 16:00",
            ),
            Note(
                annotation_id="air-leak-4",
                source_report_id="#4",
                start_source="7/15/2020 14:30",
                end_source="7/15/2020 19:00",
                failure_source="Air Leak",
                maintenance_source="Maintenance on 16Jul at 00:00",
            ),
        ]
    )


class Report(Manifest):
    schema_version: Literal[1] = 1
    dataset: Literal["metropt3"] = DATASET
    asset: Literal["metropt3.train_apu"] = ASSET
    raw_csv: FileDigest
    archive: FileDigest
    source_rows: int
    normalized_rows: int
    source_channels: list[dict[str, str]]
    first_source_observation: str
    last_source_observation: str
    first_chronological_observation: str
    last_chronological_observation: str
    assumed_timezone: str | None
    ambiguity_policy: Ambiguity
    timestamps: dict[str, JsonValue]
    rows_with_missing_measurements: int
    rows_with_invalid_measurements: int
    quality_counts: dict[str, dict[str, int]]
    suspected_flatline_counts: dict[str, int]
    regimes: dict[str, int]
    annotation_alignment: str
    parquet_bytes: int
    parquet_parts: int
    logical_replay_sha256: Annotated[str, Field(pattern=DIGEST_PATTERN)]
    elapsed_seconds: float
    rows_per_second: float
    peak_process_rss_bytes: int | None
    platform: str
    machine: str
    python: str
    hardware: str
    dependencies: dict[str, str]
    commit_sha: str | None
    resources: ResourceLimits
    effective_batch_rows: int


def peak_rss() -> int | None:
    if sys.platform not in {"darwin", "linux"}:
        return None
    import resource

    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return raw if sys.platform == "darwin" else raw * 1024


def hardware() -> str:
    if sys.platform == "darwin":
        import subprocess

        result = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "hw.model", "machdep.cpu.brand_string", "hw.memsize"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if result.returncode == 0:
            return " / ".join(result.stdout.splitlines())
    return platform.processor() or platform.machine()


def parquet(
    path: Path,
    rows: list[tuple[object, ...]],
    columns: tuple[str, ...],
    types: tuple[type[pl.DataType], ...],
) -> FileDigest:
    dataframe = pl.DataFrame(rows, schema=list(zip(columns, types, strict=True)), orient="row")
    dataframe.write_parquet(path, compression="zstd", statistics=True)
    return hash_file(path, MAX_PART_BYTES)


def _parsed_batches(
    records: Iterator[SourceRow],
    options: ImportOptions,
    batch_size: int,
    stats: ClockStats,
) -> Iterator[list[tuple[object, ...]]]:
    previous: int | None = None
    for source_batch in batched(records, batch_size):
        clocks = np.asarray([row[3] for row in source_batch], dtype=np.int64)
        first = int(clocks[0]) if previous is None else previous
        deltas = np.diff(clocks, prepend=first)
        output: list[tuple[object, ...]] = []
        for row, numpy_delta in zip(source_batch, deltas, strict=True):
            ordinal, index, stamp, clock, tokens = row
            delta = int(numpy_delta)
            if previous is not None:
                stats.add(delta)
            previous = clock
            values, codes, invalid = [], [], []
            for channel, text in zip(CHANNELS, tokens, strict=True):
                value, code = measurement(
                    text, channel.kind == "digital", options.ranges.get(channel.name)
                )
                values.append(value)
                codes.append(int(code))
                if code not in {Quality.VALID, Quality.MISSING}:
                    invalid.append((channel.name, text))
            invalid_digest = (
                hashlib.sha256(logical_bytes(tuple(invalid))).hexdigest() if invalid else ""
            )
            output.append(
                (ordinal, index, stamp, clock, delta < 0, *values, *codes, invalid_digest)
            )
        yield output


def _interval_report(source: ClockStats, ordered: OrderedQuality) -> dict[str, JsonValue]:
    cadence = ordered.cadence
    distribution = ordered.intervals
    return {
        "source_clock_reversals": source.intervals[-1],
        "source_adjacent_equal_timestamps": source.intervals[0],
        "dominant_positive_interval_seconds": cadence,
        "chronological_delta_counts_seconds": {
            str(k): v for k, v in sorted(distribution.intervals.items())
        },
        "unlisted_positive_intervals": distribution.unlisted_positive_intervals,
        "duplicate_timestamps": ordered.duplicates,
        "conflicting_duplicate_observations": ordered.conflicts,
        "irregular_positive_intervals": (
            sum(
                count
                for delta, count in distribution.intervals.items()
                if delta > 0 and delta != cadence
            )
            + distribution.unlisted_positive_intervals
        ),
        "largest_observed_gap_seconds": distribution.largest_positive,
        "gap_count": ordered.gaps,
        "estimated_missing_observations_in_gaps": ordered.missing_estimate,
    }


def ingest(root: Path, limits: ResourceLimits, options: ImportOptions) -> Report:
    start = time.perf_counter()
    if pl.thread_pool_size() > limits.max_workers:
        raise DatasetError("Polars thread pool exceeds max_workers")
    batch_size = min(limits.max_batch_rows, 16_384, limits.max_memory_mib * 32)
    if options.timezone is None and options.ambiguity != "reject":
        raise DatasetError("DST ambiguity selection requires an explicit timezone")
    physical_ranges(options.ranges)
    zone = get_zone(options.timezone) if options.timezone is not None else None
    provenance = verify_raw(root)
    raw = registry(root / DATASET / "raw") / "source.csv"
    source_stats = ClockStats(Counter())
    parts: list[Part] = []
    digest = hashlib.sha256()
    rows, size = 0, 0
    first_source = last_source = first_ordered = last_ordered = ""
    with staging(normalized_dir(root)) as stage:
        with TemporaryDirectory(prefix="work-", dir=stage) as work_directory:
            work = Path(work_directory)
            scratch_files = []
            scratch_bytes = 0
            for index, batch in enumerate(
                _parsed_batches(
                    source_rows(raw, zone, options.ambiguity),
                    options,
                    batch_size,
                    source_stats,
                )
            ):
                if not rows:
                    first_source = str(batch[0][2])
                last_source = str(batch[-1][2])
                rows += len(batch)
                path = work / part_name(index)
                scratch_bytes += parquet(path, batch, INPUT_COLUMNS, INPUT_TYPES).bytes
                if scratch_bytes > MAX_ARTIFACT_BYTES:
                    raise DatasetError("input staging exceeds disk budget")
                scratch_files.append(path)
            if not rows:
                raise DatasetError("CSV has no observations")
            with engine(limits, work / "spill", scratch_files) as con:
                paths = [str(path) for path in scratch_files]
                con.execute("SELECT clock_s FROM read_parquet(?) ORDER BY clock_s", [paths])
                clock_stats = ClockStats(Counter())
                previous_clock: int | None = None
                while clock_batch := con.fetchmany(batch_size):
                    for (clock,) in clock_batch:
                        if previous_clock is not None:
                            clock_stats.add(clock - previous_clock)
                        previous_clock = clock
                ordered = OrderedQuality(clock_stats.cadence(), options.flatline_after)
                con.execute(
                    "SELECT * FROM read_parquet(?) ORDER BY clock_s, source_row",
                    [paths],
                )
                while source_batch := con.fetchmany(batch_size):
                    enriched = [ordered.apply(tuple(row)) for row in source_batch]
                    if not parts:
                        first_ordered = str(enriched[0][2])
                    last_ordered = str(enriched[-1][2])
                    for row in enriched:
                        digest.update(logical_bytes(row))
                    file = part_name(len(parts))
                    content = parquet(stage / file, enriched, OUTPUT_COLUMNS, OUTPUT_TYPES)
                    size += content.bytes
                    if size > MAX_ARTIFACT_BYTES:
                        raise DatasetError("normalized staging exceeds disk budget")
                    parts.append(
                        Part(
                            file=file,
                            content=content,
                            rows=len(enriched),
                            first_clock_s=cast(int, enriched[0][3]),
                            last_clock_s=cast(int, enriched[-1][3]),
                        )
                    )
        # Recheck the offline source after parsing to detect changes during import.
        if hash_file(raw, provenance.csv.bytes) != provenance.csv:
            raise DatasetError("CSV changed during import")
        notes = annotations()
        write_manifest(stage / "annotations.json", notes)
        logical_digest = digest.hexdigest()
        if replay_digest(stage, parts, limits) != (rows, logical_digest):
            raise DatasetError("published Parquet would change the logical replay")
        elapsed = time.perf_counter() - start
        report = Report(
            raw_csv=provenance.csv,
            archive=provenance.archive,
            source_rows=rows,
            normalized_rows=sum(part.rows for part in parts),
            source_channels=[asdict(c) for c in CHANNELS],
            first_source_observation=first_source,
            last_source_observation=last_source,
            first_chronological_observation=first_ordered,
            last_chronological_observation=last_ordered,
            assumed_timezone=options.timezone,
            ambiguity_policy=options.ambiguity,
            timestamps=_interval_report(source_stats, ordered),
            rows_with_missing_measurements=ordered.missing_rows,
            rows_with_invalid_measurements=ordered.invalid_rows,
            quality_counts={
                channel.name: {code.name.lower(): values[code] for code in Quality}
                for channel, values in zip(CHANNELS, ordered.validity, strict=True)
            },
            suspected_flatline_counts={
                channel.name: count
                for channel, count in zip(CHANNELS, ordered.flatlines, strict=False)
            },
            regimes={regime.value: ordered.regimes[regime] for regime in Regime},
            annotation_alignment=notes.alignment,
            parquet_bytes=size,
            parquet_parts=len(parts),
            logical_replay_sha256=logical_digest,
            elapsed_seconds=elapsed,
            rows_per_second=rows / elapsed,
            peak_process_rss_bytes=peak_rss(),
            platform=platform.platform(),
            machine=platform.machine(),
            python=platform.python_version(),
            hardware=hardware(),
            dependencies={
                name: version(name) for name in ("machinarch", "numpy", "polars", "duckdb")
            },
            commit_sha=options.revision,
            resources=limits,
            effective_batch_rows=batch_size,
        )
        write_manifest(stage / "report.json", report)
        manifest = Normalized(
            source=provenance.csv,
            rows=rows,
            parts=parts,
            timezone=options.timezone,
            ambiguity=options.ambiguity,
            flatline_after=options.flatline_after,
            ranges=options.ranges,
            replay_sha256=logical_digest,
            report=hash_file(stage / "report.json", MANIFEST_LIMIT),
            annotations=hash_file(stage / "annotations.json", MANIFEST_LIMIT),
        )
        write_manifest(stage / "manifest.json", manifest)
    return report


def read_options(
    ranges_file: Path | None,
    timezone: str | None,
    ambiguity: Ambiguity,
    flatline_after: int,
    revision: str | None,
) -> ImportOptions:
    from pydantic import TypeAdapter

    ranges = (
        {}
        if ranges_file is None
        else TypeAdapter(dict[str, PhysicalRange]).validate_json(
            read_manifest(registry(ranges_file))
        )
    )
    return ImportOptions(
        timezone=timezone,
        ambiguity=ambiguity,
        flatline_after=flatline_after,
        ranges=ranges,
        revision=revision,
    )
