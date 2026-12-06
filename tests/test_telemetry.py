import json
import string
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from machinarch.telemetry import TelemetrySample, Validity

STAMP = "2025-01-01T04:20:00+04:20"


def sample(**changes: object) -> TelemetrySample:
    payload: dict[str, object] = {
        "timestamp": STAMP,
        "channel": "compressor.oil_temp",
        "value": 0.0,
        "validity": "valid",
    }
    payload.update(changes)
    return TelemetrySample.model_validate_json(json.dumps(payload))


def test_timestamp_normalizes_to_utc() -> None:
    record = sample()
    assert record.timestamp == datetime(2025, 1, 1, tzinfo=UTC)
    assert record.timestamp.tzinfo is UTC
    assert record.value == 0.0


@pytest.mark.parametrize(
    "changes",
    [
        {"timestamp": "2025-01-02T03:04:05"},
        {"timestamp": "2025-01-02T03:04:05-00:00"},
        {"timestamp": "2025-01-02T03:04:05+03:60"},
        {"timestamp": "2025-02-31T03:04:05Z"},
        {"timestamp": "2025-01-01T03:04:05.1234567Z"},
        {"timestamp": "0001-01-01T00:00:00+01:00"},
        {"timestamp": 1735689600},
        {"timestamp": True},
        {"channel": ""},
        {"channel": "bad..channel"},
        {"channel": "bad\n"},
        {"channel": "BAD"},
        {"channel": "9bad"},
        {"channel": "a" * 65},
        {"value": True},
        {"value": "2.25"},
        {"value": None},
        {"validity": "missing"},
        {"validity": "healthy"},
        {"validity": "sensor_fault"},
        {"extra": 1},
    ],
)
def test_invalid_samples(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        sample(**changes)


@pytest.mark.parametrize("omitted", ["timestamp", "channel", "value", "validity"])
def test_all_fields_are_required(omitted: str) -> None:
    payload = sample().model_dump(mode="json", exclude={omitted})
    with pytest.raises(ValidationError):
        TelemetrySample.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize("validity", [Validity.MISSING, Validity.SENSOR_FAULT])
def test_unavailable_values_are_null(validity: Validity) -> None:
    record = sample(validity=validity.value, value=None)
    assert record.validity is validity
    assert record.value is None


@given(st.floats(allow_nan=False, allow_infinity=False))
def test_finite_measurements_round_trip(value: float) -> None:
    record = sample(value=value)
    assert TelemetrySample.model_validate_json(record.model_dump_json()) == record


@given(st.sampled_from([float("nan"), float("inf"), -float("inf")]))
def test_nonfinite_measurements_are_rejected(value: float) -> None:
    with pytest.raises(ValidationError):
        sample(value=value)


@given(st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=64))
def test_ascii_channel_round_trips(channel: str) -> None:
    assert sample(channel=channel).channel == channel


def test_fixture_reproduces_and_labels_every_record() -> None:
    expected = Path("examples/synthetic_telemetry.jsonl").read_text(encoding="utf-8")
    command = [sys.executable, "examples/generate_synthetic_telemetry.py"]
    for _ in range(2):
        result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=10)
        assert result.stdout == expected

    lines = [json.loads(line) for line in expected.splitlines()]
    assert len(lines) == 12
    assert {line["source"] for line in lines} == {"synthetic"}
    assert {line["seed"] for line in lines} == {1749}
    records = [TelemetrySample.model_validate_json(json.dumps(line["sample"])) for line in lines]
    assert all(record.channel.startswith("synthetic.") for record in records)
    assert {record.validity for record in records} == set(Validity)
    order = [(record.timestamp, record.channel) for record in records]
    assert order == sorted(set(order))
