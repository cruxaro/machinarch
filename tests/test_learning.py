import json
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from numpy.typing import NDArray

from machinarch.config import ResourceLimits
from machinarch.learning.artifacts import MAX_ARRAY_BYTES, _read_array, export, load
from machinarch.learning.detectors import CLASSICAL, DetectorId, fit
from machinarch.learning.features import FEATURES, Feature, FeatureEngine, Observation
from machinarch.learning.metrics import (
    Incident,
    Timeline,
    calibrate,
    incidents,
    match_events,
    reliable_metrics,
)
from machinarch.learning.pipeline import Data, prepare_training
from machinarch.learning.protocol import AlarmPolicy, Partition, frozen_protocol
from machinarch.learning.runs import benchmark, read_run, score, train
from machinarch.learning.synthetic import Event
from machinarch.learning.vus_reference import range_pr_vus
from machinarch.telemetry.acquire import DatasetError, hash_file
from machinarch.telemetry.metropt import Regime

REVISION = "a" * 40
TRAIN_HASH = "b" * 64
LIMITS = ResourceLimits(max_batch_rows=128, max_memory_mib=128, max_workers=1)


def engine() -> FeatureEngine:
    return FeatureEngine(12, 10, 1.5, 0.25, 4)


def point(i: int, base: float = 1.0, *, clock: int | None = None) -> Observation:
    return Observation(i + 1, i * 10 if clock is None else clock, (base,) * 7, 0.0, 1.0)


def test_shared_features_equivalent_across_batches_and_causal() -> None:
    source = [point(i, float(i % 4)) for i in range(41)]
    online = engine()
    incremental = [online.update(obs) for obs in source]
    batches = engine()
    chunked = [
        state
        for start in range(0, len(source), 5)
        for state in batches.transform(source[start : start + 5])
    ]
    assert [row.reason for row in incremental] == [row.reason for row in chunked]
    for first, last in zip(incremental, chunked, strict=True):
        if first.reason is None:
            assert first.values is not None and last.values is not None
            assert first.ewma_residual is not None and last.ewma_residual is not None
            np.testing.assert_allclose(first.values, last.values, atol=1e-12, rtol=0)
            np.testing.assert_allclose(first.ewma_residual, last.ewma_residual, atol=1e-12, rtol=0)
    changed = list(engine().transform(source[:25] + [point(i, 1e6) for i in range(25, 41)]))
    assert changed[24].values is not None and incremental[24].values is not None
    np.testing.assert_array_equal(changed[24].values, incremental[24].values)


def test_suspected_flatlines_stay_eligible_and_gaps_reset() -> None:
    state = engine()
    items = list(state.transform(point(i) for i in range(16)))
    assert all(value.reason == "warmup" for value in items[:12])
    assert items[-1].reason is None and items[-1].flatline_mask == 127
    assert state.update(point(16, clock=190)).reason == "gap_reset"
    assert state.update(point(17, clock=200)).reason == "warmup"
    assert state.update(point(18, clock=200)).reason == "duplicate_clock"
    assert state.update(point(19, clock=198)).reason == "clock_regression"
    assert state.update(point(20, 1e60, clock=210)).reason == "numerical_domain"
    state.reset()
    assert state.update(point(21, clock=220)).reason == "warmup"


class ChangedFuture(Data):
    """Training inputs agree while validation and test clocks and values differ."""

    def __init__(self, variant: int) -> None:
        protocol = frozen_protocol().model_copy(
            update={
                "minimum_regime_rows": 4,
                "max_training_rows_per_regime": 40,
                "forest_trees": 4,
                "forest_samples": 16,
            }
        )
        super().__init__("synthetic", protocol, LIMITS)
        self.variant = variant

    def partition(self, phase: Partition) -> Iterator[Observation]:
        start, _ = self.protocol.synthetic.bounds(phase)
        for i in range(110):
            val = float(i % 13) if phase == "train" else float(self.variant)
            step = 10 if phase == "train" else self.variant
            load = float(i < 56)
            yield Observation(i + 1, start + i * step, (val,) * 7, 1 - load, load)


def test_training_and_all_fitted_state_are_invariant_to_future_rows() -> None:
    left, right = ChangedFuture(1), ChangedFuture(12)
    assert list(left.partition("test")) != list(right.partition("test"))
    assert list(left.partition("validation")) != list(right.partition("validation"))
    lc, lr, ls = prepare_training(left)
    rc, rr, rs = prepare_training(right)
    assert lc == rc == 10 and lr == rr
    for regime, data in ls.items():
        np.testing.assert_array_equal(data[0], rs[regime][0])
        np.testing.assert_array_equal(data[1], rs[regime][1])
    for kind in CLASSICAL:
        a, b = fit(kind, ls, left.protocol), fit(kind, rs, right.protocol)
        for regime, arrays in a.export().items():
            for key, payload in arrays.items():
                np.testing.assert_array_equal(payload, b.export()[regime][key])


