import importlib.util
from pathlib import Path

import pytest
from pxr import Usd


path = Path(__file__).parents[1] / "config" / "fleet_nav2.py"
spec = importlib.util.spec_from_file_location("fleet_nav2", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.mark.parametrize("vehicle,planner", [("AGV_02", "SmacPlannerHybrid"), ("AMR_03", "SmacPlanner2D")])
def test_fleet_profile_isolates_servers_and_uses_loaded_envelope(vehicle, planner):
    ns = vehicle.lower()
    profile = module.parameters(vehicle, 2.4)[ns]
    assert profile["planner_server"]["ros__parameters"]["GridBased"]["plugin"].endswith(planner)
    for kind in ("local_costmap", "global_costmap"):
        costmap = profile[kind][kind]["ros__parameters"]
        assert costmap["robot_radius"] == 2.4
        assert costmap["robot_base_frame"] == f"{ns}/base_link"
        assert costmap["global_frame"] == (f"{ns}/odom" if kind == "local_costmap" else "map")
        assert costmap["static_layer"]["map_topic"] == f"/{ns}/map"
    assert profile["map_server"]["ros__parameters"]["frame_id"] == "map"
    assert "/forklift_agv" not in repr(profile)


@pytest.mark.parametrize("radius", [float("nan"), 8.0])
def test_refuse_unusable_loaded_envelope(radius):
    with pytest.raises(ValueError, match="radius"):
        module.parameters("AMR_03", radius)


def test_ros_launcher_profiles_match_offline_usd_roster_and_map():
    stage = Usd.Stage.OpenMasked(str(path.parents[1] / "Final_Assembly.usd"),
                                 Usd.StagePopulationMask(["/World/Fleet/Vehicles"]), Usd.Stage.LoadNone)
    fleet = stage.GetPrimAtPath("/World/Fleet")
    vehicles = fleet.GetChild("Vehicles").GetChildren()
    assert {vehicle.GetName() for vehicle in vehicles} == set(module.ROSTER)
    for vehicle in vehicles:
        ns = vehicle.GetAttribute("warehouse:rosNamespace").Get().lstrip("/")
        profile = module.parameters(vehicle.GetName(), 2.4)[ns]
        map_server = profile["map_server"]["ros__parameters"]
        assert Path(map_server["yaml_filename"]) == Path(fleet.GetAttribute("warehouse:map").Get().resolvedPath)
