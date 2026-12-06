"""Bounded, atomically published evidence bundles with strict inventory checks."""

import hashlib
import json
import platform
from dataclasses import asdict
from importlib.metadata import version
from itertools import islice
from pathlib import Path
from time import perf_counter
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, JsonValue, TypeAdapter

from machinarch.learning.artifacts import SHA, Commit
from machinarch.streaming.alarms import Alarm
from machinarch.streaming.contract import IncidentRecord, TelemetryFrame
from machinarch.streaming.controller import SEEK_DEADLINE, ServiceError, Session
from machinarch.streaming.engine import Cursor
from machinarch.telemetry.acquire import (
    DatasetError,
    FileDigest,
    Manifest,
    hash_file,
    read_manifest,
    registry,
    regular_file,
    staging,
    write_manifest,
)

MAX_ROWS = 512
MAX_EXPORT_BYTES = 1024 * 1024
METADATA_BYTES = 64 * 1024
MAX_EXPORTS = 32
FILES = {"incident.json", "telemetry.jsonl", "VERIFY.txt"}
Row = TypeAdapter(dict[str, JsonValue])


class Metadata(Manifest):
    version: Literal[1] = 1
    id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    session: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    generation: Annotated[int, Field(ge=1)]
    incident: IncidentRecord
    rows: Annotated[int, Field(ge=1, le=MAX_ROWS)]
    source_clock: Literal["source_local", "synthetic_utc"]
    provenance: dict[str, JsonValue]
    model_hashes: Annotated[dict[str, FileDigest], Field(max_length=12)]
    protocol_sha256: SHA
    configuration_sha256: SHA
    configuration: dict[str, JsonValue]
    annotation_assumption: str | None
    environment: dict[str, str]
    model_commit: Commit


class Inventory(Manifest):
    version: Literal[1] = 1
    files: Annotated[dict[str, FileDigest], Field(min_length=3, max_length=3)]


def verify(path: Path) -> Metadata:
    return _verify(registry(path), path.name)


def _verify(folder: Path, identity: str) -> Metadata:
    inventory = Inventory.model_validate_json(read_manifest(folder / "manifest.json"))
    if set(inventory.files) != FILES or {
        item.name for item in islice(folder.iterdir(), 5)
    } != FILES | {"manifest.json"}:
        raise DatasetError("unexpected evidence bundle inventory")
    if (
        sum(item.bytes for item in inventory.files.values()) > MAX_EXPORT_BYTES - METADATA_BYTES
        or (folder / "manifest.json").stat().st_size > METADATA_BYTES
        or inventory.files["incident.json"].bytes > METADATA_BYTES
    ):
        raise DatasetError("evidence bundle exceeds byte limit")
    for name, expected in inventory.files.items():
        if hash_file(folder / name, MAX_EXPORT_BYTES) != expected:
            raise DatasetError("evidence integrity mismatch")
    result = Metadata.model_validate_json(read_manifest(folder / "incident.json"))
    if (
        result.id != identity
        or hashlib.sha256(_configuration_bytes(result.configuration)).hexdigest()
        != result.configuration_sha256
    ):
        raise DatasetError("evidence identity or configuration hash mismatch")
    count = 0
    previous_position = 0
    with regular_file(folder / "telemetry.jsonl").open("rb") as rows:
        for line in rows:
            count += 1
            if count > result.rows or len(line) > 12 * 1024:
                raise DatasetError("evidence row limit exceeded")
            raw = Row.validate_json(line)
            if "sequence" in raw:
                raise DatasetError("unexpected delivery sequence in evidence")
            item = TelemetryFrame.model_validate_json(
                json.dumps({**raw, "sequence": 0}, allow_nan=False)
            )
            if (
                item.session_id != result.session
                or item.generation != result.generation
                or item.clock_basis != result.source_clock
                or item.position <= previous_position
                or not result.incident.start <= item.clock_s <= result.incident.end
                or not result.incident.first_row <= item.source_row <= result.incident.last_row
                or item.model_run != result.configuration.get("run")
                or item.threshold != result.configuration.get("threshold")
                or (item.score is None) != (item.score_unavailable_reason is not None)
            ):
                raise DatasetError("evidence row identity, order or validity mismatch")
            previous_position = item.position
    if count != result.rows:
        raise DatasetError("evidence row count mismatch")
    return result