@pytest.mark.parametrize("kind", CLASSICAL)
def test_numeric_artifact_roundtrip_and_unsupported_regime(
    tmp_path: Path, kind: DetectorId
) -> None:
    protocol = frozen_protocol().model_copy(update={"forest_trees": 4, "forest_samples": 32})
    x = np.random.default_rng(2).normal(size=(160, len(FEATURES)))
    x[:, -1] = 1.0
    r = np.zeros((len(x), 7))
    model = fit(kind, {Regime.LOADED: (x, r)}, protocol)
    path = tmp_path.resolve() / "model"
    export(path, model, protocol, TRAIN_HASH, REVISION)
    restored = load(path, protocol, training_hash=TRAIN_HASH, commit=REVISION, detector=kind)
    test = Feature(1, 0, Regime.LOADED, 127, x[20], r[20], None)
    assert model.score(test, attribution=True) == restored.score(test, attribution=True)
    assert restored.score(test).value is not None
    unknown = Feature(3, 10, Regime.UNKNOWN, 0, x[20], r[20], None)
    assert restored.score(unknown).reason == "unsupported_regime"
    missing = Feature(4, 20, Regime.LOADED, 0, None, None, "missing_measurement")
    assert restored.score(missing).value is None


@pytest.mark.parametrize("malformed", ["digest", "object", "cycle", "shape"])
def test_malformed_artifacts_are_rejected(tmp_path: Path, malformed: str) -> None:
    protocol = frozen_protocol().model_copy(update={"forest_trees": 2, "forest_samples": 16})
    x = np.random.default_rng(1).normal(size=(140, len(FEATURES)))
    model = fit(DetectorId.FOREST, {Regime.LOADED: (x, x[:, :7])}, protocol)
    stage = tmp_path.resolve() / "model"
    export(stage, model, protocol, TRAIN_HASH, REVISION)
    path = stage / "loaded-nodes.npy"
    if malformed == "object":
        with path.open("wb") as out:
            np.lib.format.write_array_header_1_0(
                out, {"descr": "|O", "shape": (1,), "fortran_order": False}
            )
            out.write(b"fake bytes")
    elif malformed == "shape":
        with path.open("wb") as out:
            np.lib.format.write_array_header_1_0(
                out, {"descr": "<f8", "shape": (2**32, 5), "fortran_order": False}
            )
            out.write(b"fake bytes")
    else:
        nodes = model.state[Regime.LOADED]["nodes"].copy()
        nodes[0, 0] = 0
        np.save(path, nodes, allow_pickle=False)
    if malformed != "digest":
        meta = stage / "model.json"
        manifest = json.loads(meta.read_text())
        manifest["files"][path.name] = hash_file(path, MAX_ARRAY_BYTES).model_dump()
        meta.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DatasetError):
        load(stage, protocol, training_hash=TRAIN_HASH, commit=REVISION, detector=DetectorId.FOREST)


def test_zero_mad_and_sustained_ewma_anchor() -> None:
    protocol = frozen_protocol()
    state = engine()
    training = np.ones((150, len(FEATURES)))
    residuals = np.zeros((150, 7))
    mad = fit(DetectorId.MAD, {Regime.LOADED: (training, residuals)}, protocol)
    ewma = fit(DetectorId.EWMA, {Regime.LOADED: (training, residuals)}, protocol)
    assert mad.score(Feature(30, 400, Regime.LOADED, 0, training[0], residuals[0], None)).value == 0
    for i in range(60):
        latest = state.update(point(i, 4.0 if i >= 15 else 1.0))
    assert latest.ewma_residual is not None
    assert float(np.abs(latest.ewma_residual).max()) < 1e-12
    result = ewma.score(latest, attribution=True)
    assert result.value is not None and result.value > 1.0
    assert np.isfinite(result.value)


def alarm_policy(**changes: object) -> AlarmPolicy:
    return AlarmPolicy.model_validate({**frozen_protocol().alarm.model_dump(), **changes})


def test_incident_persistence_merge_cooldown_and_gap() -> None:
    clocks = np.arange(21, dtype=np.int64) * 10
    values = np.array([0, 8, 8, 8, 4.5, 0, 8, 8, 8, 0, 8, 8, 8, 0, np.nan, 8, 8, 8, 0, 0, 0])
    native = Timeline(clocks, values, 10, 15)
    alarms = incidents(native, 5, alarm_policy(merge_seconds=45, cooldown_seconds=60))
    assert [item.start for item in alarms] == [30, 170]
    assert alarms[0].end == 120
    assert alarms[0].segment != alarms[1].segment
    cooldown_only = incidents(native, 5, alarm_policy(merge_seconds=0, cooldown_seconds=60))
    assert [item.start for item in cooldown_only] == [30, 120, 170]
    assert alarms == incidents(native, 5, alarm_policy(merge_seconds=45, cooldown_seconds=60))


