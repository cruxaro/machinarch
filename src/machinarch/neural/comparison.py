"""Frozen baseline reuse and explicitly namespaced M3 comparisons."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import numpy as np
from pydantic import JsonValue

from machinarch.learning.detectors import CLASSICAL, REFERENCES, DetectorId, Numeric
from machinarch.learning.metrics import Timeline, incidents
from machinarch.learning.pipeline import (
    REGIMES,
    Data,
    Scores,
    ScoringRecord,
    partition_metrics,
    read_scores,
    score_partition,
)
from machinarch.learning.runs import (
    Calibration,
    Run,
    TestIntegrity,
    _controls,
    _real_events,
    load_models,
    read_run,
    report_bundle,
)
from machinarch.learning.synthetic import CADENCE, Event, events
from machinarch.neural import runs as neural
from machinarch.neural.metrics import event_timing, synthetic_metrics
from machinarch.neural.protocol import EXPERIMENT_SHA256, Device, Experiment, FreshData
from machinarch.telemetry.acquire import (
    MANIFEST_LIMIT,
    DatasetError,
    Manifest,
    hash_file,
    read_manifest,
    registry,
    staging,
    write_manifest,
)


class Comparison(Manifest):
    version: int = 1
    id: str
    experiment_sha256: str
    classical_run: str
    primary_seed: int
    cases: dict[str, JsonValue]
    neural_runs: dict[str, str]


@dataclass
class Cohort:
    scores: Scores
    manifest: ScoringRecord
    values: dict[str, Numeric]
    thresholds: dict[str, float | None]

    def add(
        self, key: str, scores: Scores, manifest: ScoringRecord, threshold: float | None
    ) -> None:
        if (
            manifest.partition.logical_input_sha256 != self.manifest.partition.logical_input_sha256
            or not np.array_equal(scores.clocks, self.scores.clocks)
            or not np.array_equal(scores.regimes, self.scores.regimes)
        ):
            raise DatasetError("comparison models did not score the same input partition")
        self.values[key] = scores.values[DetectorId.TCN]
        self.thresholds[key] = threshold


def _reference(
    root: Path,
    reference: str,
    data: Data,
) -> tuple[Path, Run, Calibration, ScoringRecord]:
    folder, record = read_run(root, reference)
    if (
        record.dataset != data.dataset
        or record.dataset_sha256 != data.identity
        or set(record.detectors) != {*CLASSICAL, *REFERENCES}
        or record.alarm_policy != data.protocol.alarm
    ):
        raise DatasetError("select a completed M2 benchmark containing all six frozen baselines")
    # Verify existing evidence before using its Parquet or calibration.
    bundle = report_bundle(folder, record)
    if "evaluation" not in bundle:
        raise DatasetError("the original M2 baseline must already be evaluated")
    scored = registry(folder / "scored")
    checked = TestIntegrity.model_validate_json(read_manifest(scored / "integrity.json"))
    if checked.run != hash_file(folder / "run.json", MANIFEST_LIMIT) or checked.score != hash_file(
        scored / "score.json", MANIFEST_LIMIT
    ):
        raise DatasetError("classical score manifest integrity mismatch")
    manifest = ScoringRecord.model_validate_json(read_manifest(scored / "score.json"))
    if manifest.partition.phase != "test":
        raise DatasetError("the classical comparison needs held-out scores")
    return folder, record, _controls(folder, record), manifest


def _cohort(scores: Scores, manifest: ScoringRecord, controls: Calibration) -> Cohort:
    return Cohort(
        scores,
        manifest,
        {kind.value: values for kind, values in scores.values.items()},
        dict(controls.thresholds),
    )


def _summary(
    cohort: Cohort,
    cadence: int,
    data: Data,
    exploratory: bool,
    frozen: Experiment,
) -> dict[str, JsonValue]:
    protocol = data.protocol
    common = np.logical_and.reduce([np.isfinite(values) for values in cohort.values.values()])
    output: dict[str, JsonValue] = {}
    truth: tuple[Event, ...] = ()
    if data.dataset == "synthetic":
        truth = events(protocol, "test")
    elif exploratory:
        truth = _real_events(protocol, "test")
    for key, values in cohort.values.items():
        timeline = Timeline(
            cohort.scores.clocks, values, cadence, int(cadence * protocol.gap_factor)
        )
        alarms = incidents(timeline, cohort.thresholds[key], protocol.alarm)
        selected = int(np.isfinite(values).sum())
        exposed = timeline.exposure()
        rate = len(alarms) / exposed if exposed else None
        by_regime = Counter(
            REGIMES[int(cohort.scores.regimes[index])].value
            for index in np.searchsorted(timeline.clocks, [alarm.start for alarm in alarms])
        )
        common_timeline = Timeline(
            timeline.clocks, np.where(common, values, np.nan), cadence, timeline.gap_seconds
        )
        common_alarms = incidents(common_timeline, cohort.thresholds[key], protocol.alarm)
        common_days = common_timeline.exposure()
        result: dict[str, JsonValue] = {
            "threshold": cohort.thresholds[key],
            "scored_rows": selected,
            "unscorable_rows": len(values) - selected,
            "observed_days": exposed,
            "alarms": len(alarms),
            "alarms_per_observed_day": rate,
            "exceeds_validation_budget": rate > protocol.alarm.incidents_per_day
            if rate is not None
            else None,
            "by_regime": partition_metrics(values, cohort.scores, dict(by_regime)),
            "common_coverage": {
                "rows": int(common.sum()),
                "alarms": len(common_alarms),
                "alarms_per_observed_day": len(common_alarms) / common_days
                if common_days
                else None,
            },
        }
        if data.dataset == "synthetic":
            test_start, _ = protocol.synthetic.bounds("test")
            first, last = protocol.synthetic_vus_slice
            vus_slice = (test_start + first * CADENCE, test_start + last * CADENCE)
            result["synthetic_metrics"] = synthetic_metrics(
                timeline,
                alarms,
                truth,
                vus_slice,
                protocol.synthetic_vus_max_buffer,
            )
            result["common_coverage_synthetic_metrics"] = synthetic_metrics(
                common_timeline,
                common_alarms,
                truth,
                vus_slice,
                protocol.synthetic_vus_max_buffer,
            )
        elif exploratory:
            result["conditional_source_local"] = event_timing(timeline, alarms, truth)
        output[key] = result
    return {
        "identity": data.identity,
        "benchmark": frozen.fresh_holdout.id
        if isinstance(data, FreshData)
        else f"{data.dataset}-original",
        "run_status": "previously_examined_comparison"
        if not isinstance(data, FreshData)
        else "new_generator_realization",
        "common_scored_rows": int(common.sum()),
        "test_rows": cohort.manifest.partition.rows,
        "input_partition_sha256": cohort.manifest.partition.logical_input_sha256,
        "authoritative_real_metrics": None,
        "detectors": output,
    }


def benchmark(
    root: Path,
    data: Data,
    frozen: Experiment,
    reference: str,
    commit: str,
    device: Device,
    exploratory: bool,
    include_fresh: bool,
) -> Comparison:
    if include_fresh and data.dataset != "synthetic":
        raise DatasetError("the additional holdout is only available for the synthetic process")
    folder, classical, controls, original_manifest = _reference(root, reference, data)
    identity = uuid4().hex
    destination = registry(root / ".comparisons" / identity)
    with staging(destination) as pending:
        original = _cohort(
            read_scores(folder / "scored" / "test", original_manifest, classical.detectors),
            original_manifest,
            controls,
        )
        secondary = None
        new_data = None
        if include_fresh:
            new_data = FreshData(data, frozen)
            models = load_models(folder, classical, data.protocol)
            neural.claim(
                root,
                f"{new_data.identity}:classical-frozen-baselines",
                {
                    "experiment": EXPERIMENT_SHA256,
                    "dataset_identity": new_data.identity,
                    "reference": classical.run,
                    "calibration": classical.calibration.sha256,
                    "models": {kind: item.sha256 for kind, item in classical.model_meta.items()},
                },
            )
            fresh_manifest = score_partition(
                new_data, "test", classical.cadence_seconds, models, pending / "fresh-classical"
            )
            write_manifest(pending / "fresh-classical.json", fresh_manifest)
            secondary = _cohort(
                read_scores(pending / "fresh-classical", fresh_manifest, classical.detectors),
                fresh_manifest,
                controls,
            )
        identifiers = {}
        for seed in frozen.training_seeds:
            run = neural.train(root, data, frozen, seed, device, commit, exploratory)
            identifiers[str(seed)] = run
            trial, meta = neural.read_run(root, run)
            if meta.cadence_seconds != classical.cadence_seconds:
                raise DatasetError(
                    "comparison requires the same trained cadence for alarm exposure"
                )
            calibration = neural.Calibration.model_validate_json(
                read_manifest(trial / "calibration.json")
            )
            result = neural.score(root, run, data, frozen, device)
            neural.evaluate(root, run)
            key = f"tcn-autoencoder-{seed}"
            original.add(
                key,
                read_scores(trial / "scored" / "test", result, [DetectorId.TCN]),
                result,
                calibration.threshold,
            )
            if new_data is not None and secondary is not None:
                result = neural.score(root, run, new_data, frozen, device)
                neural.evaluate(root, run, fresh=True)
                secondary.add(
                    key,
                    read_scores(trial / "scored-fresh" / "test", result, [DetectorId.TCN]),
                    result,
                    calibration.threshold,
                )
        cases = {
            "original": _summary(original, classical.cadence_seconds, data, exploratory, frozen)
        }
        if secondary is not None and new_data is not None:
            cases["fresh"] = _summary(secondary, classical.cadence_seconds, new_data, False, frozen)
        report = Comparison(
            id=identity,
            experiment_sha256=EXPERIMENT_SHA256,
            classical_run=reference,
            primary_seed=frozen.primary_seed,
            cases={key: value for key, value in cases.items()},
            neural_runs=identifiers,
        )
        write_manifest(pending / "comparison.json", report)
        from machinarch.neural.runs import write_comparison_integrity

        write_comparison_integrity(pending, include_fresh)
    return report
