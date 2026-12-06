"""Deterministic, labeled telemetry corruption scenarios."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import numpy as np
from pydantic import Field, model_validator

from machinarch.telemetry.acquire import Manifest
from machinarch.telemetry.metropt import CHANNELS

START = datetime(2025, 1, 1, tzinfo=UTC)
CHANNEL_MAP = {channel.name: channel for channel in CHANNELS}


class Fault(StrEnum):
    MISSING = "missing"
    DROPOUT = "dropout"
    SPIKE = "spike"
    DRIFT = "drift"
    STUCK = "stuck"
    DUPLICATE = "duplicate"
    REORDER = "reorder"
    INVALID_DIGITAL = "invalid-digital"


RECORD_FAULTS = {Fault.DROPOUT, Fault.DUPLICATE, Fault.REORDER}
EXPECTED = {
    Fault.MISSING: "Selected channel is missing while other channels remain present.",
    Fault.DROPOUT: "All observations in the interval are absent and replay flags a gap.",
    Fault.SPIKE: "One analog value increases by the configured amplitude.",
    Fault.DRIFT: "The selected analog reading gains a linear offset up to the amplitude.",
    Fault.STUCK: "The selected analog channel reuses the value at the interval start.",
    Fault.DUPLICATE: "Each observation in the interval is repeated at the same timestamp.",
    Fault.REORDER: "Observations in the interval arrive in reverse timestamp order.",
    Fault.INVALID_DIGITAL: "The selected digital channel contains the out-of-domain state 2.",
}


class Scenario(Manifest):
    fault: Fault
    seed: int = Field(ge=0, le=2**32 - 1)
    steps: int = Field(ge=3, le=4096)
    start: int = Field(ge=0)
    length: int = Field(ge=1)
    channel: str | None = None
    amplitude: float = Field(gt=0, le=10000, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_window(self) -> "Scenario":
        end = self.start + self.length
        if end > self.steps:
            raise ValueError("fault window exceeds the generated observation count")
        if self.fault in RECORD_FAULTS:
            if self.channel is not None:
                raise ValueError("observation faults affect all channels")
            if self.fault is Fault.DROPOUT and (
                self.start == 0 or end == self.steps or self.length < 2
            ):
                raise ValueError(
                    "dropout requires at least two steps with observations on both sides"
                )
            if self.fault is Fault.REORDER and self.length < 2:
                raise ValueError("reordering requires at least two observations")
        else:
            channel = CHANNEL_MAP.get(self.channel or "")
            if channel is None:
                raise ValueError("select a registered channel for the fault")
            if self.fault is Fault.INVALID_DIGITAL and channel.kind != "digital":
                raise ValueError("invalid-digital requires a digital channel")
            if self.fault in {Fault.STUCK, Fault.DRIFT, Fault.SPIKE} and channel.kind != "analog":
                raise ValueError("select an analog channel for this fault")
            if self.fault is Fault.SPIKE and self.length != 1:
                raise ValueError("an isolated spike requires a one-step window")
        return self


def timestamp(step: int) -> str:
    return (START + timedelta(seconds=step * 10)).isoformat()


def generate(scenario: Scenario) -> Iterator[dict[str, object]]:
    start, end = scenario.start, scenario.start + scenario.length
    affected = list(CHANNEL_MAP) if scenario.channel is None else [scenario.channel]
    yield {
        "kind": "scenario",
        "source": "synthetic",
        "asset": "synthetic.apu",
        "schema_version": 1,
        **scenario.model_dump(mode="json"),
        "affected_channels": affected,
        "start_inclusive": timestamp(start),
        "end_exclusive": timestamp(end),
        "classification": "sensor_or_acquisition_corruption",
        "expected_behavior": EXPECTED[scenario.fault],
    }
    random = np.random.default_rng(scenario.seed)
    values: list[dict[str, float | None]] = []
    for _ in range(scenario.steps):
        values.append(
            {
                channel.name: (
                    round(index + 1 + float(random.random()) * 0.1, 7)
                    if channel.kind == "analog"
                    else float(index % 2)
                )
                for index, channel in enumerate(CHANNELS)
            }
        )
    order = list(range(scenario.steps))
    if scenario.fault is Fault.REORDER:
        order[start:end] = reversed(order[start:end])
    if scenario.fault is Fault.DROPOUT:
        del order[start:end]
    for step in order:
        row = values[step]
        in_window = start <= step < end
        if in_window and scenario.channel is not None:
            channel = scenario.channel
            value = row[channel]
            assert value is not None
            match scenario.fault:
                case Fault.MISSING:
                    row[channel] = None
                case Fault.SPIKE:
                    row[channel] = value + scenario.amplitude
                case Fault.DRIFT:
                    row[channel] = value + scenario.amplitude * (step - start + 1) / scenario.length
                case Fault.STUCK:
                    row[channel] = values[start][channel]
                case Fault.INVALID_DIGITAL:
                    row[channel] = 2.0
        record: dict[str, object] = {
            "kind": "observation",
            "source": "synthetic",
            "asset": "synthetic.apu",
            "step": step,
            "timestamp": timestamp(step),
            "measurements": row,
            "affected": in_window,
        }
        yield record
        if in_window and scenario.fault is Fault.DUPLICATE:
            yield dict(record)
