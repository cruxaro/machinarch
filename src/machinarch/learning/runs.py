"""Atomic calibration, held-out scoring, and experiment registry."""

import hashlib
import json
import platform
import re
import time
from collections import Counter
from pathlib import Path
from typing import Annotated, Final, Literal, cast
from uuid import uuid4

import numpy as np
from pydantic import Field, JsonValue
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]

from machinarch.config import ResourceLimits
from machinarch.learning.artifacts import (
    SHA,
    Artifact,
    Commit,
    dependencies,
    export,
    fingerprints,
    load,
)
from machinarch.learning.detectors import CLASSICAL, REFERENCES, DetectorId, Model, fit
from machinarch.learning.features import FEATURES, SCHEMA_HASH
from machinarch.learning.metrics import (
    Timeline,
    calibrate,
    incidents,
    match_events,
    records,
    reliable_metrics,
)
from machinarch.learning.pipeline import (
    REGIMES,
    Data,
    PartitionRecord,
    Scores,
    ScoringRecord,
    partition_metrics,
    prepare_training,
    read_scores,
    score_partition,
)
from machinarch.learning.protocol import (
    PROTOCOL_SHA256,
    AlarmPolicy,
    DatasetKind,
    Partition,
    Protocol,
    frozen_protocol,
)
from machinarch.learning.synthetic import CADENCE, Event, events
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
from machinarch.telemetry.ingest import annotations, hardware, peak_rss
from machinarch.telemetry.metropt import clock_seconds

RUN_ID = re.compile(r"[0-9a-f]{32}")
ANNOTATION_ASSUMPTION: Final = "metropt3-same-source-civil-clock-inclusive-end-minute-v1"


class Run(Manifest):
    version: Literal[1] = 1
    run: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    dataset: DatasetKind
    dataset_sha256: SHA
    protocol_sha256: SHA
    feature_schema_sha256: SHA
    feature_names: tuple[str, ...]
    commit_sha: Commit
    cadence_seconds: Annotated[int, Field(ge=1, le=3600)]
    alarm_policy: AlarmPolicy
    detectors: Annotated[list[DetectorId], Field(min_length=1, max_length=6)]
    train: PartitionRecord
    validation: FileDigest
    calibration: FileDigest
    model_meta: dict[str, FileDigest]
    assets: dict[str, FileDigest]
    training_seconds: float
    fit_seconds_by_detector: dict[str, float]
    model_bytes: dict[str, int]
    samples_by_detector: dict[str, dict[str, int]]
    resources: ResourceLimits
    environment: dict[str, str]
    training_peak_rss_bytes: int | None
    exploratory_annotation_assumption: (
        Literal["metropt3-same-source-civil-clock-inclusive-end-minute-v1"] | None
    )


class Calibration(Manifest):
    version: Literal[1] = 1
    details: dict[str, dict[str, JsonValue]]
    thresholds: dict[str, Annotated[float, Field(ge=0, allow_inf_nan=False)] | None]


class TestIntegrity(Manifest):
    version: Literal[1] = 1
    run: FileDigest
    score: FileDigest


class Evaluation(Manifest):
    version: Literal[1] = 1
    run: str
    dataset: DatasetKind
    annotation_alignment: str
    test: PartitionRecord
    scoring_seconds: float
    scoring_rows_per_second: float
    scoring_peak_rss_bytes: int | None
    logical_score_sha256: SHA
    score_parquet_bytes: int
    common_scored_rows: int
    detectors: dict[str, dict[str, JsonValue]]


def run_dir(root: Path, run: str) -> Path:
    if not RUN_ID.fullmatch(run):
        raise DatasetError("invalid run identifier")
    return registry(root / run)


def read_run(root: Path, run: str) -> tuple[Path, Run]:
    folder = run_dir(root, run)
    metadata = Run.model_validate_json(read_manifest(folder / "run.json"))
    keys = {kind.value for kind in metadata.detectors}
    if (
        metadata.run != run
        or metadata.protocol_sha256 != PROTOCOL_SHA256
        or metadata.feature_schema_sha256 != SCHEMA_HASH
        or metadata.feature_names != FEATURES
        or len(keys) != len(metadata.detectors)
        or keys != metadata.model_meta.keys()
        or set(metadata.assets) != {"protocol.json", "provenance.json", "data-reference.json"}
    ):
        raise DatasetError("run manifest has incompatible identifiers or schema")
    for name, expected in metadata.assets.items():
        if hash_file(folder / name, MANIFEST_LIMIT) != expected:
            raise DatasetError(f"run snapshot integrity mismatch: {name}")
    return folder, metadata


