import importlib.util
import sys
from pathlib import Path

import pytest
from pxr import Usd

ROOT = Path(__file__).parents[2]
FMS = ROOT / "warehouse.fms" / "warehouse_fms"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, FMS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def world():
    rn = load("route_network", "route_network.py")
    gen = load("route_generator", "route_generator.py")
    scene = load("route_scene", "route_scene.py")
    usd = load("route_network_usd", "route_network_usd.py")
    stage = Usd.Stage.OpenMasked(str(ROOT / "warehouse.simulator" / "Final_Assembly.usd"),
                                 Usd.StagePopulationMask(["/World/Fleet"]), Usd.Stage.LoadNone)
    stage.ExpandPopulationMask()
    asset = stage.GetPrimAtPath("/World/Fleet").GetAttribute("warehouse:map").Get()
    grid = gen.Grid.from_map(asset.resolvedPath, 5)
    spec = scene.scene_spec(stage, clearance=gen.Clearance(grid))
    network = rn.Network.from_dict(usd.read_usda(ROOT / "warehouse.simulator" / "config" / "fleet_routes.usda"))
    return rn, spec, network


def test_the_authored_draft_still_satisfies_the_real_scene_and_map(world):
    rn, spec, network = world
    assert [f"[{i.code}] {i.subject}: {i.message}" for i in rn.validate(network, spec)] == []


def test_the_draft_has_a_node_for_every_port_and_vehicle_dock_and_a_junction_resource_for_every_junction(world):
    rn, spec, network = world
    kinds = [n.kind for n in network.nodes.values()]
    assert kinds.count("port") == len(spec.ports) == 10 and kinds.count("dock") == len(spec.docks) == 5
    junctions = [n for n in network.nodes.values() if n.kind == "junction"]
    assert junctions and all(network.junction_resource(n) for n in junctions)
    assert all(r.kind == "junction" for r in network.resources.values())


def test_every_real_journey_has_a_route_that_respects_the_vehicle_roles(world):
    rn, spec, network = world
    for name, role, source, destination in spec.journeys:
        found = rn.route(network, source, destination, role, max_turn=spec.max_turn_deg[role])
        assert found is not None and found.points[0] == (network.nodes[source].x, network.nodes[source].y), name
        assert found.length > 0
