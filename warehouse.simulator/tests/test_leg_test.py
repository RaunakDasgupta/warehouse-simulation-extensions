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


def _gazebo_world():
    path = Path(__file__).parents[1] / "tools" / "dryrun" / "gazebo_world.py"
    spec = importlib.util.spec_from_file_location("gazebo_world", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_occupied_cells_merge_into_wall_boxes_in_map_coordinates(tmp_path):
    from PIL import Image

    image = Image.new("L", (10, 10), 254)
    for x in range(2, 5):
        for y in range(0, 3):  # a 3 x 3 block in the top rows, which are the largest y
            image.putpixel((x, y), 0)
    image.putpixel((8, 9), 0)  # one cell, bottom row
    image.save(tmp_path / "map.pgm")
    (tmp_path / "map.yaml").write_text("image: map.pgm\nresolution: 0.5\norigin: [-1.0, 2.0, 0]\noccupied_thresh: 0.65\nnegate: 0\n")
    boxes = sorted(_gazebo_world().wall_boxes(tmp_path / "map.yaml"))
    assert boxes == [(0.75, 6.25, 1.5, 1.5), (3.25, 2.25, 0.5, 0.5)]


def test_world_bridges_the_same_topics_isaac_publishes(tmp_path):
    from PIL import Image

    Image.new("L", (4, 4), 254).save(tmp_path / "map.pgm")
    (tmp_path / "map.yaml").write_text("image: map.pgm\nresolution: 1\norigin: [0, 0, 0]\noccupied_thresh: 0.65\n")
    world, bridge = _gazebo_world().write_world(tmp_path / "map.yaml", {"amr_01": ((1, 1, 0), "diff", 0.5),
                                                                         "agv_01": ((2, 2, 0), "ackermann", 2.0)}, tmp_path)
    text = bridge.read_text()
    for topic in ("/clock", "/amr_01/cmd_vel", "/amr_01/odom", "/amr_01/tf", "/agv_01/cmd_vel", "/agv_01/odom", "/agv_01/tf"):
        assert f"ros_topic_name: {topic}," in text
    sdf = world.read_text()
    assert "DiffDrive" in sdf and "AckermannSteering" in sdf and "<odom_frame>agv_01/odom</odom_frame>" in sdf