def test_event_matching_and_metric_edge_cases() -> None:
    alarms = [Incident(11, 14, 1), Incident(21, 23, 1), Incident(80, 81, 2)]
    truth = (Event("one", 10, 20), Event("two", 21, 23), Event("miss", 30, 40))
    result = match_events(alarms, truth)
    assert result["detected_events"] == 2 and result["missed_events"] == 1
    assert result["incidents_outside_intervals"] == 1
    assert result["matches"] == [
        {"event": "one", "incident": 0, "latency_seconds": 1},
        {"event": "two", "incident": 1, "latency_seconds": 0},
    ]
    t = Timeline(np.array([0, 10, 20], dtype=np.int64), np.array([0.0, np.nan, 1.0]), 10, 15)
    empty = reliable_metrics(t, [], (), (0, 30), 4)
    assert empty["pointwise_pr_auc"] is None and empty["event_recall"] is None
    assert empty["vus_pr_frozen_slice"] is None
    val = calibrate(t, alarm_policy(), (0.5, 0.95))
    arbitrary_test = Timeline(t.clocks, t.scores * 9000, t.cadence, t.gap_seconds)
    assert val == calibrate(t, alarm_policy(), (0.5, 0.95))
    assert calibrate(arbitrary_test, alarm_policy(), (0.5, 0.95))["threshold"] != val["threshold"]


def test_aeon_reference_compatibility() -> None:
    labels = np.zeros(200)
    labels[10:20] = labels[28:33] = labels[110:120] = 1
    values = np.random.default_rng(41).random(200) * 0.5
    values[16:22] = values[33:38] = values[160:170] = 1
    assert range_pr_vus(labels, values, 200) == pytest.approx(0.7493254559, abs=1e-10)
    assert range_pr_vus(np.array([0.0, 1.0, 1.0, 0.0]), np.array([0.0, 1.0, 1.0, 0.0]), 0) == 1
    assert range_pr_vus(labels, np.ones(200), 3) == 0


def test_atomic_synthetic_lifecycle_and_frozen_test_policy(tmp_path: Path) -> None:
    protocol = frozen_protocol().model_copy(update={"synthetic_steps": 900, "forest_trees": 4})
    root = tmp_path.resolve() / "runs"
    data = Data("synthetic", protocol, LIMITS)
    result = benchmark(root, data, protocol.alarm, REVISION, False)
    assert result.test.rows == 900 and result.common_scored_rows > 600
    assert result.detectors.keys() == {
        "mad",
        "ewma",
        "pca",
        "isolation-forest",
        "constant",
        "seeded-random",
    }
    folder, record = read_run(root, result.run)
    assert record.train.last_source_row == 900
    assert (folder / "scored" / "integrity.json").is_file()
    assert (folder / "evaluation" / "integrity.json").is_file()
    other = train(root, data, [DetectorId.MAD], alarm_policy(incidents_per_day=7.0), REVISION)
    with pytest.raises(DatasetError, match="already frozen"):
        score(root, other, data)
    assert not (root / other / "scored").exists()


def test_failed_run_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*args: object) -> None:
        raise OSError("interrupted")

    root = tmp_path.resolve() / "runs"
    protocol = frozen_protocol()
    monkeypatch.setattr("machinarch.learning.runs.prepare_training", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        train(root, Data("synthetic", protocol, LIMITS), [DetectorId.MAD], protocol.alarm, REVISION)
    assert not list(root.iterdir())


@given(
    st.lists(st.floats(min_value=-1e6, max_value=1e6, allow_nan=False), min_size=15, max_size=30)
)
def test_causal_features_of_bounded_values_are_finite(values: list[float]) -> None:
    features = list(engine().transform(point(index, value) for index, value in enumerate(values)))
    last: NDArray[np.float64] | None = features[-1].values
    assert last is not None and np.isfinite(last).all()


def test_array_parser_consumes_the_verified_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.npy"
    array = np.array([2.0, 3.0], dtype="<f8")
    np.save(path, array, allow_pickle=False)
    expected = hash_file(path, MAX_ARRAY_BYTES)
    original = Path.open
    reads = 0

    def single_read(file: Path, mode: str = "r") -> object:
        nonlocal reads
        if file == path:
            reads += 1
            assert reads == 1
        return original(file, mode)

    monkeypatch.setattr(Path, "open", single_read)
    np.testing.assert_array_equal(_read_array(path, expected), array)
    assert reads == 1
