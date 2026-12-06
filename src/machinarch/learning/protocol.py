"""Frozen chronological evaluation protocol and training-only cadence."""

import hashlib
from collections import Counter
from collections.abc import Iterable
from importlib.resources import files
from typing import Annotated, Literal

from pydantic import Field, model_validator

from machinarch.telemetry.acquire import DatasetError, Manifest
from machinarch.telemetry.metropt import clock_seconds

DatasetKind = Literal["metropt3", "synthetic"]
Partition = Literal["train", "validation", "test"]
PROTOCOL_SHA256 = "af4b8e4c6a47597e1ac6efade9e625292ee0e657c514048539fc542dcd60e5fb"
PARTITIONS: tuple[Partition, ...] = ("train", "validation", "test")


class Split(Manifest):
    train_start: str
    validation_start: str
    test_start: str
    end: str

    def bounds(self, phase: Partition) -> tuple[int, int]:
        index = PARTITIONS.index(phase)
        starts = (self.train_start, self.validation_start, self.test_start, self.end)
        return clock_seconds(starts[index]), clock_seconds(starts[index + 1])

    @model_validator(mode="after")
    def ordered(self) -> "Split":
        if any(begin >= end for begin, end in map(self.bounds, PARTITIONS)):
            raise ValueError("partitions must have strictly increasing source clocks")
        return self


class AlarmPolicy(Manifest):
    incidents_per_day: Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)]
    persistence: Annotated[int, Field(ge=1, le=100)]
    minimum_seconds: Annotated[int, Field(ge=0, le=3600)]
    merge_seconds: Annotated[int, Field(ge=0, le=3600)]
    cooldown_seconds: Annotated[int, Field(ge=0, le=3600)]
    hysteresis_ratio: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]


class Protocol(Manifest):
    version: Literal[1]
    id: Literal["machinarch-classical-v1"]
    metropt3: Split
    synthetic: Split
    clock: Literal["unoffset_source_civil_seconds"]
    cadence: Literal["training_positive_delta_mode"]
    embargo_seconds: Annotated[int, Field(ge=1, le=3600)]
    window_rows: Annotated[int, Field(ge=3, le=64)]
    gap_factor: Annotated[float, Field(ge=1, le=2, allow_inf_nan=False)]
    ewma_alpha: Annotated[float, Field(gt=0, lt=1, allow_inf_nan=False)]
    flatline_after: Annotated[int, Field(ge=2, le=100_000)]
    seed: Annotated[int, Field(ge=0, le=2**32 - 1)]
    minimum_regime_rows: Annotated[int, Field(ge=2, le=20_000)]
    max_training_rows_per_regime: Annotated[int, Field(ge=2, le=20_000)]
    pca_components: Annotated[int, Field(ge=1, le=16)]
    forest_trees: Annotated[int, Field(ge=1, le=64)]
    forest_samples: Annotated[int, Field(ge=2, le=512)]
    quantiles: Annotated[tuple[float, ...], Field(min_length=1, max_length=16)]
    alarm: AlarmPolicy
    synthetic_seeds: tuple[int, int, int]
    synthetic_steps: Annotated[int, Field(ge=100, le=10_000)]
    synthetic_events: tuple[tuple[int, int], ...]
    synthetic_vus_slice: tuple[int, int]
    synthetic_vus_max_buffer: Annotated[int, Field(ge=1, le=64)]

    def split(self, dataset: DatasetKind) -> Split:
        return self.metropt3 if dataset == "metropt3" else self.synthetic

    @model_validator(mode="after")
    def consistent(self) -> "Protocol":
        if (
            tuple(sorted(set(self.quantiles))) != self.quantiles
            or not all(0 < q < 1 for q in self.quantiles)
            or self.minimum_regime_rows > self.max_training_rows_per_regime
            or len(set(self.synthetic_seeds)) != 3
            or len(self.synthetic_events) != 4
        ):
            raise ValueError("invalid evaluation settings")
        return self


def frozen_protocol() -> Protocol:
    payload = files("machinarch.learning").joinpath("protocol-v1.json").read_bytes()
    if hashlib.sha256(payload).hexdigest() != PROTOCOL_SHA256:
        raise DatasetError("the frozen evaluation protocol has changed")
    return Protocol.model_validate_json(payload)


def training_cadence(clocks: Iterable[int], protocol: Protocol) -> int:
    """Determine a positive cadence using clocks already restricted to training."""
    counts: Counter[int] = Counter()
    prior: int | None = None
    for clock in clocks:
        if prior is not None and 0 < clock - prior <= protocol.embargo_seconds:
            counts[clock - prior] += 1
        prior = clock
    if not counts:
        raise DatasetError("training cadence unavailable")
    cadence = min(counts, key=lambda delta: (-counts[delta], delta))
    if protocol.window_rows * int(cadence * protocol.gap_factor) > protocol.embargo_seconds:
        raise DatasetError("fitted training cadence exceeds the frozen dependency embargo")
    return cadence
