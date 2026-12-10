import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[2]
PKG = ROOT / "warehouse.fms" / "warehouse_fms"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, PKG / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mods():
    network = load("route_network", "route_network.py")  # the generator imports it by this name
    generator = load("route_generator_module", "route_generator.py")
    return network, generator


@pytest.fixture
def field(mods):
    """A 60 m x 40 m hall with walls all round and a 6 m pillar in the middle, at 0.5 m per cell."""
    _, gen = mods
    free = np.ones((80, 120), dtype=bool)
    free[0, :] = free[-1, :] = False
    free[:, 0] = free[:, -1] = False
    free[34:46, 54:66] = False
    return gen.Grid(free, 0.5, 0.0, 0.0)


def test_distance_to_the_nearest_obstacle_is_conservative(mods, field):
    near_wall = field.clearance_at(30.0, 1.0)
    assert 0.2 < near_wall < 1.2  # a wall cell and half a cell of margin
    assert field.clearance_at(30.0, 30.0) > 5.0  # open floor, 7 m from the pillar
    assert field.clearance_at(30.0, 20.0) == 0.0  # inside the pillar
    assert field.clearance_at(-5.0, -5.0) == 0.0  # off the map is not free


def test_clearance_of_a_path_is_its_tightest_point(mods, field):
    _, gen = mods
    clearance = gen.Clearance(field)
    assert clearance([(10.0, 30.0), (45.0, 30.0)]) > 5.0
    assert clearance([(10.0, 1.0), (45.0, 1.0)]) < 1.2
    assert clearance([(10.0, 20.0), (50.0, 20.0)]) == 0.0  # runs through the pillar


def test_a_generated_draft_passes_the_validator_on_the_same_map(mods, field):
    network_mod, gen = mods
    ports = {"A": (6.0, 6.0), "B": (54.0, 6.0), "C": (30.0, 33.0)}
    docks = {"D1": (6.0, 34.0, "carton")}
    journeys = [("AtoB", "carton", "A", "B"), ("AtoC", "carton", "A", "C")]
    radii = {"carton": 0.8, "pallet": 1.8, "trolley": 1.4}
    result = gen.generate(field, ports, docks, journeys, radii, gen.Params())
    assert result.issues == [] and result.unrouted == []
    network = network_mod.Network.from_dict(result.network)
    kinds = [n.kind for n in network.nodes.values()]
    assert kinds.count("port") == 3 and kinds.count("dock") == 1
    assert network_mod.route(network, "A", "B", "carton") is not None and network_mod.route(network, "D1", "C", "carton") is not None
    assert all(r.kind == "junction" for r in network.resources.values())
    again = gen.generate(field, ports, docks, journeys, radii, gen.Params())
    assert network_mod.Network.from_dict(again.network).hash() == network.hash()  # deterministic


def test_lanes_are_limited_to_the_roles_that_fit(mods, field):
    network_mod, gen = mods
    ports = {"A": (6.0, 3.0), "B": (54.0, 3.0)}
    result = gen.generate(field, ports, {}, [("AtoB", "carton", "A", "B")], {"carton": 0.8, "pallet": 6.0, "trolley": 1.4}, gen.Params())
    network = network_mod.Network.from_dict(result.network)
    roles = {r for e in network.edges.values() for r in e.roles}
    assert "carton" in roles and "pallet" not in roles  # a 6 m envelope never fits near the wall


def test_an_unreachable_port_is_reported_not_hidden(mods, field):
    network_mod, gen = mods
    free = field.free.copy()
    free[:, 80:84] = False  # a full-height wall splits the hall
    split = gen.Grid(free, 0.5, 0.0, 0.0)
    result = gen.generate(split, {"A": (6.0, 6.0), "B": (54.0, 6.0)}, {}, [("AtoB", "carton", "A", "B")],
                          {"carton": 0.8}, gen.Params())
    assert result.unrouted == ["AtoB"]


def test_the_network_round_trips_through_a_usd_layer(mods, field, tmp_path):
    network_mod, gen = mods
    usd = load("route_network_usd_module", "route_network_usd.py")
    result = gen.generate(field, {"A": (6.0, 6.0), "B": (54.0, 6.0), "C": (30.0, 33.0)}, {"D1": (6.0, 34.0, "carton")},
                          [("AtoB", "carton", "A", "B"), ("AtoC", "carton", "A", "C")], {"carton": 0.8}, gen.Params())
    path = tmp_path / "routes.usda"
    usd.write_usda(result.network, path, doc="test")
    again = usd.read_usda(path)
    assert network_mod.Network.from_dict(again).hash() == network_mod.Network.from_dict(result.network).hash()
