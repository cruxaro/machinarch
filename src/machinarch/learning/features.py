"""Shared causal, finite-history feature engine."""

import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import cast

import numpy as np
from numpy.typing import NDArray

from machinarch.telemetry.metropt import CHANNELS, Quality, Regime, logical_bytes, valve_state
from machinarch.telemetry.quality import MEASUREMENT_START, QUALITY_START

Vector = NDArray[np.float64]
ANALOG = tuple(c.name for c in CHANNELS if c.kind == "analog")
STABLE = (Regime.LOADED, Regime.OFF_OR_OFFLOADED)
ROLLING = (1, 5, 6)
PRESSURE = ("tp2_minus_tp3_bar", "tp3_minus_reservoirs_bar")
FEATURES = (
    *ANALOG,
    *(f"{name}_diff" for name in ANALOG),
    *(f"{ANALOG[index]}_{stat}_12" for stat in ("mean", "std", "min", "max") for index in ROLLING),
    *(f"{ANALOG[index]}_ewma_prior" for index in ROLLING),
    *PRESSURE,
    "comp",
    "dv_electric",
    "seconds_since_regime_change_capped",
)
SCHEMA_HASH = hashlib.sha256(logical_bytes(FEATURES)).hexdigest()
NUMERIC_LIMIT = 1e12


@dataclass(frozen=True, slots=True)
class Observation:
    source_row: int
    clock: int
    analog: tuple[float | None, ...]
    comp: float | None
    outlet: float | None
    measurement_reason: str | None = None
    source_timestamp: str | None = None
    measurements: tuple[float | None, ...] | None = None
    quality_codes: tuple[int, ...] | None = None
    acquisition_clock_regression: bool = False

    @classmethod
    def from_replay(cls, row: tuple[object, ...]) -> "Observation":
        """Read only inputs available for this record, excluding M1 derived flags."""
        analog = cast(
            tuple[float | None, ...], row[MEASUREMENT_START : MEASUREMENT_START + len(ANALOG)]
        )
        comp, outlet = cast(
            tuple[float | None, float | None], row[MEASUREMENT_START + 7 : MEASUREMENT_START + 9]
        )
        codes = row[QUALITY_START : QUALITY_START + 9]
        reason = None
        if any(code not in (Quality.VALID, Quality.MISSING) for code in codes):
            reason = "invalid_measurement"
        elif Quality.MISSING in codes:
            reason = "missing_measurement"
        return cls(
            cast(int, row[0]),
            cast(int, row[3]),
            analog,
            comp,
            outlet,
            reason,
            cast(str, row[2]),
            cast(tuple[float | None, ...], row[MEASUREMENT_START:QUALITY_START]),
            cast(tuple[int, ...], row[QUALITY_START : QUALITY_START + len(CHANNELS)]),
            cast(bool, row[4]),
        )

    def logical(self) -> bytes:
        return logical_bytes(
            (
                self.source_row,
                self.clock,
                self.analog,
                self.comp,
                self.outlet,
                self.measurement_reason,
            )
        )


@dataclass(frozen=True, slots=True)
class Feature:
    source_row: int
    clock: int
    regime: Regime
    flatline_mask: int
    values: Vector | None
    ewma_residual: Vector | None
    reason: str | None
    window: Vector | None = None


