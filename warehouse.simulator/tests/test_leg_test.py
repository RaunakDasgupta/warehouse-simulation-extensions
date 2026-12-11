import importlib.util
import math
from pathlib import Path

path = Path(__file__).parents[1] / "tools" / "dryrun" / "leg_test.py"
spec = importlib.util.spec_from_file_location("leg_test", path)
leg_test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(leg_test)


def test_reads_every_port_approach_pose_and_mission_from_the_missions_layer():
    ports, missions = leg_test.read_missions()
    assert len(ports) == 10 and len(missions) == 6
    assert ports["AUTOSTORE_OUT"] == (13.33, -167.3, math.radians(-90))  # the approach pose, not the Placements copy
    assert missions["RetailToPacking"] == ("carton", "AUTOSTORE_OUT", "PACKING_IN")
    assert {role for role, *_ in missions.values()} == set(leg_test.VEHICLE_FOR_ROLE)


def test_goal_matches_the_fms_port_goal_format():
    goal = leg_test.goal((1.0, 2.0, math.pi / 2))
    assert goal["frame_id"] == "map" and goal["position"] == [1.0, 2.0, 0.0]
    assert math.isclose(goal["orientation"][2], math.sin(math.pi / 4)) and goal["orientation"][:2] == [0.0, 0.0]
