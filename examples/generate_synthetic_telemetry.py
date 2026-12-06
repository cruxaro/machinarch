"""Print the canonical synthetic M0 fixture as JSON Lines."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from random import Random

from machinarch.telemetry import TelemetrySample, Validity

SEED = 1749
START = datetime(2025, 1, 1, tzinfo=UTC)


def fixture_lines(seed: int = SEED) -> Iterator[str]:
    """Yield 12 labeled samples with one gap and one sensor fault."""
    random = Random(seed)
    for step in range(6):
        timestamp = START + timedelta(seconds=step)
        for channel, baseline in (("synthetic.pressure", 800), ("synthetic.vibration", 120)):
            noise = int(random.random() * 21) - 10
            validity = Validity.VALID
            if step == 2 and channel == "synthetic.pressure":
                validity = Validity.MISSING
            if step == 4 and channel == "synthetic.vibration":
                validity = Validity.SENSOR_FAULT
            sample = TelemetrySample(
                timestamp=timestamp,
                channel=channel,
                value=(baseline + noise) / 100 if validity == Validity.VALID else None,
                validity=validity,
            )
            record = {"source": "synthetic", "seed": seed, "sample": sample.model_dump(mode="json")}
            yield json.dumps(record, separators=(",", ":"), allow_nan=False)


if __name__ == "__main__":
    for line in fixture_lines():
        print(line)