def _configuration_bytes(settings: dict[str, JsonValue]) -> bytes:
    return json.dumps(settings, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def export(
    root: Path,
    session: Session,
    alarm: Alarm,
    generation: int,
    horizon: int,
) -> Metadata:
    started = perf_counter()
    folder = registry(root / "exports")
    if folder.exists() and len(list(islice(folder.iterdir(), MAX_EXPORTS))) >= MAX_EXPORTS:
        raise ServiceError("export_storage_exhausted", 507)
    identity = uuid4().hex
    cursor = Cursor(session.loaded, session.spec.partition, session.spec.scenario)
    loaded = session.loaded
    source: Literal["source_local", "synthetic_utc"] = (
        "source_local" if loaded.data.dataset == "metropt3" else "synthetic_utc"
    )
    provenance = (
        loaded.data.provenance.model_dump(mode="json")
        if loaded.data.provenance is not None
        else {
            "dataset": "synthetic",
            "classification": "sensor_or_acquisition_corruption"
            if session.spec.scenario
            else "synthetic_industrial_process",
        }
    )
    settings = Row.validate_python(
        {
            "dataset": loaded.data.dataset,
            "dataset_sha256": loaded.data.identity,
            "partition": session.spec.partition,
            "threshold": loaded.threshold,
            "alarm_policy": loaded.policy.model_dump(mode="json"),
            "resources": loaded.data.limits.model_dump(mode="json"),
            "cadence_seconds": loaded.cadence,
            "device": session.spec.device,
            "detector": loaded.model.kind.value,
            "run": loaded.run,
            "run_manifest": loaded.run_digest.model_dump(mode="json"),
            "scenario": session.spec.scenario.model_dump(mode="json")
            if session.spec.scenario
            else None,
        }
    )
    if loaded.data.provenance is not None:
        provenance["citation"] = (
            "Narjes Davari, Bruno Veloso, Rita Ribeiro and Joao Gama. MetroPT-3 Dataset. "
            "UCI Machine Learning Repository. DOI 10.24432/C5VW3R."
        )
        provenance["license_url"] = "https://creativecommons.org/licenses/by/4.0/"
    rows = 0
    try:
        with staging(folder / identity) as stage:
            path = stage / "telemetry.jsonl"
            written = 0
            with path.open("wb") as stream:
                for index in range(horizon):
                    if index % 32 == 0 and (
                        session.cancelled.is_set() or perf_counter() - started > SEEK_DEADLINE
                    ):
                        raise ServiceError("export_cancelled_or_expired")
                    frame = cursor.advance()
                    if frame is None:
                        break
                    item = frame.scored.observation
                    if (
                        item.clock < alarm.start
                        or not alarm.first_row <= item.source_row <= alarm.last_row
                    ):
                        continue
                    if item.clock > alarm.end:
                        if session.spec.scenario is not None:
                            continue
                        break
                    rows += 1
                    if rows > MAX_ROWS:
                        raise ServiceError("export_row_limit_exceeded", 413)
                    payload = session.payload(frame)
                    payload.pop("sequence")
                    payload["generation"] = generation
                    encoded = (
                        json.dumps(payload, allow_nan=False, separators=(",", ":")) + "\n"
                    ).encode()
                    written += len(encoded)
                    if written > MAX_EXPORT_BYTES - 2 * METADATA_BYTES:
                        raise ServiceError("export_byte_limit_exceeded", 413)
                    stream.write(encoded)
                    if item.source_row == alarm.last_row:
                        break
            if not rows:
                raise ServiceError("incident_evidence_unavailable")
            data = Metadata(
                id=identity,
                session=session.id,
                generation=generation,
                incident=IncidentRecord.model_validate(asdict(alarm)),
                rows=rows,
                source_clock=source,
                provenance=Row.validate_python(provenance),
                model_hashes=loaded.artifacts,
                protocol_sha256=loaded.protocol_hash,
                configuration_sha256=hashlib.sha256(_configuration_bytes(settings)).hexdigest(),
                configuration=settings,
                annotation_assumption=loaded.annotation,
                environment={
                    "python": platform.python_version(),
                    "platform": platform.platform(),
                    **{
                        name: version(name)
                        for name in ("machinarch", "numpy", "scikit-learn", "torch", "safetensors")
                    },
                },
                model_commit=loaded.commit,
            )
            write_manifest(stage / "incident.json", data)
            (stage / "VERIFY.txt").write_text(
                "Run machinarch incident verify <bundle-directory>.\n"
                "SHA-256 verifies content relative to a trusted manifest.\n"
                "MetroPT-3 source telemetry is CC BY 4.0. Credit UCI and the dataset authors.\n"
                "Citation and source URL are in incident.json for MetroPT-3.\n"
                "License text: https://creativecommons.org/licenses/by/4.0/\n"
                "Telemetry has been normalized and selected for the incident.\n",
                encoding="utf-8",
            )
            files = {name: hash_file(stage / name, MAX_EXPORT_BYTES) for name in FILES}
            if sum(item.bytes for item in files.values()) > MAX_EXPORT_BYTES - METADATA_BYTES:
                raise ServiceError("export_byte_limit_exceeded", 413)
            write_manifest(stage / "manifest.json", Inventory(files=files))
            _verify(stage, identity)
    finally:
        cursor.close()
    return verify(folder / identity)
