import json
import struct
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import numpy as np
import pytest
import torch
from pydantic import JsonValue

from machinarch.config import ResourceLimits
from machinarch.learning.features import Feature, FeatureEngine, Observation
from machinarch.learning.metrics import Incident, Timeline
from machinarch.learning.pipeline import Data
from machinarch.learning.protocol import Partition, frozen_protocol
from machinarch.learning.synthetic import Event
from machinarch.neural import artifacts, runs
from machinarch.neural.metrics import event_timing, synthetic_metrics
from machinarch.neural.model import CPU_ATOL, CPU_RTOL, Autoencoder, execution, fit_normalization
from machinarch.neural.protocol import EXPERIMENT_SHA256, Experiment, FreshData, experiment
from machinarch.neural.training import clip_gradients, fit_model, loss, prepare
from machinarch.telemetry.acquire import MANIFEST_LIMIT, DatasetError, hash_file
from machinarch.telemetry.metropt import Regime

LIMITS = ResourceLimits(max_batch_rows=128, max_memory_mib=128, max_workers=1)
REVISION = "a" * 40


def small() -> Experiment:
    return experiment(frozen_protocol()).model_copy(
        update={
            "fit_windows_per_regime": 24,
            "monitor_windows_per_regime": 12,
            "minimum_windows_per_regime": 4,
            "train_batch": 12,
            "infer_batch": 16,
            "max_epochs": 2,
        }
    )


def observation(index: int, base: float = 1.0, *, clock: int | None = None) -> Observation:
    return Observation(index + 1, index * 10 if clock is None else clock, (base,) * 7, 0.0, 1.0)


def test_shape_parameter_limit_and_causality() -> None:
    protocol = small()
    with execution("cpu", 1, 1749):
        model = Autoencoder(protocol.architecture, protocol.infer_batch)
        assert model.parameter_count == 1079 <= protocol.architecture.parameter_limit
        initial = torch.randn(2, 12, 9)
        future = initial.clone()
        future[:, 7:, :] += 99
        assert tuple(model.forward(initial).shape) == (2, 12, 7)
        torch.testing.assert_close(
            model.forward(initial)[:, :7], model.forward(future)[:, :7], atol=0, rtol=0
        )
        for malformed in (torch.zeros(1, 11, 9), torch.zeros(17, 12, 9), initial.double()):
            with pytest.raises(DatasetError, match="bounded float32"):
                model.forward(malformed)


def test_alignment_resets_and_unsupported_regime() -> None:
    state = FeatureEngine(12, 10, 1.5, 0.25, 60, temporal=True)
    features = list(state.transform(observation(i, float(i)) for i in range(14)))
    assert all(feature.reason == "warmup" for feature in features[:12])
    aligned = features[-1].window
    assert aligned is not None
    np.testing.assert_array_equal(aligned[:, 0], np.arange(2, 14))
    np.testing.assert_array_equal(aligned[:, -2:], np.tile([0.0, 1.0], (12, 1)))
    assert state.update(observation(14, clock=145)).reason is None
    assert state.update(observation(15, clock=170)).reason == "gap_reset"
    assert state.update(observation(16, clock=170)).reason == "duplicate_clock"
    assert state.update(observation(17, clock=165)).reason == "clock_regression"
    state.reset()
    for i in range(14):
        last = state.update(Observation(i + 1, i * 10, (1.0,) * 7, 1.0, 1.0))
    assert last.window is None and last.reason == "unsupported_regime"
    assert state.update(Observation(15, 140, (None,) * 7, 0.0, 1.0)).reason == "missing_measurement"
    assert state.update(observation(15)).reason == "warmup"


class Perturbed(Data):
    def __init__(self, variant: int) -> None:
        super().__init__("synthetic", frozen_protocol(), LIMITS)
        self.variant = variant

    def partition(self, phase: Partition) -> Iterator[Observation]:
        for item in super().partition(phase):
            if self.variant and (phase != "train" or item.clock >= 1735728000):
                yield Observation(item.source_row, item.clock, (999.0,) * 7, item.comp, item.outlet)
            else:
                yield item