def _controls(folder: Path, metadata: Run) -> Calibration:
    if (
        hash_file(folder / "validation.json", MANIFEST_LIMIT) != metadata.validation
        or hash_file(folder / "calibration.json", MANIFEST_LIMIT) != metadata.calibration
    ):
        raise DatasetError("validation or calibration snapshot changed")
    calibration = Calibration.model_validate_json(read_manifest(folder / "calibration.json"))
    if calibration.thresholds.keys() != {kind.value for kind in metadata.detectors}:
        raise DatasetError("calibration does not match run detectors")
    return calibration


def load_models(folder: Path, metadata: Run, protocol: Protocol) -> list[Model]:
    return [
        load(
            folder / kind.value,
            protocol,
            training_hash=metadata.train.logical_input_sha256,
            commit=metadata.commit_sha,
            detector=kind,
            expected_meta=metadata.model_meta[kind.value],
        )
        for kind in metadata.detectors
    ]


def _probe_model(original: Model, reloaded: Model, protocol: Protocol) -> None:
    rng = np.random.default_rng(protocol.seed)
    values = rng.normal(size=(12, len(FEATURES)))
    residuals = rng.normal(size=(12, 7))
    ordinals = np.arange(12, dtype=np.int64)
    if original.samples != reloaded.samples:
        raise DatasetError("detector training support changed after reload")
    for regime in original.samples:
        a, _ = original.batch(regime, values, residuals, ordinals)
        b, _ = reloaded.batch(regime, values, residuals, ordinals)
        assert a is not None and b is not None
        np.testing.assert_allclose(a, b, rtol=0, atol=1e-12)


def _real_events(protocol: Protocol, stage: Partition) -> tuple[Event, ...]:
    begin, end = protocol.metropt3.bounds(stage)
    return tuple(
        Event(note.annotation_id, clock_seconds(start), clock_seconds(stop) + 60)
        for note, (start, stop) in zip(
            annotations().notes,
            (
                ("2020-04-18T00:00:00", "2020-04-18T23:59:00"),
                ("2020-05-29T23:30:00", "2020-05-30T06:00:00"),
                ("2020-06-05T10:00:00", "2020-06-07T14:30:00"),
                ("2020-07-15T14:30:00", "2020-07-15T19:00:00"),
            ),
            strict=True,
        )
        if begin <= clock_seconds(start) and clock_seconds(stop) < end
    )


