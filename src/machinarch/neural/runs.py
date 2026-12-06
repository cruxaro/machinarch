"""Atomic neural stages sharing the classical Parquet and alarm interfaces."""

import hashlib
import json
import time
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import uuid4

import numpy as np
from pydantic import Field, JsonValue

from machinarch.config import ResourceLimits
from machinarch.learning.artifacts import SHA, Commit
from machinarch.learning.detectors import DetectorId
from machinarch.learning.metrics import Incident, Timeline, calibrate, incidents
from machinarch.learning.pipeline import Data, ScoringRecord, read_scores, score_partition
from machinarch.learning.protocol import DatasetKind, frozen_protocol
from machinarch.learning.runs import ANNOTATION_ASSUMPTION, _real_events, run_dir
from machinarch.learning.synthetic import CADENCE, events
from machinarch.neural import artifacts
from machinarch.neural.metrics import event_timing, synthetic_metrics
from machinarch.neural.model import CPU_ATOL, CPU_RTOL, NeuralModel, execution
from machinarch.neural.protocol import (
    EXPERIMENT_SHA256,
    Device,
    Experiment,
    FreshData,
    Seed,
)
from machinarch.neural.training import Trace, fit_model
from machinarch.telemetry.acquire import (
    MANIFEST_LIMIT,
    DatasetError,
    FileDigest,
    Manifest,
    hash_file,
    read_manifest,
    registry,
    staging,
    write_manifest,
)
from machinarch.telemetry.ingest import hardware

Threshold = Annotated[float, Field(ge=0, allow_inf_nan=False)] | None


class NeuralRun(Manifest):
    version: Literal[1] = 1
    run: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    dataset: DatasetKind
    dataset_sha256: SHA
    experiment_sha256: SHA
    commit_sha: Commit
    training_seed: Seed
    device: Device
    cadence_seconds: Annotated[int, Field(ge=1, le=240)]
    fit_counts: dict[str, int]
    monitor_counts: dict[str, int]
    fit_data_sha256: SHA
    monitor_data_sha256: SHA
    fit_last_clock_s: int
    monitor_first_clock_s: int
    trace: Trace
    latency_ms: dict[str, float]
    artifact_bytes: Annotated[int, Field(ge=1, le=1048576)]
    artifact: FileDigest
    validation: FileDigest
    provenance: FileDigest
    calibration: FileDigest
    frozen_experiment: FileDigest
    annotation_assumption: str | None
    hardware: str
    resources: ResourceLimits


class Calibration(Manifest):
    threshold: Threshold
    detail: dict[str, JsonValue]


class HeldOut(Manifest):
    version: Literal[1] = 1
    run_manifest: FileDigest
    score_manifest: FileDigest
    test_identity: SHA


class Evaluation(Manifest):
    version: Literal[1] = 1
    run: str
    dataset: DatasetKind
    test_identity: SHA
    holdout: Literal["original", "fresh"]
    training_seed: Seed
    scored_rows: int
    unscorable_rows: int
    observed_days: float
    incidents: int
    incidents_per_observed_day: float | None
    exceeds_validation_budget: bool | None
    annotation_policy: str
    metrics: dict[str, JsonValue]
    score: ScoringRecord


def _digest(path: Path) -> FileDigest:
    return hash_file(path, MANIFEST_LIMIT)


def read_run(root: Path, identity: str) -> tuple[Path, NeuralRun]:
    folder = run_dir(root, identity)
    meta = NeuralRun.model_validate_json(read_manifest(folder / "neural.json"))
    if meta.run != identity or meta.experiment_sha256 != EXPERIMENT_SHA256:
        raise DatasetError("neural run does not match the frozen experiment")
    for name, expected in (
        ("experiment.json", meta.frozen_experiment),
        ("calibration.json", meta.calibration),
        ("validation.json", meta.validation),
        ("provenance.json", meta.provenance),
    ):
        if _digest(folder / name) != expected:
            raise DatasetError(f"neural run digest mismatch: {name}")
    return folder, meta