def test_fit_windows_and_normalization_ignore_monitor_and_future() -> None:
    frozen = small()
    before = prepare(Perturbed(0), frozen, 1749, time.perf_counter() + 30)
    after = prepare(Perturbed(1), frozen, 1749, time.perf_counter() + 30)
    assert before.fit_sha256 == after.fit_sha256 and before.cadence == after.cadence == 10
    assert before.monitor_sha256 != after.monitor_sha256
    assert before.monitor_first_clock_s - before.fit_last_clock_s >= frozen.internal_embargo_seconds
    np.testing.assert_array_equal(before.fit, after.fit)
    assert fit_normalization(before.fit, frozen) == fit_normalization(after.fit, frozen)
    constant = np.zeros((3, 12, 9), dtype=np.float32)
    normalizer = fit_normalization(constant, frozen)
    assert normalizer.scale == (frozen.scale_floor,) * 7
    assert np.isfinite(normalizer.apply(constant)).all()


def test_finite_guards() -> None:
    protocol = small()
    with execution("cpu", 1, 1749):
        model = Autoencoder(protocol.architecture, protocol.infer_batch)
        with pytest.raises(DatasetError, match="non-finite neural loss"):
            loss(model, torch.full((1, 12, 9), float("nan")))
        parameter = next(model.parameters())
        parameter.grad = torch.full_like(parameter, float("nan"))
        with pytest.raises(DatasetError, match="gradients"):
            clip_gradients(model, protocol.gradient_norm_cap)


def test_seeded_training_and_safetensors_reload(
    tmp_path: Path,
) -> None:
    protocol = small()
    data = Data("synthetic", frozen_protocol(), LIMITS)
    model, prepared, trace = fit_model(data, protocol, 1749, "cpu")
    duplicate, _, trace2 = fit_model(data, protocol, 1749, "cpu")
    assert trace.epochs == trace2.epochs
    stage = tmp_path.resolve() / "model"
    meta = artifacts.save(stage, model, protocol, prepared, data.identity, 1749, "cpu", REVISION)
    assert meta.weights.bytes < protocol.artifact_bytes_limit
    with execution("cpu", 1):
        loaded = artifacts.load(
            stage,
            protocol,
            expected_meta=hash_file(stage / "artifact.json", MANIFEST_LIMIT),
            dataset=data.identity,
            fit_digest=prepared.fit_sha256,
            monitor_digest=prepared.monitor_sha256,
            seed=1749,
            device="cpu",
            commit=REVISION,
        )
        window = prepared.fit[:8]
        manual = np.concatenate([loaded.residuals(window[i : i + 1]) for i in range(len(window))])
        np.testing.assert_allclose(loaded.residuals(window), manual, atol=CPU_ATOL, rtol=CPU_RTOL)
        np.testing.assert_array_equal(model.residuals(window), duplicate.residuals(window))
        np.testing.assert_array_equal(model.residuals(window), loaded.residuals(window))
        feature = Feature(1, 0, Regime.LOADED, 0, None, None, None, window[0].astype(np.float64))
        item = loaded.score(feature, attribution=True)
        assert item.value is not None and item.contributions is not None
        assert len(item.contributions) == 7
        assert (
            loaded.score(Feature(1, 0, Regime.UNKNOWN, 0, None, None, "unsupported_regime")).value
            is None
        )


def _tensor_bytes(header: Mapping[str, object], data: bytes) -> bytes:
    encoded = json.dumps(header).encode()
    return struct.pack("<Q", len(encoded)) + encoded + data


@pytest.mark.parametrize(
    "failure", ["unexpected", "missing", "dtype", "shape", "offsets", "nan", "trailing"]
)
def test_safetensors_header_fail_closed(failure: str) -> None:
    expected = {"good": artifacts.TensorSpec(dtype="F32", shape=(2,))}
    item = {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}
    header = {"good": item}
    data = np.zeros(2, dtype="<f4").tobytes()
    match failure:
        case "unexpected":
            header["extra"] = item
        case "missing":
            header.clear()
        case "dtype":
            item["dtype"] = "I32"
        case "shape":
            item["shape"] = [2**50]
        case "offsets":
            item["data_offsets"] = [10, 18]
        case "nan":
            data = np.full(2, np.nan, dtype="<f4").tobytes()
        case "trailing":
            data += b"junk"
    with pytest.raises(DatasetError):
        artifacts.validate_tensors(_tensor_bytes(header, data), expected)


