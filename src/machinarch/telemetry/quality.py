"""Causal checks over ordered rows and bounded cadence statistics."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Annotated

from pydantic import Field, model_validator

from machinarch.telemetry.acquire import DatasetError, Manifest
from machinarch.telemetry.metropt import CHANNEL_NAMES, CHANNELS, Quality, Regime, valve_state

BASE_COLUMNS = ("source_row", "source_index", "source_timestamp", "clock_s", "clock_regression")
MEASUREMENTS = (*CHANNEL_NAMES, *(f"{name}_quality" for name in CHANNEL_NAMES))
OUTPUT_COLUMNS = (
    *BASE_COLUMNS,
    *MEASUREMENTS,
    "duplicate",
    "conflicting_duplicate",
    "gap_seconds",
    "flatline_mask",
    "regime",
)
ANALOG_COUNT = sum(channel.kind == "analog" for channel in CHANNELS)
COMP = CHANNEL_NAMES.index("comp")
OUTLET = CHANNEL_NAMES.index("dv_electric")
MEASUREMENT_START = len(BASE_COLUMNS)
QUALITY_START = MEASUREMENT_START + len(CHANNEL_NAMES)
MAX_INTERVAL_CLASSES = 4096


class PhysicalRange(Manifest):
    minimum: Annotated[float, Field(allow_inf_nan=False)]
    maximum: Annotated[float, Field(allow_inf_nan=False)]
    rationale: Annotated[str, Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def check_range(self) -> "PhysicalRange":
        if self.minimum > self.maximum or not self.rationale.strip():
            raise ValueError("physical ranges require ordered endpoints and a rationale")
        return self


def measurement(
    text: str, digital: bool, bounds: PhysicalRange | None
) -> tuple[float | None, Quality]:
    if not text.strip():
        return None, Quality.MISSING
    try:
        value = float(text)
    except ValueError:
        return None, Quality.NON_NUMERIC
    if not isfinite(value):
        return None, Quality.NON_FINITE
    if digital and value not in (0.0, 1.0):
        return None, Quality.INVALID_DIGITAL
    if bounds is not None and not bounds.minimum <= value <= bounds.maximum:
        return None, Quality.OUT_OF_RANGE
    return 0.0 if value == 0.0 else value, Quality.VALID


def physical_ranges(ranges: Mapping[str, PhysicalRange]) -> None:
    allowed = {channel.name for channel in CHANNELS if channel.kind == "analog"}
    if not ranges.keys() <= allowed:
        raise DatasetError("physical ranges accept only registered analog channels")


@dataclass
class ClockStats:
    intervals: Counter[int]
    unlisted_positive_intervals: int = 0
    largest_positive: int = 0

    def add(self, delta: int) -> None:
        self.largest_positive = max(self.largest_positive, delta)
        if delta in self.intervals or delta <= 0 or len(self.intervals) < MAX_INTERVAL_CLASSES:
            # Preserve positive classes and aggregate arbitrary negative magnitudes.
            self.intervals[max(-1, delta)] += 1
        else:
            self.unlisted_positive_intervals += 1

    def cadence(self) -> int | None:
        positive = [(count, -delta) for delta, count in self.intervals.items() if delta > 0]
        if not positive:
            return None
        count, negative_delta = max(positive)
        if count <= self.unlisted_positive_intervals:
            raise DatasetError(
                "interval diversity exceeds the capacity for a verified dominant cadence"
            )
        return -negative_delta


class OrderedQuality:
    def __init__(self, cadence: int | None, flatline_after: int) -> None:
        self.cadence = cadence
        self.flatline_after = flatline_after
        self.last_clock: int | None = None
        self.last_measurements: tuple[object, ...] = ()
        self.last_valves = Regime.UNKNOWN
        self.last_analog: list[float | None] = [None] * ANALOG_COUNT
        self.runs = [0] * ANALOG_COUNT
        self.validity = [Counter[Quality]() for _ in CHANNELS]
        self.flatlines = [0] * ANALOG_COUNT
        self.regimes = Counter[Regime]()
        self.missing_rows = 0
        self.invalid_rows = 0
        self.duplicates = 0
        self.conflicts = 0
        self.gaps = 0
        self.missing_estimate = 0
        self.intervals = ClockStats(Counter())

    def apply(self, row: tuple[object, ...]) -> tuple[object, ...]:
        clock = row[3]
        assert isinstance(clock, int)
        delta = 0 if self.last_clock is None else clock - self.last_clock
        if self.last_clock is not None:
            self.intervals.add(delta)
        duplicate = self.last_clock == clock
        measurements = row[MEASUREMENT_START:]
        conflict = duplicate and measurements != self.last_measurements
        self.duplicates += duplicate
        self.conflicts += conflict
        gap = self.cadence is not None and delta * 2 > self.cadence * 3
        if gap and self.cadence is not None:
            self.gaps += 1
            self.missing_estimate += max(0, (delta + self.cadence // 2) // self.cadence - 1)

        comp, outlet = row[MEASUREMENT_START + COMP], row[MEASUREMENT_START + OUTLET]
        assert comp is None or isinstance(comp, float)
        assert outlet is None or isinstance(outlet, float)
        valves = valve_state(comp, outlet)
        regime = valves
        if duplicate:
            regime = Regime.UNKNOWN
        elif (
            valves is not Regime.UNKNOWN
            and self.last_valves is not Regime.UNKNOWN
            and valves != self.last_valves
        ):
            regime = Regime.TRANSITION
        if not duplicate:
            self.last_valves = valves
        elif conflict:
            self.last_valves = Regime.UNKNOWN
        self.regimes[regime] += 1

        mask = 0
        missing = invalid = False
        for index, counts in enumerate(self.validity):
            code = row[QUALITY_START + index]
            assert isinstance(code, int)
            counts[Quality(code)] += 1
            missing |= code == Quality.MISSING
            invalid |= code > Quality.MISSING
        self.missing_rows += missing
        self.invalid_rows += invalid
        if not duplicate:
            for index in range(ANALOG_COUNT):
                value = row[MEASUREMENT_START + index]
                assert value is None or isinstance(value, float)
                if value is not None and not gap and value == self.last_analog[index]:
                    self.runs[index] += 1
                else:
                    self.runs[index] = int(value is not None)
                self.last_analog[index] = value
                if self.runs[index] >= self.flatline_after:
                    mask |= 1 << index
                    self.flatlines[index] += 1
        elif conflict:
            self.runs = [0] * ANALOG_COUNT
            self.last_analog = [None] * ANALOG_COUNT
        if not duplicate:
            self.last_measurements = measurements
        self.last_clock = clock
        # The input's final field fingerprints any unparseable source tokens.
        return (*row[:-1], duplicate, conflict, delta if gap else 0, mask, regime.value)