def is_neural(root: Path, run: str) -> bool:
    return (run_dir(root, run) / "neural.json").is_file()


def _calibration(folder: Path) -> Calibration:
    return Calibration.model_validate_json(read_manifest(folder / "calibration.json"))


def load_model(folder: Path, meta: NeuralRun, frozen: Experiment) -> NeuralModel:
    return artifacts.load(
        folder / "model",
        frozen,
        expected_meta=meta.artifact,
        dataset=meta.dataset_sha256,
        fit_digest=meta.fit_data_sha256,
        monitor_digest=meta.monitor_data_sha256,
        seed=meta.training_seed,
        device=meta.device,
        commit=meta.commit_sha,
    )


def train(
    root: Path,
    data: Data,
    frozen: Experiment,
    seed: Seed,
    device: Device,
    commit: str,
    exploratory: bool,
) -> str:
    if isinstance(data, FreshData):
        raise DatasetError("the fresh synthetic holdout is reserved for scoring")
    if exploratory and data.dataset != "metropt3":
        raise DatasetError("source-clock matching only applies to MetroPT-3")
    identity = uuid4().hex
    with staging(run_dir(root, identity)) as stage:
        model, prepared, trace = fit_model(data, frozen, seed, device)
        saved = artifacts.save(
            stage / "model", model, frozen, prepared, data.identity, seed, device, commit
        )
        expected = _digest(stage / "model" / "artifact.json")
        with execution(device, frozen.threads):
            before = time.perf_counter()
            restored = artifacts.load(
                stage / "model",
                frozen,
                expected_meta=expected,
                dataset=data.identity,
                fit_digest=prepared.fit_sha256,
                monitor_digest=prepared.monitor_sha256,
                seed=seed,
                device=device,
                commit=commit,
            )
            latency = restored.latency(time.perf_counter() - before)
            probes = prepared.fit[: min(32, frozen.infer_batch)]
            np.testing.assert_allclose(
                model.residuals(probes), restored.residuals(probes), rtol=CPU_RTOL, atol=CPU_ATOL
            )
            validation = score_partition(
                data, "validation", prepared.cadence, [], stage / "validation", temporal=restored
            )
        values = read_scores(stage / "validation", validation, [DetectorId.TCN])
        timeline = Timeline(
            values.clocks,
            values.values[DetectorId.TCN],
            prepared.cadence,
            int(prepared.cadence * data.protocol.gap_factor),
        )
        calibration = calibrate(timeline, data.protocol.alarm, data.protocol.quantiles)
        write_manifest(
            stage / "calibration.json",
            Calibration(
                threshold=cast(float | None, calibration["threshold"]),
                detail=calibration,
            ),
        )
        write_manifest(stage / "experiment.json", frozen)
        write_manifest(stage / "validation.json", validation)
        if data.provenance is not None:
            write_manifest(stage / "provenance.json", data.provenance)
        else:
            (stage / "provenance.json").write_text(
                json.dumps(
                    {
                        "dataset": "synthetic",
                        "generator": "unchanged_m2_process_v1",
                        "seeds": data.protocol.synthetic_seeds,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
        write_manifest(
            stage / "neural.json",
            NeuralRun(
                run=identity,
                dataset=data.dataset,
                dataset_sha256=data.identity,
                experiment_sha256=EXPERIMENT_SHA256,
                commit_sha=commit,
                training_seed=seed,
                device=device,
                cadence_seconds=prepared.cadence,
                fit_counts=prepared.fit_counts,
                monitor_counts=prepared.monitor_counts,
                fit_data_sha256=prepared.fit_sha256,
                monitor_data_sha256=prepared.monitor_sha256,
                fit_last_clock_s=prepared.fit_last_clock_s,
                monitor_first_clock_s=prepared.monitor_first_clock_s,
                trace=trace,
                latency_ms=latency,
                artifact_bytes=saved.weights.bytes,
                artifact=expected,
                validation=_digest(stage / "validation.json"),
                provenance=_digest(stage / "provenance.json"),
                calibration=_digest(stage / "calibration.json"),
                frozen_experiment=_digest(stage / "experiment.json"),
                annotation_assumption=ANNOTATION_ASSUMPTION if exploratory else None,
                hardware=hardware(),
                resources=data.limits,
            ),
        )
    return identity


def claim(root: Path, key: str, signature: dict[str, JsonValue]) -> None:
    """Bind an independent M3 test namespace without editing the M2 ledger."""
    entry = registry(root / ".held-out-m3" / hashlib.sha256(key.encode()).hexdigest())
    digest = hashlib.sha256(
        json.dumps(signature, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    try:
        with staging(entry) as pending:
            (pending / "policy.json").write_text(
                json.dumps({"sha256": digest}) + "\n", encoding="utf-8"
            )
    except (DatasetError, FileExistsError):
        if json.loads(read_manifest(entry / "policy.json")) != {"sha256": digest}:
            raise DatasetError(
                "held-out comparison is already bound to another frozen model or policy"
            ) from None


def _score_suffix(fresh: bool) -> str:
    return "scored-fresh" if fresh else "scored"


def score(
    root: Path, identity: str, data: Data, frozen: Experiment, device: Device
) -> ScoringRecord:
    folder, meta = read_run(root, identity)
    fresh = isinstance(data, FreshData)
    if (
        meta.dataset != data.dataset
        or meta.device != device
        or (not fresh and data.identity != meta.dataset_sha256)
        or (fresh and meta.dataset_sha256 != frozen.classical_protocol_sha256)
    ):
        raise DatasetError("neural test dataset or explicit device differs from the calibrated run")
    calibration = _calibration(folder)
    with staging(folder / _score_suffix(fresh)) as stage, execution(device, frozen.threads):
        model = load_model(folder, meta, frozen)
        record = artifacts.NeuralArtifact.model_validate_json(
            read_manifest(folder / "model" / "artifact.json")
        )
        claim(
            root,
            f"{data.identity}:tcn:{meta.training_seed}:{device}",
            {
                "experiment": EXPERIMENT_SHA256,
                "weights": record.weights.sha256,
                "normalization": record.normalization.model_dump(mode="json"),
                "fit": meta.fit_data_sha256,
                "monitor": meta.monitor_data_sha256,
                "threshold": calibration.threshold,
                "policy": data.protocol.alarm.model_dump(mode="json"),
            },
        )
        scores = score_partition(
            data, "test", meta.cadence_seconds, [], stage / "test", temporal=model
        )
        read_scores(stage / "test", scores, [DetectorId.TCN])
        write_manifest(stage / "score.json", scores)
        write_manifest(
            stage / "integrity.json",
            HeldOut(
                run_manifest=_digest(folder / "neural.json"),
                score_manifest=_digest(stage / "score.json"),
                test_identity=data.identity,
            ),
        )
    return scores


def read_scored(folder: Path, fresh: bool) -> tuple[Path, ScoringRecord, HeldOut]:
    target = registry(folder / _score_suffix(fresh))
    integrity = HeldOut.model_validate_json(read_manifest(target / "integrity.json"))
    if (
        _digest(folder / "neural.json") != integrity.run_manifest
        or _digest(target / "score.json") != integrity.score_manifest
    ):
        raise DatasetError("neural score manifest integrity mismatch")
    scores = ScoringRecord.model_validate_json(read_manifest(target / "score.json"))
    if scores.partition.phase != "test":
        raise DatasetError("neural evaluation requires a held-out score partition")
    return target, scores, integrity


def evaluate(root: Path, identity: str, fresh: bool = False) -> Evaluation:
    folder, meta = read_run(root, identity)
    target, manifest, integrity = read_scored(folder, fresh)
    base = frozen_protocol()
    cutoff = _calibration(folder).threshold
    data = read_scores(target / "test", manifest, [DetectorId.TCN])
    timeline = Timeline(
        data.clocks,
        data.values[DetectorId.TCN],
        meta.cadence_seconds,
        int(meta.cadence_seconds * base.gap_factor),
    )
    alarms = incidents(timeline, cutoff, base.alarm)
    if meta.dataset == "synthetic":
        start, _ = base.synthetic.bounds("test")
        first, last = base.synthetic_vus_slice
        metric = synthetic_metrics(
            timeline,
            alarms,
            events(base, "test"),
            (start + first * CADENCE, start + last * CADENCE),
            base.synthetic_vus_max_buffer,
        )
        policy = "synthetic_ground_truth"
    else:
        metric = {"authoritative_event_accuracy": None, "average_precision": None, "vus_pr": None}
        policy = meta.annotation_assumption or "source_clock_and_endpoint_unresolved"
        if meta.annotation_assumption is not None:
            metric["conditional_source_local"] = event_timing(
                timeline, alarms, _real_events(base, "test")
            )
    eligible = int(np.isfinite(timeline.scores).sum())
    exposure = timeline.exposure()
    rate = len(alarms) / exposure if exposure else None
    result = Evaluation(
        run=identity,
        dataset=meta.dataset,
        test_identity=integrity.test_identity,
        holdout="fresh" if fresh else "original",
        training_seed=meta.training_seed,
        scored_rows=eligible,
        unscorable_rows=len(timeline.scores) - eligible,
        observed_days=exposure,
        incidents=len(alarms),
        incidents_per_observed_day=rate,
        exceeds_validation_budget=rate > base.alarm.incidents_per_day if rate is not None else None,
        annotation_policy=policy,
        metrics=metric,
        score=manifest,
    )
    with staging(folder / ("evaluation-fresh" if fresh else "evaluation")) as stage:
        write_manifest(stage / "report.json", result)
        report = metrics_records(alarms)
        if len(report) > MANIFEST_LIMIT:
            raise DatasetError("neural incidents exceed their storage budget")
        (stage / "incidents.json").write_text(report + "\n", encoding="utf-8")
        write_manifest(
            stage / "integrity.json",
            EvaluationIntegrity(
                report=_digest(stage / "report.json"),
                incidents=_digest(stage / "incidents.json"),
            ),
        )
    return result


def metrics_records(alarms: list[Incident]) -> str:
    from machinarch.learning.metrics import records

    return json.dumps(records(alarms), allow_nan=False, indent=2)


class EvaluationIntegrity(Manifest):
    report: FileDigest
    incidents: FileDigest


def inspect(root: Path, identity: str) -> dict[str, JsonValue]:
    folder, meta = read_run(root, identity)
    details: dict[str, JsonValue] = {
        "run": meta.model_dump(mode="json"),
        "calibration": _calibration(folder).model_dump(mode="json"),
    }
    for name in ("evaluation", "evaluation-fresh"):
        stage = registry(folder / name)
        if not stage.exists():
            continue
        integrity = EvaluationIntegrity.model_validate_json(read_manifest(stage / "integrity.json"))
        if (
            _digest(stage / "report.json") != integrity.report
            or _digest(stage / "incidents.json") != integrity.incidents
        ):
            raise DatasetError("neural evaluation integrity mismatch")
        details[name] = Evaluation.model_validate_json(
            read_manifest(stage / "report.json")
        ).model_dump(mode="json")
    return details


class ComparisonIntegrity(Manifest):
    comparison: FileDigest
    fresh_classical: FileDigest | None


def write_comparison_integrity(folder: Path, fresh: bool) -> None:
    write_manifest(
        folder / "integrity.json",
        ComparisonIntegrity(
            comparison=_digest(folder / "comparison.json"),
            fresh_classical=_digest(folder / "fresh-classical.json") if fresh else None,
        ),
    )
