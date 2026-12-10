import importlib.util
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def ar():
    name = "authored_route_module"
    spec = importlib.util.spec_from_file_location(name, ROOT / "warehouse.fms" / "warehouse_fms" / "authored_route.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_no_routes_means_free_nav2_planning(ar):
    assert ar.validate_routes({}) is None
    assert ar.validate_routes({"routes": None}) is None


def test_two_finite_polylines_are_accepted(ar):
    routes = ar.validate_routes({"routes": [[[0, 0], [5, 0]], [[5, 0], [5, 5], [0, 5]]]})
    assert routes == [[(0.0, 0.0), (5.0, 0.0)], [(5.0, 0.0), (5.0, 5.0), (0.0, 5.0)]]


@pytest.mark.parametrize("bad", [
    [[[0, 0], [1, 1]]],  # one leg
    [[[0, 0]], [[0, 0], [1, 1]]],  # a leg with a single point
    [[[0, 0], [float("nan"), 1]], [[0, 0], [1, 1]]],
    [[[0, 0], ["a", 1]], [[0, 0], [1, 1]]],
    [[[0, 0], [1, 1]], "route"],
    [[[0, 0], [20_000, 1]], [[0, 0], [1, 1]]],  # leaves the warehouse envelope
])
def test_malformed_routes_are_refused(ar, bad):
    with pytest.raises(ValueError):
        ar.validate_routes({"routes": bad})


def test_densify_keeps_the_corners_and_spaces_the_points(ar):
    dense = ar.densify([(0, 0), (1, 0), (1, 1)], step=0.25)
    assert dense[0] == (0, 0) and dense[-1] == (1, 1) and (1.0, 0.0) in dense
    gaps = [math.dist(a, b) for a, b in zip(dense, dense[1:])]
    assert max(gaps) <= 0.25 + 1e-9 and len(dense) == 9


def test_poses_face_along_the_route_and_end_on_the_goal_heading(ar):
    poses = ar.poses([(0, 0), (1, 0), (1, 1)], goal_yaw=math.pi)
    assert poses[0] == (0, 0, 0.0) and poses[1][2] == pytest.approx(math.pi / 2)  # the corner at (1, 0) turns north
    assert poses[-1] == (1, 1, math.pi)
