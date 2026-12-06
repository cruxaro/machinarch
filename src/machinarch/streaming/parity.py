"""Read-only comparison against the accepted score and incident artifacts."""

import hashlib
from dataclasses import asdict, dataclass
from itertools import islice
from math import isclose
from time import perf_counter

import numpy as np
import polars as pl
from pydantic import JsonValue, TypeAdapter

from machinarch.learning import runs as classical
from machinarch.learning.metrics import Incident, records
from machinarch.learning.pipeline import MAX_SCORE_PART_BYTES, _digest_frame, _frame
from machinarch.neural import runs as neural
from machinarch.neural.model import NeuralModel
from machinarch.streaming.engine import Cursor, scored_columns
from machinarch.streaming.registry import Loaded, offline
from machinarch.telemetry.acquire import DatasetError, hash_file, read_manifest
from machinarch.telemetry.ingest import peak_rss

NEURAL_ATOL = 2e-6
NEURAL_RTOL = 2e-5
CLASSICAL_ATOL = 1e-10
CLASSICAL_RTOL = 1e-12


@dataclass
class Differences:
    discrete: int = 0
    out_of_tolerance: int = 0
    threshold_crossings: int = 0
    absolute_max: float = 0
    exact_float_mismatches: int = 0


def accepted_incidents(loaded: Loaded) -> JsonValue:
    folder = loaded.folder
    if isinstance(loaded.model, NeuralModel):
        if "evaluation" not in neural.inspect(folder.parent, loaded.run):
            raise DatasetError("accepted neural incident evidence is unavailable")
        path = folder / "evaluation/incidents.json"
    else:
        _, meta = classical.read_run(folder.parent, loaded.run)
        if "evaluation" not in classical.report_bundle(folder, meta):
            raise DatasetError("accepted classical incident evidence is unavailable")
        path = folder / "evaluation" / f"{loaded.model.kind.value}-incidents.json"
    return TypeAdapter(JsonValue).validate_json(read_manifest(path))


def compare(loaded: Loaded, batch_rows: int | None = None) -> dict[str, object]:
    folder, record, detectors = offline(loaded)
    expected_incidents = accepted_incidents(loaded)
    cursor = Cursor(loaded, batch_rows=batch_rows)
    actual_alarms: list[Incident] = []
    selected = loaded.model.kind
    reference_digest, digest, projected = hashlib.sha256(), hashlib.sha256(), hashlib.sha256()
    started = perf_counter()
    atol, rtol = (
        (NEURAL_ATOL, NEURAL_RTOL)
        if isinstance(loaded.model, NeuralModel)
        else (CLASSICAL_ATOL, CLASSICAL_RTOL)
    )
    differences = Differences()

    def track_incidents() -> None:
        for alarm in cursor.finished:
            actual_alarms.append(Incident(alarm.start, alarm.end, alarm.segment))

    if sum(part.rows for part in record.parts) != record.partition.rows:
        raise DatasetError("offline score partition row accounting disagrees")
    try:
        for index, part in enumerate(record.parts):
            path = folder / part.file
            if (
                part.file != f"scores-{index:05d}.parquet"
                or hash_file(path, MAX_SCORE_PART_BYTES) != part.digest
            ):
                raise DatasetError("accepted score part failed integrity verification")
            expected = pl.read_parquet(path)
            _digest_frame(reference_digest, expected, detectors)
            _digest_frame(projected, expected, [selected])
            features = []
            values = []
            for prior in islice(
                expected.select(
                    "source_row",
                    "clock_s",
                    "regime",
                    "flatline_mask",
                    "feature_reason",
                    selected.value,
                    f"{selected.value}_reason",
                ).iter_rows(),
                part.rows + 1,
            ):
                frame = cursor.advance()
                if frame is None:
                    raise DatasetError("stream ended before accepted offline scores")
                current = scored_columns(frame.scored)
                differences.discrete += current[:5] != prior[:5] or current[-1] != prior[-1]
                value = frame.scored.score
                expected_value = prior[-2]
                if (value is None) != (expected_value is None):
                    differences.discrete += 1
                if value is not None and expected_value is not None:
                    differences.exact_float_mismatches += value != expected_value
                    differences.absolute_max = max(
                        differences.absolute_max, abs(value - expected_value)
                    )
                    differences.out_of_tolerance += not isclose(
                        value, expected_value, abs_tol=atol, rel_tol=rtol
                    )
                    if loaded.threshold is not None:
                        differences.threshold_crossings += (value > loaded.threshold) != (
                            expected_value > loaded.threshold
                        )
                for alarm in frame.incidents:
                    if alarm.state == "finalized":
                        actual_alarms.append(Incident(alarm.start, alarm.end, alarm.segment))
                features.append(frame.scored.feature)
                values.append(value if value is not None else np.nan)
            if len(features) != part.rows:
                raise DatasetError("accepted score part row count disagrees")
            _digest_frame(
                digest,
                _frame(
                    tuple(features),
                    {selected: np.asarray(values)},
                    [loaded.model],
                ),
                [selected],
            )
        if cursor.advance() is not None:
            raise DatasetError("stream contains additional rows beyond the offline partition")
        track_incidents()
    finally:
        cursor.close()

    elapsed = perf_counter() - started
    if reference_digest.hexdigest() != record.logical_score_sha256:
        raise DatasetError("accepted offline logical score digest differs")
    incidents_equal = records(actual_alarms) == expected_incidents
    return {
        "run": loaded.run,
        "dataset": loaded.data.dataset,
        "detector": selected.value,
        "rows": cursor.position,
        "scored": cursor.scored,
        "unscorable": cursor.unscorable,
        "failures": cursor.failures,
        "tolerances": {"abs": atol, "rel": rtol},
        "differences": asdict(differences),
        "finalized_incidents": len(actual_alarms),
        "incidents_equal": incidents_equal,
        "parity": not (
            differences.discrete
            or differences.out_of_tolerance
            or differences.threshold_crossings
            or not incidents_equal
        ),
        "streaming_sha256": digest.hexdigest(),
        "accepted_projected_sha256": projected.hexdigest(),
        "accepted_manifest_sha256": record.logical_score_sha256,
        "seconds_including_reference_comparison": elapsed,
        "rows_per_second_including_reference_comparison": cursor.position / elapsed,
        "model_and_dataset_init_seconds": loaded.load_seconds,
        "model_init_seconds": loaded.model_load_seconds,
        "peak_process_rss_bytes": peak_rss(),
    }
