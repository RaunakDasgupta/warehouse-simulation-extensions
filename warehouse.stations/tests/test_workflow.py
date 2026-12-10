import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace


sys.modules.setdefault("carb", SimpleNamespace(log_info=lambda *_: None, log_warn=lambda *_: None))
omni = ModuleType("omni")
omni.ext = SimpleNamespace(IExt=object)
sys.modules.setdefault("omni", omni)
sys.modules.setdefault("omni.ext", omni.ext)
sys.path.insert(0, str(Path(__file__).parents[1]))

from warehouse_stations.workflow import StationWorkflow


def test_slow_ros_tick_stops_at_carton_handoff_in_packaged_mission():
    profile = Path(__file__).parents[2] / "warehouse.simulator" / "config" / "fulfillment_mission.json"
    config = json.loads(profile.read_text())
    frame = StationWorkflow.retrieval_frame(config, 35)
    assert frame.status == "carton_ready"
    assert frame.carton_pose == config["box_drop_pose"]
    assert frame.vehicle_pose == config["ros_robot_start_pose"]


def mission_config():
    return {
        "bin_pickup_pose": [0.0, 0.0, 1.0],
        "grid_top_pose": [2.0, 0.0, 3.0],
        "port_top_pose": [4.0, 0.0, 2.0],
        "autostore_bot_home_pose": [1.0, 0.0, 3.0],
        "box_drop_pose": [5.0, 1.0, 0.5],
        "robot_start_pose": [8.0, 1.0, 0.0],
        "robot_waypoints": [[8.0, 1.0, 0.0], [10.0, 1.0, 0.0]],
    }


def test_station_workflow_retrieves_carton_then_hands_off_vehicle():
    config = mission_config()
    before_handoff = StationWorkflow.frame(config, 11.9)
    at_handoff = StationWorkflow.frame(config, 12.0)
    completed = StationWorkflow.frame(config, 30.0)

    assert before_handoff.status == "carton_ready"
    assert at_handoff.status == "nova_carter_navigating"
    assert at_handoff.vehicle_pose == config["robot_start_pose"]
    assert completed.status == "pickup_complete"
    assert completed.progress == 1.0
    assert completed.carton_pose == [10.0, 1.0, 1.2]


def test_station_workflow_clamps_elapsed_time_to_mission_bounds():
    config = mission_config()

    before = StationWorkflow.frame(config, -1.0)
    after = StationWorkflow.frame(config, 100.0)

    assert before.status == "autostore_robot_to_bin"
    assert before.progress == 0.0
    assert after.status == "pickup_complete"
    assert after.progress == 1.0