def test_wrong_hash_malformed_manifest_and_size(tmp_path: Path) -> None:
    protocol = small()
    data = Data("synthetic", frozen_protocol(), LIMITS)
    model, prepared, _ = fit_model(data, protocol, 1749, "cpu")
    folder = tmp_path.resolve() / "model"
    artifacts.save(folder, model, protocol, prepared, data.identity, 1749, "cpu", REVISION)
    meta_path = folder / "artifact.json"
    payload = json.loads(meta_path.read_bytes())

    def read() -> None:
        artifacts.load(
            folder,
            protocol,
            expected_meta=hash_file(meta_path, MANIFEST_LIMIT),
            dataset=data.identity,
            fit_digest=prepared.fit_sha256,
            monitor_digest=prepared.monitor_sha256,
            seed=1749,
            device="cpu",
            commit=REVISION,
        )

    weights = folder / artifacts.WEIGHTS
    original = weights.read_bytes()
    weights.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    with pytest.raises(DatasetError, match="weight integrity"):
        read()
    payload["weights"]["bytes"] = protocol.artifact_bytes_limit + 1
    meta_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(DatasetError, match="size limit"):
        read()
    meta_path.write_bytes(b'{"malformed":true}')
    with pytest.raises(ValueError):
        read()
    with pytest.raises(DatasetError, match="unsafe registry"):
        artifacts.load(
            folder / ".." / "model",
            protocol,
            expected_meta=hash_file(meta_path, MANIFEST_LIMIT),
            dataset=data.identity,
            fit_digest=prepared.fit_sha256,
            monitor_digest=prepared.monitor_sha256,
            seed=1749,
            device="cpu",
            commit=REVISION,
        )


def test_average_precision_ties_and_slice_definition() -> None:
    timeline = Timeline(np.arange(10, dtype=np.int64) * 10, np.zeros(10), 10, 15)
    report = synthetic_metrics(timeline, [], (Event("case", 30, 50),), (0, 100), 4)
    assert report["average_precision"] == pytest.approx(0.2)
    assert report["positive_prevalence_among_scored_rows"] == pytest.approx(0.2)
    assert report["trapezoidal_pr_auc"] == pytest.approx(0.6)
    assert report["vus_pr_frozen_slice"] == 0
    assert report["vus_pr"] is None


def test_signed_timing_and_unscorable_events() -> None:
    timeline = Timeline(
        np.arange(10, dtype=np.int64) * 10,
        np.array([0.0, 1.0, 1.0, 2.0, 2.0, 1.0, np.nan, np.nan, 1.0, 1.0]),
        10,
        15,
    )
    report = event_timing(
        timeline,
        [Incident(10, 20, 1), Incident(30, 35, 1)],
        (
            Event("prior_and_new", 20, 40),
            Event("missing_scores", 60, 80),
            Event("miss", 80, 99),
        ),
    )
    assert report["event_counts"] == {
        "missed": 1,
        "unscorable": 1,
        "preexisting_only": 0,
        "new_post_onset": 1,
    }
    assert report["preexisting_overlapping_alarms"] == 1
    items = report["events"]
    assert isinstance(items, list) and isinstance(items[0], dict)
    assert items[0]["preexisting_signed_seconds"] == [-10]
    assert items[0]["new_confirmation_signed_seconds"] == [10]
    assert items[0]["first_new_confirmation_seconds"] == 10


def test_fresh_seed_namespace_and_heldout_ledger(tmp_path: Path) -> None:
    protocol = frozen_protocol()
    frozen = experiment(protocol)
    original = Data("synthetic", protocol, LIMITS)
    fresh = FreshData(original, frozen)
    assert fresh.holdout.seed == 91027 and fresh.identity != original.identity
    assert list(original.partition("train")) == list(fresh.partition("train"))
    assert list(original.partition("validation")) == list(fresh.partition("validation"))
    assert list(original.partition("test")) != list(fresh.partition("test"))
    root = tmp_path.resolve() / "runs"
    neural_sig: dict[str, JsonValue] = {"protocol": EXPERIMENT_SHA256, "threshold": 0.123}
    neural_key = f"{original.identity}:tcn:1749:cpu"
    runs.claim(root, neural_key, neural_sig)
    runs.claim(root, neural_key, neural_sig)
    runs.claim(root, f"{fresh.identity}:tcn:1749:cpu", neural_sig)
    with pytest.raises(DatasetError, match="already bound"):
        runs.claim(root, neural_key, {**neural_sig, "threshold": 1.0})
