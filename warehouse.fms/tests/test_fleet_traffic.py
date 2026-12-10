import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "warehouse_fms"))
from fleet_traffic import corridor, FleetTraffic, Zone


def test_crossing_paths_and_parked_vehicles_block_but_disjoint_routes_run_together():
    traffic = FleetTraffic()
    field = {"A": ((0, 0), .5), "B": ((5, -8), .5), "C": ((0, 12), .5)}
    assert not traffic.reserve("A", [(0, 0), (10, 0)], field, ())
    assert "A" in traffic.reserve("B", [(5, -8), (5, 6)], field, ())
    assert not traffic.reserve("C", [(0, 12), (12, 12)], field, ())
    traffic.release("A")
    field["A"] = ((5, 0), .5)
    assert "A" in traffic.reserve("B", [(5, -8), (5, 6)], field, ())
    field["A"] = ((15, 0), .5)
    assert not traffic.reserve("B", [(5, -8), (5, 6)], field, ())


def test_directed_lane_and_single_grant_junction_apply_between_sparse_samples():
    traffic = FleetTraffic()
    field = {"A": ((0, 0), .3), "B": ((10, 4), .3)}
    lane = Zone("eastbound", (4, -2, 6, 6), (1, 0))
    with pytest.raises(ValueError, match="eastbound"):
        traffic.reserve("B", [(10, 4), (0, 4)], field, [lane])
    assert not traffic.reserve("A", [(0, 0), (10, 0)], field, [lane])
    field["B"] = ((0, 4), .3)
    assert "eastbound" in traffic.reserve("B", [(0, 4), (10, 4)], field, [lane])


@pytest.mark.parametrize("points", [[], [(float("nan"), 0)], [(0, 0), (1e20, 0)]])
def test_invalid_or_unbounded_planner_message_cannot_acquire_a_grant(points):
    with pytest.raises(ValueError):
        corridor(points, 1)