class FeatureEngine:
    """One-observation update. Partition changes must call reset."""

    def __init__(
        self,
        window: int,
        cadence: int,
        gap_factor: float,
        alpha: float,
        flatline_after: int,
        *,
        temporal: bool = False,
    ) -> None:
        self.window = window
        self.gap_seconds = int(cadence * gap_factor)
        self.elapsed_cap = window * cadence
        self.flatline_after = flatline_after
        self.temporal = temporal
        self.history = np.empty((window, len(ANALOG) + (2 if temporal else 0)), dtype=np.float64)
        weights = (1 - alpha) ** np.arange(window - 1, -1, -1, dtype=np.float64)
        self.weights = weights / weights.sum()
        self.rolling = np.asarray(ROLLING)
        self.reset()

    def _clear(self) -> None:
        self.count = 0
        self.cursor = 0
        self.previous_analog: Vector | None = None
        self.flatline_runs = np.zeros(len(ANALOG), dtype=np.int64)
        self.valves = Regime.UNKNOWN
        self.changed_at: int | None = None

    def reset(self) -> None:
        self.last_clock: int | None = None
        self.last_ordinal: int | None = None
        self._clear()

    def update(self, item: Observation) -> Feature:
        clock, ordinal = item.clock, item.source_row
        previous_clock, previous_ordinal = self.last_clock, self.last_ordinal
        if previous_clock is not None and clock <= previous_clock:
            self._clear()
            reason: str | None = (
                "duplicate_clock" if clock == previous_clock else "clock_regression"
            )
            return Feature(ordinal, clock, Regime.UNKNOWN, 0, None, None, reason)
        self.last_clock, self.last_ordinal = clock, ordinal
        if previous_ordinal is not None and ordinal <= previous_ordinal:
            self._clear()
            return Feature(ordinal, clock, Regime.UNKNOWN, 0, None, None, "source_reordering")
        gap = previous_clock is not None and clock - previous_clock > self.gap_seconds
        if gap:
            self._clear()

        valves = valve_state(item.comp, item.outlet)
        regime = valves
        if self.valves in STABLE and valves in STABLE and valves != self.valves:
            self.changed_at = clock
            regime = Regime.TRANSITION
        if valves is Regime.UNKNOWN:
            self.changed_at = None
        self.valves = valves

        if item.measurement_reason or any(
            value is None for value in (*item.analog, item.comp, item.outlet)
        ):
            self._clear()
            return Feature(
                ordinal,
                clock,
                regime,
                0,
                None,
                None,
                item.measurement_reason or "missing_measurement",
            )
        if self.temporal and (item.comp not in (0, 1) or item.outlet not in (0, 1)):
            self._clear()
            return Feature(ordinal, clock, regime, 0, None, None, "invalid_measurement")
        analog = np.asarray(item.analog, dtype=np.float64)
        if not np.isfinite(analog).all() or (np.abs(analog) > NUMERIC_LIMIT).any():
            self._clear()
            return Feature(ordinal, clock, regime, 0, None, None, "numerical_domain")

        previous = self.previous_analog
        if previous is None:
            self.flatline_runs.fill(1)
        else:
            self.flatline_runs = np.where(analog == previous, self.flatline_runs + 1, 1)
        mask = sum(1 << int(i) for i in np.flatnonzero(self.flatline_runs >= self.flatline_after))
        self.previous_analog = analog
        values = residual = sequence = None
        reason = None
        if gap:
            reason = "gap_reset"
        elif self.count < self.window:
            reason = "warmup"
        elif regime not in STABLE:
            reason = "unsupported_regime"
        elif self.temporal:
            # Skip the oldest reading and append the current, causally aligned input.
            sequence = np.empty_like(self.history)
            indexes = (self.cursor + np.arange(1, self.window)) % self.window
            sequence[:-1] = self.history[indexes]
            sequence[-1, : len(ANALOG)] = analog
            sequence[-1, -2:] = (cast(float, item.comp), cast(float, item.outlet))
        else:
            # Ring history excludes the current reading until its prior-state deviation is computed.
            prior = np.roll(self.history, -self.cursor, axis=0)
            ewma = self.weights @ prior
            residual = analog - ewma
            rolling = np.concatenate((prior[1:, self.rolling], analog[self.rolling][None, :]))
            values = np.concatenate(
                (
                    analog,
                    analog - prior[-1],
                    rolling.mean(axis=0),
                    rolling.std(axis=0),
                    rolling.min(axis=0),
                    rolling.max(axis=0),
                    ewma[self.rolling],
                    (
                        analog[0] - analog[1],
                        analog[1] - analog[4],
                        cast(float, item.comp),
                        cast(float, item.outlet),
                        float(
                            self.elapsed_cap
                            if self.changed_at is None
                            else min(self.elapsed_cap, clock - self.changed_at)
                        ),
                    ),
                )
            )
        self.history[self.cursor, : len(ANALOG)] = analog
        if self.temporal:
            self.history[self.cursor, -2:] = (cast(float, item.comp), cast(float, item.outlet))
        self.cursor = (self.cursor + 1) % self.window
        self.count = min(self.window, self.count + 1)
        return Feature(ordinal, clock, regime, mask, values, residual, reason, sequence)

    def transform(self, observations: Iterable[Observation]) -> Iterator[Feature]:
        for observation in observations:
            yield self.update(observation)
