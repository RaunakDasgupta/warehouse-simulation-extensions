import importlib.util
import math
import sys
from pathlib import Path

import pytest

FMS = Path(__file__).parents[2] / "warehouse.fms" / "warehouse_fms"


def load(name):
    spec = importlib.util.spec_from_file_location(f"step6_{name}", FMS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def com():
    return load("commissioning")


@pytest.fixture(scope="module")
def bat():
    return load("battery")


GOAL = (10.0, 5.0, math.radians(90))


def run(gate, samples):
    return [gate.feed(t, pose, v, w) for t, pose, v, w in samples]


def test_docking_needs_every_target_held_for_the_whole_dwell(com):
    inside = (10.02, 5.0, math.radians(91.5))
    gate = com.DockingGate(GOAL)
    assert run(gate, [(0.0, inside, 0.0, 0.0), (0.4, inside, 0.0, 0.0)]) == [False, False]
    assert gate.feed(0.5, inside, 0.0, 0.0) is True and gate.worst["xy_m"] == pytest.approx(0.02)
    assert gate.feed(0.6, (12, 5, 0), 1.0, 0.0) is True  # a pass is not undone later


@pytest.mark.parametrize("pose, v, w", [
    ((10.04, 5.0, math.radians(90)), 0.0, 0.0),  # 4 cm off
    ((10.0, 5.0, math.radians(93)), 0.0, 0.0),  # 3 degrees off
    ((10.0, 5.0, math.radians(90)), 0.02, 0.0),  # still moving
    ((10.0, 5.0, math.radians(90)), 0.0, math.radians(2)),  # still turning
])
def test_each_criterion_blocks_the_pass_and_a_break_restarts_the_dwell(com, pose, v, w):
    gate = com.DockingGate(GOAL)
    assert not any(run(gate, [(0.0, pose, v, w), (1.0, pose, v, w), (2.0, pose, v, w)]))
    good = (10.0, 5.0, math.radians(90))
    gate = com.DockingGate(GOAL)
    gate.feed(0.0, good), gate.feed(0.4, good)
    gate.feed(0.45, pose, v, w)  # one bad sample
    assert gate.feed(0.9, good) is False and gate.feed(1.5, good) is True


def test_docking_rejects_bad_samples(com):
    gate = com.DockingGate(GOAL)
    gate.feed(1.0, GOAL)
    with pytest.raises(ValueError):
        gate.feed(0.5, GOAL)
    with pytest.raises(ValueError):
        gate.feed(2.0, (math.nan, 0, 0))


def test_loaded_radius_covers_vehicle_and_load_from_the_turning_centre(com):
    vehicle = com.box_corners((-1.7, -0.58), (1.34, 0.58))
    pallet = com.box_corners((0.9, -0.6), (2.1, 0.6))
    assert com.loaded_radius(vehicle, pallet) == pytest.approx(math.hypot(2.1, 0.6) + 0.1, abs=1e-3)
    assert com.loaded_radius(vehicle, []) == pytest.approx(math.hypot(1.7, 0.58) + 0.1, abs=1e-3)
    with pytest.raises(ValueError):
        com.loaded_radius([], [])


def test_the_ledger_validates_a_port_only_when_every_pair_passed(com, tmp_path):
    ledger = com.Ledger()
    ledger.record(com.Entry("AMR_01", "carton", "PACKING_IN", {"xy_m": 0.01}, "2026-12-07T00:00:00Z"))
    ledger.record(com.Entry("AMR_02", "carton", "PACKING_IN", {"xy_m": 0.05}, "2026-12-07T00:00:00Z", passed=False))
    ok, missing = ledger.docking_evidenced("PACKING_IN", [("AMR_01", "carton"), ("AMR_02", "carton")])
    assert not ok and missing == [("AMR_02", "carton")]
    ledger.record(com.Entry("AMR_02", "carton", "PACKING_IN", {"xy_m": 0.02}, "2026-12-07T01:00:00Z"))
    path = tmp_path / "ledger.json"
    ledger.save(path)
    again = com.Ledger.load(path)
    assert again.docking_evidenced("PACKING_IN", [("AMR_01", "carton"), ("AMR_02", "carton")]) == (True, [])
    assert again.docking_evidenced("SHIPPING_IN", [("AMR_01", "carton")])[0] is False
    assert com.Ledger.load(tmp_path / "none.json").entries == {}


def test_battery_drains_with_distance_and_load_and_ignores_teleports(bat):
    bank = bat.BatteryBank(bat.Rates(idle_per_hour=0, per_km=10, loaded_extra=0.5))
    bank.seed("AMR_01", 100), bank.seed("AMR_02", 100)
    bank.seed("AMR_01", 50)  # a tracked vehicle keeps its own level
    for t in range(1, 11):
        bank.advance("AMR_01", (t * 2.0, 0), 1.0)
        bank.advance("AMR_02", (t * 2.0, 0), 1.0, loaded=True)
    assert bank.level["AMR_01"] == pytest.approx(99.82, abs=0.001) and bank.level["AMR_02"] == pytest.approx(99.73, abs=0.001)  # the first sample only sets the start
    before = bank.level["AMR_01"]
    bank.advance("AMR_01", (5000, 0), 1.0)  # a jump is a reset, not 5 km of driving
    assert bank.level["AMR_01"] == pytest.approx(before)
    assert bank.advance("GHOST", (0, 0), 1.0) is None


def test_battery_charges_only_while_parked_on_a_dock_and_is_capped(bat):
    bank = bat.BatteryBank(bat.Rates(idle_per_hour=0, charge_per_hour=3600, dock_radius=0.5))
    bank.seed("AGV_01", 10)
    docks = [(0.0, 0.0)]
    bank.advance("AGV_01", (0.0, 0.0), 0.0, docks)
    assert bank.charging("AGV_01", (0.1, 0.0), docks) and not bank.charging("AGV_01", (2.0, 0.0), docks)
    assert bank.advance("AGV_01", (0.1, 0.0), 30.0, docks) == pytest.approx(40.0)
    assert bank.advance("AGV_01", (0.1, 0.0), 1000.0, docks) == 100.0
    assert not bank.charging("AGV_01", (0.1, 0.0), docks)  # full
    bank.level["AGV_01"] = 50.0
    assert bank.advance("AGV_01", (3.0, 0.0), 30.0, docks) == pytest.approx(50.0, abs=0.5)  # off the dock: no charge
