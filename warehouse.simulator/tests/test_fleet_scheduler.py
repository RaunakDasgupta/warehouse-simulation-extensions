import importlib.util
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def sch():
    name = "fleet_scheduler_module"
    spec = importlib.util.spec_from_file_location(name, ROOT / "warehouse.fms" / "warehouse_fms" / "fleet_scheduler.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def req(sch, rid, priority=5, created=0.0, role="carton", source=(0, 0)):
    return sch.Request(rid, "RetailToPacking", role, priority, created, "AUTOSTORE_OUT", "PACKING_IN", f"LOAD_{rid}", source)


def veh(sch, vid, xy=(0, 0), role="carton", state="idle", battery=80.0, approved=True, commissioned=True):
    return sch.VehicleState(vid, role, state, battery, xy, approved, commissioned)


def test_priority_wins_then_the_oldest_request_goes_first(sch):
    policy = sch.Policy()
    queue = [req(sch, "late-high", 8, created=50), req(sch, "old-low", 3, created=0), req(sch, "first-mid", 5, created=1),
             req(sch, "second-mid", 5, created=1)]
    ordered = [r.id for r in sch.order_requests(queue, now=60, policy=sch.Policy(aging_per_minute=0))]
    assert ordered == ["late-high", "first-mid", "second-mid", "old-low"]  # equal priority and time keep arrival order
    assert policy.aging_cap >= 0


def test_waiting_raises_priority_but_only_up_to_the_cap(sch):
    policy = sch.Policy(aging_per_minute=1.0, aging_cap=4.0)
    low = req(sch, "low", 2, created=0)
    assert sch.effective_priority(low, now=120, policy=policy) == 4.0  # 2 minutes
    assert sch.effective_priority(low, now=6000, policy=policy) == 6.0  # capped at +4
    assert sch.effective_priority(low, now=-5, policy=policy) == 2.0  # never negative aging


def test_a_low_priority_request_is_eventually_served_under_a_steady_high_priority_stream(sch):
    policy = sch.Policy(aging_per_minute=1.0, aging_cap=10.0)
    low = req(sch, "low", 1, created=0)
    waiting, served = [low], None
    for minute in range(1, 40):
        waiting.append(req(sch, f"high-{minute}", 8, created=minute * 60.0))
        chosen = sch.order_requests(waiting, minute * 60.0, policy)[0]  # one vehicle takes one request a minute
        waiting.remove(chosen)
        if chosen.id == "low":
            served = minute
            break
    assert served is not None and served <= 9  # 1 + minutes-waited overtakes 8 after about 8 minutes


def test_without_a_cap_that_covers_the_gap_aging_cannot_overtake(sch):
    policy = sch.Policy(aging_per_minute=1.0, aging_cap=3.0)
    assert sch.effective_priority(req(sch, "low", 1), 10_000, policy) < sch.effective_priority(req(sch, "high", 8), 0, policy)


@pytest.mark.parametrize("changes, reason", [
    ({"approved": False}, "not approved for dispatch"),
    ({"commissioned": False}, "controls are not commissioned"),
    ({"state": "busy"}, "is busy"),
    ({"state": "charging"}, "is charging"),
    ({"state": "fault"}, "has a fault"),
    ({"battery": None}, "battery level is not reported"),
    ({"battery": 20.0}, "battery 20% is below the 30% minimum"),
    ({"role": "pallet"}, "is a pallet vehicle, not carton"),
])
def test_only_eligible_vehicles_get_work_and_the_reason_is_given(sch, changes, reason):
    assert reason in sch.ineligible_reason(veh(sch, "AMR_01", **changes), req(sch, "r"), sch.Policy())
    assert sch.ineligible_reason(veh(sch, "AMR_01"), req(sch, "r"), sch.Policy()) is None


def test_the_nearest_eligible_vehicle_is_chosen_and_each_gets_one_job(sch):
    vehicles = [veh(sch, "AMR_01", (30, 0)), veh(sch, "AMR_02", (5, 0)), veh(sch, "AMR_03", (1, 0), battery=10.0)]
    first, second = req(sch, "first", 9, source=(0, 0)), req(sch, "second", 5, source=(0, 0))
    third = req(sch, "third", 1, source=(0, 0))
    plan = sch.plan_assignments([third, second, first], vehicles, now=0, policy=sch.Policy(), distance=math.dist)
    assert [(a.request.id, a.vehicle) for a in plan.assignments] == [("first", "AMR_02"), ("second", "AMR_01")]
    assert [r.id for r in plan.waiting] == ["third"]
    assert "AMR_03" in plan.notes["third"] and "battery" in plan.notes["third"]


def test_a_request_with_no_vehicle_of_its_role_does_not_block_the_others(sch):
    vehicles = [veh(sch, "AMR_01", (0, 0))]
    stuck = req(sch, "pallet-job", 9, role="pallet")
    other = req(sch, "carton-job", 1)
    plan = sch.plan_assignments([stuck, other], vehicles, now=0, policy=sch.Policy(), distance=math.dist)
    assert [(a.request.id, a.vehicle) for a in plan.assignments] == [("carton-job", "AMR_01")]
    assert [r.id for r in plan.waiting] == ["pallet-job"]


def test_a_vehicle_below_the_charge_threshold_is_sent_to_the_nearest_free_dock(sch):
    policy = sch.Policy(charge_below=35.0, charge_to=90.0)
    vehicles = [veh(sch, "AMR_01", (0, 0), battery=20.0), veh(sch, "AMR_02", (0, 0), battery=60.0),
                veh(sch, "AMR_03", (0, 0), state="busy", battery=10.0), veh(sch, "AGV_01", (0, 0), role="pallet", battery=10.0)]
    docks = {"D1": ((10, 0), "carton", None), "D2": ((3, 0), "carton", None), "D3": ((1, 0), "carton", "AMR_09"),
             "D4": ((2, 0), "pallet", None)}
    orders = sch.charge_orders(vehicles, docks, policy, math.dist)
    assert [(o.action, o.vehicle, o.dock) for o in orders] == [("charge", "AGV_01", "D4"), ("charge", "AMR_01", "D2")]


def test_charging_vehicles_leave_the_dock_only_when_charged_and_a_flat_one_cannot_take_work(sch):
    policy = sch.Policy(charge_to=90.0)
    docks = {"D1": ((0, 0), "carton", "AMR_01"), "D2": ((5, 0), "carton", "AMR_02")}
    vehicles = [veh(sch, "AMR_01", state="charging", battery=95.0), veh(sch, "AMR_02", (5, 0), state="charging", battery=50.0)]
    orders = sch.charge_orders(vehicles, docks, policy, math.dist)
    assert [(o.action, o.vehicle, o.dock) for o in orders] == [("release", "AMR_01", "D1")]
    assert sch.ineligible_reason(vehicles[1], req(sch, "r"), policy) == "AMR_02 is charging"
