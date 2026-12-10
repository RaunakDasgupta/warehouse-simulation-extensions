import copy
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def rn():
    name = "route_network_module"
    spec = importlib.util.spec_from_file_location(name, ROOT / "warehouse.fms" / "warehouse_fms" / "route_network.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def build(rn, **override):
    """Ports PA, PB, PC around one controlled junction J, a holding node on every approach, and a charge dock."""
    nodes = {
        "PA": ("port", 0, 0, "A"), "HA": ("holding", 6, 0, None), "J": ("junction", 10, 0, None),
        "HB": ("holding", 14, 0, None), "PB": ("port", 20, 0, "B"), "HC": ("holding", 10, 6, None),
        "PC": ("port", 10, 12, "C"), "HD": ("holding", 10, -6, None), "D1": ("dock", 10, -12, "D1"),
    }
    lanes = [("PA", "HA"), ("HA", "J"), ("J", "HB"), ("HB", "PB"), ("J", "HC"), ("HC", "PC"), ("J", "HD"), ("HD", "D1")]
    data = {
        "nodes": [{"id": k, "kind": v[0], "x": v[1], "y": v[2], "port": v[3]} for k, v in nodes.items()],
        "edges": [{"id": f"{a}-{b}", "a": a, "b": b, "points": [[nodes[a][1], nodes[a][2]], [nodes[b][1], nodes[b][2]]]}
                  for a, b in lanes],
        "resources": [{"name": "J1", "kind": "junction", "bounds": [7, -3, 13, 3]}],
    }
    for key, value in override.items():
        data[key] = value
    return rn.Network.from_dict(data), data


def spec(rn, **override):
    values = dict(
        ports={"A": (0, 0), "B": (20, 0), "C": (10, 12)},
        docks={"D1": (10, -12, "carton")},
        journeys=[("RetailToB", "carton", "A", "B"), ("RetailToC", "carton", "A", "C")],
        radii={"carton": 0.8, "pallet": 1.8, "trolley": 1.4},
    )
    values.update(override)
    return rn.Spec(**values)


def codes(issues):
    return sorted({i.code for i in issues})


def test_a_consistent_network_has_no_issues(rn):
    network, _ = build(rn)
    assert rn.validate(network, spec(rn)) == []


def test_round_trip_and_hash_change_with_every_edit(rn):
    network, data = build(rn)
    assert rn.Network.from_dict(network.to_dict()).hash() == network.hash() and len(network.hash()) == 64
    edited = copy.deepcopy(data)
    edited["edges"][0]["points"][1] = [6, 0.5]
    assert rn.Network.from_dict(edited).hash() != network.hash()
    reordered = copy.deepcopy(data)
    reordered["nodes"].reverse()
    assert rn.Network.from_dict(reordered).hash() == network.hash()  # order of authoring does not matter


def test_routes_follow_the_lanes_and_name_the_resources_they_cross(rn):
    network, _ = build(rn)
    route = rn.route(network, "PA", "PB", "carton")
    assert route.nodes == ["PA", "HA", "J", "HB", "PB"] and route.resources == ["J1"]
    assert route.points[0] == (0, 0) and route.points[-1] == (20, 0) and route.length == pytest.approx(20)
    assert rn.route(network, "PA", "PA", "carton").nodes == ["PA"]
    assert rn.nearest_node(network, (10.2, 11.9), 1.0) == "PC" and rn.nearest_node(network, (50, 50), 1.0) is None


def test_one_way_lanes_are_only_used_in_their_direction(rn):
    network, data = build(rn)
    data["edges"][1]["one_way"] = True  # HA -> J
    one_way = rn.Network.from_dict(data)
    assert rn.route(one_way, "PA", "PB", "carton") is not None and rn.route(one_way, "PB", "PA", "carton") is None
    issues = rn.validate(one_way, spec(rn, journeys=[("Back", "carton", "B", "A")]))
    assert codes(issues) == ["connectivity"]


def test_a_missing_junction_resource_is_reported(rn):
    network, _ = build(rn, resources=[])
    assert codes(rn.validate(network, spec(rn))) == ["resources"]


def test_every_approach_to_a_junction_needs_a_holding_point(rn):
    _, data = build(rn)
    data["nodes"] = [dict(n, kind="via") if n["id"] == "HC" else n for n in data["nodes"]]
    issues = rn.validate(rn.Network.from_dict(data), spec(rn))
    assert codes(issues) == ["holding"] and issues[0].subject == "HC"


def test_ports_and_docks_must_sit_on_their_docking_poses(rn):
    network, _ = build(rn)
    assert codes(rn.validate(network, spec(rn, ports={"A": (0.5, 0), "B": (20, 0), "C": (10, 12)}))) == ["docking"]
    assert codes(rn.validate(network, spec(rn, docks={"D1": (10, -12, "carton"), "D2": (30, 30, "carton")}))) == ["docking"]
    assert codes(rn.validate(network, spec(rn, ports={"A": (0, 0), "B": (20, 0), "C": (10, 12), "X": (1, 1)}))) == ["docking"]


def test_loaded_clearance_is_checked_per_role_and_limits_who_may_use_a_lane(rn):
    network, data = build(rn)
    narrow = lambda points: 1.0  # 1 m of free space around every lane
    issues = rn.validate(network, spec(rn, clearance=narrow, journeys=[("Bulk", "pallet", "A", "B")]))
    assert "clearance" in codes(issues)
    data["edges"] = [dict(e, roles=["carton"]) for e in data["edges"]]
    restricted = rn.Network.from_dict(data)
    assert codes(rn.validate(restricted, spec(rn, clearance=narrow))) == []
    assert codes(rn.validate(restricted, spec(rn, clearance=narrow, journeys=[("Bulk", "pallet", "A", "B")]))) == ["connectivity"]


def test_sharp_turns_are_refused_for_vehicles_that_cannot_pivot(rn):
    _, data = build(rn)
    data["edges"][0]["points"] = [[0, 0], [3, 0], [3, 3], [6, 0]]  # a hairpin on the first lane
    network = rn.Network.from_dict(data)
    pallet = spec(rn, journeys=[("Bulk", "pallet", "A", "B")], max_turn_deg={"pallet": 70, "carton": 180, "trolley": 180})
    assert "turns" in codes(rn.validate(network, pallet))
    assert "turns" not in codes(rn.validate(network, spec(rn, max_turn_deg={"carton": 180})))


def test_crossing_lanes_must_meet_at_a_junction(rn):
    _, data = build(rn)
    data["nodes"] += [{"id": "X1", "kind": "via", "x": 5, "y": -4, "port": None}, {"id": "X2", "kind": "via", "x": 5, "y": 4, "port": None}]
    data["edges"].append({"id": "X1-X2", "a": "X1", "b": "X2", "points": [[5, -4], [5, 4]]})  # crosses PA-HA at (5, 0)
    assert "resources" in codes(rn.validate(rn.Network.from_dict(data), spec(rn)))


def test_dead_ends_are_found(rn):
    _, data = build(rn)
    data["nodes"].append({"id": "Z", "kind": "via", "x": 30, "y": 0, "port": None})
    data["edges"].append({"id": "PB-Z", "a": "PB", "b": "Z", "points": [[20, 0], [30, 0]], "one_way": True})
    issues = rn.validate(rn.Network.from_dict(data), spec(rn))
    assert any(i.code == "direction" and i.subject == "Z" for i in issues)


def test_zones_expose_junctions_and_one_way_or_narrow_lanes_to_the_fleet_traffic(rn):
    _, data = build(rn)
    data["resources"].append({"name": "N1", "kind": "lane", "bounds": [0, -1, 6, 1]})
    data["edges"][1]["one_way"] = True
    data["edges"][1]["resource"] = "N1"
    zones = {z["name"]: z for z in rn.Network.from_dict(data).zones()}
    assert zones["J1"] == {"name": "J1", "bounds": (7, -3, 13, 3), "direction": None}
    assert zones["N1"]["direction"] == (1.0, 0.0)  # HA -> J runs east
    network, _ = build(rn)
    assert [z["name"] for z in network.zones()] == ["J1"]


def test_a_job_is_planned_as_two_legs_from_where_the_vehicle_is(rn):
    network, _ = build(rn)
    legs = rn.plan_legs(network, "carton", (0.3, -0.2), "PA", "PB")
    assert legs[0][0] == (0.3, -0.2) and legs[0][1] == (0.0, 0.0)  # the vehicle's own position first, then onto the lane
    assert legs[1][0] == (0.0, 0.0) and legs[1][-1] == (20.0, 0.0)
    docked = rn.plan_legs(network, "carton", (0.0, 0.0), "PA", "PB")
    assert docked[0] == [(0.0, 0.0)] * 2 or docked[0][0] == (0.0, 0.0)
    assert [p for p in docked[1]] == legs[1]


def test_a_vehicle_off_the_network_or_a_missing_route_is_refused_with_a_reason(rn):
    network, data = build(rn)
    with pytest.raises(ValueError, match="not on the route network"):
        rn.plan_legs(network, "carton", (50.0, 50.0), "PA", "PB")
    data["edges"][1]["one_way"] = True
    with pytest.raises(ValueError, match="No carton route from PB to PA"):
        rn.plan_legs(rn.Network.from_dict(data), "carton", (20.0, 0.0), "PB", "PA")
    with pytest.raises(ValueError, match="Unknown"):
        rn.plan_legs(network, "carton", (0.0, 0.0), "PA", "NOWHERE")