def train(
    root: Path,
    data: Data,
    detectors: list[DetectorId],
    policy: AlarmPolicy,
    commit: str,
    exploratory: bool = False,
) -> str:
    if exploratory and data.dataset != "metropt3":
        raise DatasetError("source-clock matching only applies to MetroPT-3")
    if not detectors or len(set(detectors)) != len(detectors):
        raise DatasetError("detector list must be nonempty and unique")
    protocol = data.protocol
    identity = uuid4().hex
    started = time.perf_counter()
    with staging(run_dir(root, identity)) as stage, threadpool_limits(limits=1):
        cadence, training, sample = prepare_training(data)
        models = []
        model_meta, model_bytes, fit_times, sample_counts = {}, {}, {}, {}
        for kind in detectors:
            before = time.perf_counter()
            model = fit(kind, sample, protocol)
            fit_times[kind.value] = time.perf_counter() - before
            if not model.samples:
                raise DatasetError("no training regime meets the minimum support")
            artifact_path = stage / kind.value
            artifact = export(artifact_path, model, protocol, training.logical_input_sha256, commit)
            contents = fingerprints(artifact_path, artifact)
            model_meta[kind.value] = contents["model.json"]
            model_bytes[kind.value] = sum(item.bytes for item in contents.values())
            sample_counts[kind.value] = artifact.sample_counts
            restored = load(
                artifact_path,
                protocol,
                training_hash=training.logical_input_sha256,
                commit=commit,
                detector=kind,
                expected_meta=contents["model.json"],
            )
            _probe_model(model, restored, protocol)
            models.append(restored)
        fit_elapsed = time.perf_counter() - started
        fit_peak_rss = peak_rss()
        validation = score_partition(data, "validation", cadence, models, stage / "validation")
        val = read_scores(stage / "validation", validation, detectors)
        threshold_values, details = {}, {}
        reference_events = (
            events(protocol, "validation")
            if data.dataset == "synthetic"
            else _real_events(protocol, "validation")
            if exploratory
            else ()
        )
        for kind, values in val.values.items():
            timeline = Timeline(val.clocks, values, cadence, int(cadence * protocol.gap_factor))
            result = calibrate(timeline, policy, protocol.quantiles)
            selected = cast(float | None, result["threshold"])
            threshold_values[kind.value] = selected
            if reference_events:
                overlap: list[JsonValue] = []
                for candidate in cast(list[dict[str, JsonValue]], result["candidates"]):
                    threshold = cast(float, candidate["threshold"])
                    observed = match_events(
                        incidents(timeline, threshold, policy), reference_events
                    )
                    overlap.append(
                        {
                            "threshold": threshold,
                            "detected_events": observed["detected_events"],
                            "incidents_outside_intervals": observed["incidents_outside_intervals"],
                        }
                    )
                result["validation_labeled_tradeoff"] = overlap
                result["validation_label_basis"] = (
                    "synthetic_ground_truth"
                    if data.dataset == "synthetic"
                    else ANNOTATION_ASSUMPTION
                )
            details[kind.value] = result
        write_manifest(
            stage / "calibration.json", Calibration(details=details, thresholds=threshold_values)
        )
        write_manifest(stage / "validation.json", validation)
        write_manifest(stage / "protocol.json", protocol)
        if data.provenance is not None:
            write_manifest(stage / "provenance.json", data.provenance)
        else:
            (stage / "provenance.json").write_text(
                json.dumps(
                    {
                        "dataset": "synthetic",
                        "process": "compressor-v1",
                        "seeds": protocol.synthetic_seeds,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
        reference = {
            "dataset_sha256": data.identity,
            "source_annotations_sha256": data.manifest.annotations.sha256
            if data.manifest is not None
            else None,
            "annotation_status": "unresolved"
            if data.dataset == "metropt3"
            else "synthetic_ground_truth",
        }
        (stage / "data-reference.json").write_text(
            json.dumps(reference, indent=2) + "\n", encoding="utf-8"
        )
        metadata = Run(
            run=identity,
            dataset=data.dataset,
            dataset_sha256=data.identity,
            protocol_sha256=PROTOCOL_SHA256,
            feature_schema_sha256=SCHEMA_HASH,
            feature_names=FEATURES,
            commit_sha=commit,
            cadence_seconds=cadence,
            alarm_policy=policy,
            detectors=detectors,
            train=training,
            validation=hash_file(stage / "validation.json", MANIFEST_LIMIT),
            calibration=hash_file(stage / "calibration.json", MANIFEST_LIMIT),
            model_meta=model_meta,
            assets={
                name: hash_file(stage / name, MANIFEST_LIMIT)
                for name in ("protocol.json", "provenance.json", "data-reference.json")
            },
            training_seconds=fit_elapsed,
            fit_seconds_by_detector=fit_times,
            model_bytes=model_bytes,
            samples_by_detector=sample_counts,
            resources=data.limits,
            environment={
                **dependencies(),
                "python": platform.python_version(),
                "platform": platform.platform(),
                "hardware": hardware(),
            },
            training_peak_rss_bytes=fit_peak_rss,
            exploratory_annotation_assumption=ANNOTATION_ASSUMPTION if exploratory else None,
        )
        write_manifest(stage / "run.json", metadata)
    return identity


def _claim_test(root: Path, folder: Path, metadata: Run, calibration: Calibration) -> None:
    # Bind each dataset/detector test to the first model and alarm policy.
    for kind in metadata.detectors:
        artifact_folder = registry(folder / kind.value)
        artifact = Artifact.model_validate_json(read_manifest(artifact_folder / "model.json"))
        signature = hashlib.sha256(
            json.dumps(
                {
                    "model": {name: value.sha256 for name, value in artifact.files.items()},
                    "training_data": artifact.training_data_sha256,
                    "samples": artifact.sample_counts,
                    "protocol": metadata.protocol_sha256,
                    "policy": metadata.alarm_policy.model_dump(mode="json"),
                    "threshold": calibration.thresholds[kind.value],
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        entry = registry(root / ".held-out" / f"{metadata.dataset_sha256}-{kind.value}")
        entry.parent.mkdir(parents=True, exist_ok=True)
        try:
            with staging(entry) as pending:
                (pending / "policy.json").write_text(
                    json.dumps({"sha256": signature}), encoding="utf-8"
                )
        except (DatasetError, FileExistsError):
            current = json.loads(read_manifest(entry / "policy.json"))
            if current != {"sha256": signature}:
                raise DatasetError(f"held-out policy already frozen for {kind.value}") from None


def score(root: Path, run: str, data: Data) -> ScoringRecord:
    folder, metadata = read_run(root, run)
    if metadata.dataset != data.dataset or metadata.dataset_sha256 != data.identity:
        raise DatasetError("run dataset identity differs from the verified scoring input")
    controls = _controls(folder, metadata)
    with staging(folder / "scored") as stage, threadpool_limits(limits=1):
        models = load_models(folder, metadata, data.protocol)
        _claim_test(root, folder, metadata, controls)
        scoring = score_partition(data, "test", metadata.cadence_seconds, models, stage / "test")
        read_scores(stage / "test", scoring, metadata.detectors)
        write_manifest(stage / "score.json", scoring)
        write_manifest(
            stage / "integrity.json",
            TestIntegrity(
                run=hash_file(folder / "run.json", MANIFEST_LIMIT),
                score=hash_file(stage / "score.json", MANIFEST_LIMIT),
            ),
        )
    return scoring


def _alarm_regimes(scores: Scores, clocks: list[int]) -> dict[str, int]:
    indexes = np.searchsorted(scores.clocks, clocks)
    tally = Counter(REGIMES[int(scores.regimes[index])].value for index in indexes)
    return dict(tally)


def evaluate(root: Path, run: str) -> Evaluation:
    protocol = frozen_protocol()
    folder, metadata = read_run(root, run)
    controls = _controls(folder, metadata)
    score_folder = registry(folder / "scored")
    integrity = TestIntegrity.model_validate_json(read_manifest(score_folder / "integrity.json"))
    if (
        hash_file(folder / "run.json", MANIFEST_LIMIT) != integrity.run
        or hash_file(score_folder / "score.json", MANIFEST_LIMIT) != integrity.score
    ):
        raise DatasetError("held-out scoring manifest integrity mismatch")
    scoring = ScoringRecord.model_validate_json(read_manifest(score_folder / "score.json"))
    if scoring.partition.phase != "test":
        raise DatasetError("held-out scores required for evaluation")
    with staging(folder / "evaluation") as stage:
        scores = read_scores(registry(score_folder / "test"), scoring, metadata.detectors)
        common = np.logical_and.reduce([np.isfinite(score) for score in scores.values.values()])
        comparison: dict[str, dict[str, JsonValue]] = {}
        for kind, values in scores.values.items():
            threshold = controls.thresholds[kind.value]
            cadence = metadata.cadence_seconds
            gap = int(cadence * protocol.gap_factor)
            timeline = Timeline(scores.clocks, values, cadence, gap)
            alarms = incidents(timeline, threshold, metadata.alarm_policy)
            shared = Timeline(scores.clocks, np.where(common, values, np.nan), cadence, gap)
            common_alarms = incidents(shared, threshold, metadata.alarm_policy)
            valid = int(np.count_nonzero(np.isfinite(values)))
            days, common_days = timeline.exposure(), shared.exposure()
            caps: dict[str, JsonValue] = {
                "threshold": threshold,
                "scored_rows": valid,
                "unscorable_rows": len(values) - valid,
                "coverage": valid / len(values),
                "eligible_observed_days": days,
                "incidents": len(alarms),
                "incidents_per_observed_day": len(alarms) / days if days else None,
                "occurrence_by_regime": partition_metrics(
                    values, scores, _alarm_regimes(scores, [a.start for a in alarms])
                ),
                "common_coverage": {
                    "incidents": len(common_alarms),
                    "eligible_observed_days": common_days,
                    "incidents_per_observed_day": len(common_alarms) / common_days
                    if common_days
                    else None,
                },
            }
            if metadata.dataset == "synthetic":
                start, _ = protocol.synthetic.bounds("test")
                lo, hi = protocol.synthetic_vus_slice
                window = (start + lo * CADENCE, start + hi * CADENCE)
                labels = events(protocol, "test")
                caps["synthetic_ground_truth"] = reliable_metrics(
                    timeline,
                    alarms,
                    labels,
                    window,
                    protocol.synthetic_vus_max_buffer,
                )
                caps["common_coverage_ground_truth"] = reliable_metrics(
                    shared,
                    common_alarms,
                    labels,
                    window,
                    protocol.synthetic_vus_max_buffer,
                )
            else:
                caps["authoritative_event_metrics"] = None
                caps["pointwise_pr_auc"] = None
                caps["vus_pr"] = None
                caps["unavailable_reason"] = (
                    "source clock and endpoints are unverified, and unlabeled periods are unknown"
                )
                if metadata.exploratory_annotation_assumption is not None:
                    caps["conditional_source_local"] = {
                        "assumption": metadata.exploratory_annotation_assumption,
                        **match_events(alarms, _real_events(protocol, "test")),
                    }
            comparison[kind.value] = caps
            payload = json.dumps(records(alarms), allow_nan=False, indent=2)
            if len(payload) > MANIFEST_LIMIT:
                raise DatasetError("incident records exceed storage budget")
            (stage / f"{kind.value}-incidents.json").write_text(payload + "\n", encoding="utf-8")
        report = Evaluation(
            run=run,
            dataset=metadata.dataset,
            annotation_alignment="synthetic_known"
            if metadata.dataset == "synthetic"
            else "metropt3_unresolved",
            test=scoring.partition,
            scoring_seconds=scoring.elapsed_seconds,
            scoring_rows_per_second=scoring.rows_per_second,
            scoring_peak_rss_bytes=scoring.peak_process_rss_bytes,
            logical_score_sha256=scoring.logical_score_sha256,
            score_parquet_bytes=sum(item.digest.bytes for item in scoring.parts),
            common_scored_rows=int(np.count_nonzero(common)),
            detectors=comparison,
        )
        write_manifest(stage / "report.json", report)
        manifest = {
            path.name: hash_file(path, MANIFEST_LIMIT).model_dump() for path in stage.iterdir()
        }
        (stage / "integrity.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    return report


def benchmark(
    root: Path, data: Data, policy: AlarmPolicy, commit: str, exploratory: bool
) -> Evaluation:
    run = train(root, data, [*CLASSICAL, *REFERENCES], policy, commit, exploratory)
    score(root, run, data)
    return evaluate(root, run)


def report_bundle(folder: Path, run: Run) -> dict[str, JsonValue]:
    calibration = _controls(folder, run)
    result: dict[str, JsonValue] = {
        "run": run.model_dump(mode="json"),
        "calibration": calibration.model_dump(mode="json"),
    }
    evaluation = registry(folder / "evaluation")
    if evaluation.exists():
        from pydantic import TypeAdapter

        checked = TypeAdapter(dict[str, FileDigest]).validate_json(
            read_manifest(evaluation / "integrity.json")
        )
        if checked.keys() != {
            "report.json",
            *(f"{item.value}-incidents.json" for item in run.detectors),
        }:
            raise DatasetError("evaluation integrity inventory mismatch")
        for name, expected in checked.items():
            if hash_file(evaluation / name, MANIFEST_LIMIT) != expected:
                raise DatasetError("evaluation artifact integrity mismatch")
        result["evaluation"] = Evaluation.model_validate_json(
            read_manifest(evaluation / "report.json")
        ).model_dump(mode="json")
    return result
