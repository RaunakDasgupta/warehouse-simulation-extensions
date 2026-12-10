import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree
import yaml

path = Path(__file__).parents[1] / "config" / "nav2_launch.py"
spec = importlib.util.spec_from_file_location("nav2_launch_test", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ReverseConfigurationTests(unittest.TestCase):
    def test_charger_checker_accepts_the_measured_nonholonomic_tracking_floor(self):
        config = yaml.safe_load((path.parent / "nav2_docking.yaml").read_text())
        checker = config["controller_server"]["ros__parameters"]["rear_goal_checker"]
        measured = (-11.618522644042969, -69.19902038574219)
        goal = (-11.615446174809394, -69.20528680387156)
        import math
        self.assertLess(math.dist(measured, goal), checker["xy_goal_tolerance"])
        self.assertLess(0.008024648238355248, checker["yaw_goal_tolerance"])

    def test_only_charger_precision_controller_allows_reverse_tracking(self):
        from test_docking import module as docking
        config = yaml.safe_load((path.parent / "nav2_docking.yaml").read_text())
        controller = config["controller_server"]["ros__parameters"]
        self.assertIn("ReverseDock", controller["controller_plugins"])
        self.assertTrue(controller["ReverseDock"]["allow_reversing"])
        self.assertFalse(controller["FollowPath"]["allow_reversing"])
        self.assertTrue(controller["ReverseDock"]["use_collision_detection"])
        checker = controller["rear_goal_checker"]
        error = checker["xy_goal_tolerance"] + 0.005
        for longitudinal in (-error, error):
            for heading in (-checker["yaw_goal_tolerance"], checker["yaw_goal_tolerance"]):
                self.assertTrue(docking.rear_dock_reached((longitudinal, 0, heading), (0, 0, 0)))

    def test_precision_goal_tolerances_preserve_both_fork_gaps_after_settling(self):
        from test_docking import module as docking
        config = yaml.safe_load((path.parent / "nav2_docking.yaml").read_text())
        checker = config["controller_server"]["ros__parameters"]["goal_checker"]
        error = checker["xy_goal_tolerance"] + 0.005
        for longitudinal in (-error, error):
            for heading in (-checker["yaw_goal_tolerance"], checker["yaw_goal_tolerance"]):
                with self.subTest(longitudinal=longitudinal, heading=heading):
                    self.assertTrue(docking.dock_reached((longitudinal, 0, heading), (0, 0, 0)))

    def test_precision_controller_keeps_collision_detection_and_tight_alignment(self):
        config = yaml.safe_load((path.parent / "nav2_docking.yaml").read_text())
        controller = config["controller_server"]["ros__parameters"]
        self.assertTrue(controller["FollowPath"]["use_collision_detection"])
        self.assertFalse(controller["FollowPath"]["use_rotate_to_heading"])
        from test_docking import module as docking
        self.assertLessEqual(controller["FollowPath"]["desired_linear_vel"], docking.MAX_PRECISION_SPEED)
        self.assertLessEqual(controller["goal_checker"]["xy_goal_tolerance"], 0.02)
        self.assertLessEqual(controller["goal_checker"]["yaw_goal_tolerance"], 0.04)
        costmap = config["local_costmap"]["local_costmap"]["ros__parameters"]
        self.assertIn("footprint", costmap)
        self.assertEqual(costmap["static_layer"]["map_topic"], "/forklift_agv/map")
        transit = yaml.safe_load((path.parent / "nav2.yaml").read_text())
        self.assertEqual(transit["local_costmap"]["local_costmap"]["ros__parameters"]["footprint_padding"], 0.15)

    def test_navigation_tree_propagates_planner_and_controller_error_codes(self):
        tree = ElementTree.parse(Path(__file__).parents[1] / "config" / "nav2_no_spin.xml")
        for action, error_key in (
                ("ComputePathToPose", "compute_path_error_code"),
                ("FollowPath", "follow_path_error_code")):
            with self.subTest(action=action):
                node = tree.find(f".//{action}")
                self.assertIsNotNone(node)
                self.assertEqual(node.get("error_code_id"), "{" + error_key + "}")

    def test_existing_robot_servers_prevent_an_owned_stack_from_launching(self):
        node = Mock()
        node.get_node_names_and_namespaces.side_effect = [
            [], [("planner_server", "/forklift_agv"), ("planner_server", "/other")]]
        rclpy = Mock()
        rclpy.create_node.return_value = node
        with patch.dict(sys.modules, {"rclpy": rclpy}), \
                patch.object(module.time, "monotonic", side_effect=[0, 0, 0.1]):
            with self.assertRaisesRegex(RuntimeError, "/forklift_agv/planner_server"):
                module.check_existing_nav2()
        node.destroy_node.assert_called_once()
        rclpy.shutdown.assert_called_once()

    def test_unrelated_robot_nodes_do_not_block_startup(self):
        node = Mock()
        node.get_node_names_and_namespaces.return_value = [
            ("planner_server", "/other_robot"), ("forklift_agv_mission_client", "/")]
        rclpy = Mock()
        rclpy.create_node.return_value = node
        with patch.dict(sys.modules, {"rclpy": rclpy}), \
                patch.object(module.time, "monotonic", side_effect=[0, 0, 4]):
            module.check_existing_nav2()
        node.destroy_node.assert_called_once()
        rclpy.shutdown.assert_called_once()

    def test_fleet_launch_detects_duplicate_servers_only_in_requested_namespace(self):
        rclpy = Mock()
        rclpy.create_node.return_value.get_node_names_and_namespaces.return_value = [
            ("bt_navigator", "/agv_02"), ("bt_navigator", "/amr_03")]
        with patch.dict(sys.modules, {"rclpy": rclpy}), \
                patch.object(module.time, "monotonic", side_effect=[0, 0]), \
                self.assertRaisesRegex(RuntimeError, "/amr_03/bt_navigator") as raised:
            module.check_existing_nav2("/amr_03")
        self.assertNotIn("/agv_02", str(raised.exception))

    def test_backup_behavior_uses_local_costmap_and_unstamped_commands(self):
        path = Path(__file__).parents[1] / "config" / "nav2.yaml"
        with path.open(encoding="utf-8") as file:
            config = yaml.safe_load(file)
        behavior = config["behavior_server"]["ros__parameters"]
        self.assertIn("backup", behavior["behavior_plugins"])
        self.assertEqual(behavior["backup"]["plugin"], "nav2_behaviors::BackUp")
        self.assertEqual(behavior["local_costmap_topic"], "local_costmap/costmap_raw")
        self.assertEqual(behavior["robot_base_frame"], "forklift_agv/base_link")
        self.assertFalse(behavior["enable_stamped_cmd_vel"])

    def test_nav2_cruise_target_is_within_graph_speed_limit(self):
        from test_control import module as control
        path = Path(__file__).parents[1] / "config" / "nav2.yaml"
        with path.open(encoding="utf-8") as file:
            config = yaml.safe_load(file)
        controller = config["controller_server"]["ros__parameters"]["FollowPath"]
        self.assertTrue(controller["allow_reversing"])
        self.assertEqual(config["planner_server"]["ros__parameters"]["GridBased"]["motion_model_for_search"],
                         "REEDS_SHEPP")
        speed = controller["desired_linear_vel"]
        self.assertGreater(speed, 0)
        gate = control.CommandGate()
        gate.arm(True)
        gate.receive((speed, 0, 0), (0, 0, 0), 0)
        self.assertEqual(gate.twist(0)[0], speed)
        costmap = config["local_costmap"]["local_costmap"]["ros__parameters"]
        horizon = min(controller["max_lookahead_dist"],
                      controller["desired_linear_vel"] *
                      controller["max_allowed_time_to_collision_up_to_carrot"])
        required_width = 2 * (horizon + costmap["robot_radius"] + costmap["footprint_padding"])
        self.assertGreaterEqual(min(costmap["width"], costmap["height"]), required_width)

    def test_reverse_navigation_can_be_explicitly_disabled(self):
        self.assertEqual(module.reverse_parameters("0"), {
            "motion_model_for_search": "DUBIN", "allow_reversing": "false",
        })
        self.assertEqual(module.reverse_parameters("1"), {
            "motion_model_for_search": "REEDS_SHEPP", "allow_reversing": "true",
        })

    def test_invalid_reverse_setting_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "FORKLIFT_NAV2_ALLOW_REVERSE"):
            module.reverse_parameters("yes")
