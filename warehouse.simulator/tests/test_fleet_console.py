import importlib.util
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
FMS = ROOT / "warehouse.fms" / "warehouse_fms"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, FMS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mods():
    load("route_network", "route_network.py")
    load("fleet_scheduler", "fleet_scheduler.py")
    return load("fleet_console_module", "fleet_console.py")


def plan(role="carton"):
    return {"route": "/World/Fleet/Missions/RetailToPacking", "role": role,
            "goals": [{"port": "/World/Fleet/Ports/AUTOSTORE_OUT", "position": (10.0, 0.0, 0.0)},
                      {"port": "/World/Fleet/Ports/PACKING_IN", "position": (30.0, 0.0, 0.0)}]}


def test_endpoints_are_the_port_names(mods):
    assert mods.endpoints(plan()) == ("AUTOSTORE_OUT", "PACKING_IN")


def test_vehicle_states_combine_approval_controls_battery_and_activity(mods):
    records = [{"id": "AMR_01", "role": "carton", "approved": True, "battery": 80.0},
               {"id": "AMR_02", "role": "carton", "approved": True, "battery": 20.0},
               {"id": "AMR_03", "role": "trolley", "approved": False, "battery": None}]
    field = {"AMR_01": ((1.0, 2.0), 0.8), "AMR_02": ((3.0, 4.0), 0.8)}
    states = {s.id: s for s in mods.vehicle_states(records, controls={"AMR_01", "AMR_02"}, busy={"AMR_02"}, field=field,
                                                    interlocked={"AMR_03"}, charging=set())}
    assert (states["AMR_01"].state, states["AMR_01"].xy, states["AMR_01"].commissioned) == ("idle", (1.0, 2.0), True)
    assert states["AMR_02"].state == "busy" and states["AMR_02"].battery == 20.0
    assert states["AMR_03"].state == "fault" and states["AMR_03"].commissioned is False and states["AMR_03"].xy == (0.0, 0.0)


def test_routes_come_from_the_network_or_none_for_free_planning(mods):
    rn = sys.modules["route_network"]
    nodes = [{"id": "AUTOSTORE_OUT", "kind": "port", "x": 10.0, "y": 0.0, "port": "AUTOSTORE_OUT"},
             {"id": "PACKING_IN", "kind": "port", "x": 30.0, "y": 0.0, "port": "PACKING_IN"}]
    edges = [{"id": "E1", "a": "AUTOSTORE_OUT", "b": "PACKING_IN", "points": [[10.0, 0.0], [30.0, 0.0]]}]
    network = rn.Network.from_dict({"nodes": nodes, "edges": edges, "resources": []})
    assert mods.plan_routes(None, plan(), (10.0, 0.0), {}) is None
    legs = mods.plan_routes(network, plan(), (10.0, 0.0), {"carton": 180.0})
    assert legs[1][0] == (10.0, 0.0) and legs[1][-1] == (30.0, 0.0)
    with pytest.raises(ValueError, match="not on the route network"):
        mods.plan_routes(network, plan(), (90.0, 90.0), {"carton": 180.0})


def test_held_resources_name_the_owner_and_who_is_waiting(mods):
    grants = {"AMR_01": ({(0, 0)}, {"J3", "N1"})}
    jobs = [type("Job", (), {"vehicle": "AMR_01", "state": "Moving", "detail": "Following granted path to source"})(),
            type("Job", (), {"vehicle": "AGV_01", "state": "Waiting", "detail": "Waiting for AMR_01 at J3"})(),
            type("Job", (), {"vehicle": "AGV_02", "state": "Waiting", "detail": ""})()]
    rows = mods.held_rows(grants, jobs)
    assert rows == ["J3: held by AMR_01 (waiting: AGV_01 — Waiting for AMR_01 at J3)", "N1: held by AMR_01"]
    assert mods.held_rows({}, jobs[:1]) == []


def test_queue_text_shows_effective_priority_and_why_a_request_waits(mods):
    sch = sys.modules["fleet_scheduler"]
    queue = [sch.Request("r1", "RetailToPacking", "carton", 5, 0.0, "A", "B", "LOAD_1"),
             sch.Request("r2", "RetailToPacking", "carton", 8, 30.0, "A", "B", "LOAD_2")]
    rows = mods.queue_rows(queue, now=120.0, policy=sch.Policy(aging_per_minute=1.0), notes={"r1": "AMR_01 is busy"})
    assert rows[0].startswith("LOAD_2") and "priority 8 (effective 9.5)" in rows[0]
    assert rows[1].startswith("LOAD_1") and "effective 7" in rows[1] and rows[1].endswith("— AMR_01 is busy")


def test_a_load_id_must_be_new(mods):
    assert mods.new_load_error(" ", set()) == "Enter a load / transport ID (1-128 characters)"
    assert mods.new_load_error("x" * 129, set()) == "Enter a load / transport ID (1-128 characters)"
    assert mods.new_load_error("LOAD_1", {"LOAD_1"}) == "LOAD_1 is already queued or moving"
    assert mods.new_load_error("LOAD_2", {"LOAD_1"}) is None
