from typing import cast

import pytest
from hypothesis import given
from hypothesis import strategies as st

from machinarch.telemetry.synthetic import RECORD_FAULTS, Fault, Scenario, generate


def scenario(fault: Fault, seed: int = 17) -> Scenario:
    channel = (
        None if fault in RECORD_FAULTS else "comp" if fault is Fault.INVALID_DIGITAL else "tp2"
    )
    return Scenario(
        fault=fault,
        seed=seed,
        steps=12,
        start=4,
        length=1 if fault is Fault.SPIKE else 3,
        channel=channel,
        amplitude=5.0,
    )


@pytest.mark.parametrize("fault", list(Fault))
def test_fault_contract(fault: Fault) -> None:
    spec = scenario(fault)
    manifest, *records = generate(spec)
    assert manifest["source"] == "synthetic"
    assert manifest["classification"] == "sensor_or_acquisition_corruption"
    assert manifest["start_inclusive"] == "2025-01-01T00:00:40+00:00"
    assert manifest["expected_behavior"]
    affected = [record for record in records if record["affected"]]
    clocks = [record["step"] for record in records]
    measurements = [cast(dict[str, float | None], record["measurements"]) for record in affected]
    match fault:
        case Fault.DROPOUT:
            assert len(records) == 9 and set(clocks).isdisjoint({4, 5, 6})
        case Fault.DUPLICATE:
            assert len(records) == 15 and clocks[4:10] == [4, 4, 5, 5, 6, 6]
        case Fault.REORDER:
            assert clocks[4:7] == [6, 5, 4]
        case Fault.MISSING:
            assert len(affected) == 3 and all(row["tp2"] is None for row in measurements)
        case Fault.INVALID_DIGITAL:
            assert len(affected) == 3 and all(row["comp"] == 2.0 for row in measurements)
        case Fault.STUCK:
            assert len(affected) == 3 and len({row["tp2"] for row in measurements}) == 1
        case Fault.SPIKE:
            assert len(affected) == 1 and cast(float, measurements[0]["tp2"]) > 6.0
        case Fault.DRIFT:
            assert len(affected) == 3
            values = [cast(float, row["tp2"]) for row in measurements]
            assert values == sorted(set(values))


@given(st.sampled_from(list(Fault)), st.integers(min_value=0, max_value=2**32 - 1))
def test_scenario_replays_identically(fault: Fault, seed: int) -> None:
    assert list(generate(scenario(fault, seed))) == list(generate(scenario(fault, seed)))
