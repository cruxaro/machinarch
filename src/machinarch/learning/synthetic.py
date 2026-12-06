"""A labeled synthetic compressor process, separate from sensor-fault fixtures."""

import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np

from machinarch.learning.features import Observation
from machinarch.learning.protocol import PARTITIONS, Partition, Protocol

CADENCE = 10
REGIME_STEPS = 240
EVENT_NAMES = ("pressure_deviation", "relationship_change", "gradual_degradation", "oscillation")


@dataclass(frozen=True)
class Event:
    label: str
    start: int
    end: int


def events(protocol: Protocol, partition: Partition) -> tuple[Event, ...]:
    if partition == "train":
        return ()
    start, _ = protocol.synthetic.bounds(partition)
    return tuple(
        Event(label, start + CADENCE * first, start + CADENCE * last)
        for label, (first, last) in zip(EVENT_NAMES, protocol.synthetic_events, strict=True)
    )


def observations(
    protocol: Protocol, partition: Partition, *, test_seed: int | None = None
) -> Iterator[Observation]:
    index = PARTITIONS.index(partition)
    clock, _ = protocol.synthetic.bounds(partition)
    if test_seed is not None and partition != "test":
        raise ValueError("a holdout seed is only for the test partition")
    rng = np.random.default_rng(protocol.synthetic_seeds[index] if test_seed is None else test_seed)
    noise = np.zeros(7)
    for step in range(protocol.synthetic_steps):
        loaded = int((step // REGIME_STEPS) % 2 == 0)
        change_age = step % REGIME_STEPS
        # Valve switches are normal. Pressure and temperature briefly lag control state.
        load = (
            loaded if step < REGIME_STEPS else loaded + (1 - 2 * loaded) * math.exp(-change_age / 5)
        )
        noise = 0.83 * noise + rng.normal(0, 0.025, len(noise))
        pressure = 8.45 + 0.82 * load + 0.11 * math.sin(step / 32) + noise[1]
        base = np.array(
            [
                pressure - 0.42 + noise[0],
                pressure,
                pressure - 0.13 + noise[2],
                0.10 + 0.7 * (1 - load) + abs(noise[3]),
                pressure - 0.33 + noise[4],
                51 + 4.3 * load + noise[5] * 3,
                4 + 3.1 * load + noise[6],
            ]
        )
        if partition != "train":
            for injection, (first, last) in enumerate(protocol.synthetic_events):
                if not first <= step < last:
                    continue
                elapsed = step - first
                if injection == 0:
                    base[[0, 1, 2, 4]] -= 1.15
                elif injection == 1:
                    base[4] -= 0.9
                    base[6] += 0.8
                elif injection == 2:
                    factor = elapsed / (last - first)
                    base[1] -= 0.95 * factor
                    base[5] += 8 * factor
                    base[6] += 1.2 * factor
                else:
                    wave = math.sin(2 * math.pi * elapsed / 9)
                    base[[0, 1, 2, 4]] += 0.66 * wave
                    base[6] += 0.4 * wave
        yield Observation(
            1 + index * protocol.synthetic_steps + step,
            clock + step * CADENCE,
            tuple(map(float, base)),
            float(1 - loaded),
            float(loaded),
        )
