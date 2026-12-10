import importlib.util
import math
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from pxr import Usd


class GraphTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parents[1] / "forklift_nav2"
        package = types.ModuleType("graph_test")
        package.__path__ = [str(root)]
        og = types.ModuleType("omni.graph.core")
        og.ExecutionAttributeState = types.SimpleNamespace(ENABLED=1, DISABLED=0)
        omni = types.ModuleType("omni")
        omni.graph = types.ModuleType("omni.graph")
        omni.graph.core = og
        modules = patch.dict(sys.modules, {"graph_test": package, "omni": omni,
                            "omni.graph": omni.graph, "omni.graph.core": og})
        modules.start()
        self.addCleanup(modules.stop)
        spec = importlib.util.spec_from_file_location("graph_test.graph", root / "graph.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.gate = self.module.CommandGate()
        self.motion = Mock()
        self.motion.pose.return_value = (4, 5, 0)
        self.owner = types.SimpleNamespace(_motion=self.motion,
                    _timeline=Mock(), graph_error=Mock())
        self.owner._timeline.get_current_time.return_value = 1
        self.graph = types.SimpleNamespace(owner=self.owner, gate=self.gate, previous=None)
        self.module._owner = self.graph
        self.db = types.SimpleNamespace(inputs=types.SimpleNamespace(linear=[0.5, 0, 0],
                        angular=[0, 0, 0.1]), outputs=types.SimpleNamespace())

    def arm_and_receive(self):
        self.gate.arm(True)
        self.module.receive(self.db)

    def test_graph_outputs_real_kinematics_and_measured_odometry(self):
        self.arm_and_receive()
        self.module.drive(self.db)
        self.assertAlmostEqual(self.db.outputs.steering[0], math.atan(-1.3937475 * 0.1 / 0.5))
        self.assertGreater(self.db.outputs.wheel[0], 0)
        self.assertEqual(self.db.outputs.position, [4, 5, 0])
        self.owner._timeline.get_current_time.return_value = 2
        self.motion.pose.return_value = (4.5, 5, 0.2)
        self.module.receive(self.db)
        self.module.drive(self.db)
        self.assertAlmostEqual(self.db.outputs.linear[0], 0.5 * math.cos(0.2))
        self.assertAlmostEqual(self.db.outputs.linear[1], -0.5 * math.sin(0.2))
        self.assertAlmostEqual(self.db.outputs.angular[2], 0.2)

    def test_southbound_world_motion_is_positive_body_forward_odometry(self):
        self.motion.pose.return_value = (4, 5, -math.pi / 2)
        self.module.drive(self.db)
        self.owner._timeline.get_current_time.return_value = 2
        self.motion.pose.return_value = (4, 4, -math.pi / 2)
        self.module.drive(self.db)
        self.assertAlmostEqual(self.db.outputs.linear[0], 1)
        self.assertAlmostEqual(self.db.outputs.linear[1], 0)

    def test_disarmed_graph_still_publishes_pose_but_commands_zero(self):
        self.module.drive(self.db)
        self.assertEqual(self.db.outputs.wheel, [0])
        self.assertEqual(self.db.outputs.execOut, 1)

    def test_faster_nav2_command_reaches_the_wheel_drive(self):
        self.db.inputs.linear = [2.25, 0, 0]
        self.db.inputs.angular = [0, 0, 0]
        self.arm_and_receive()
        self.module.drive(self.db)
        self.assertAlmostEqual(self.db.outputs.wheel[0] * 0.1578989, 2.25)
        self.owner.graph_error.assert_not_called()

    def test_invalid_stale_pose_and_timeout_fail_closed_and_surface_error(self):
        for failure in ("invalid", "pose", "timeout"):
            with self.subTest(failure=failure):
                self.arm_and_receive()
                self.motion.pose.side_effect = RuntimeError("stale handle") if failure == "pose" else None
                self.motion.pose.return_value = (float("nan"), 0, 0) if failure == "invalid" else (4, 5, 0)
                if failure == "timeout":
                    self.gate.latest = (0.5, 0.1, 0)
                self.module.drive(self.db)
                self.assertEqual(self.db.outputs.wheel, [0])
                self.assertFalse(self.gate.armed)
                self.assertEqual(self.db.outputs.execOut, 1)
                self.owner.graph_error.assert_called()

    def test_invalid_ros_twist_is_reported_and_disarms(self):
        self.db.inputs.angular = [0, 0, 5]
        self.gate.arm(True)
        self.module.receive(self.db)
        self.assertFalse(self.gate.armed)
        self.owner.graph_error.assert_called_once()

    def test_watchdog_uses_advancing_physics_not_a_host_scheduling_stall(self):
        with patch("time.monotonic", return_value=10) as clock:
            self.arm_and_receive()
            clock.return_value = 99
            self.module.drive(self.db)
        self.assertGreater(self.db.outputs.wheel[0], 0)
        self.owner.graph_error.assert_not_called()
        self.owner._timeline.get_current_time.return_value = 1.6
        self.module.drive(self.db)
        self.assertEqual(self.db.outputs.wheel, [0])
        self.assertFalse(self.gate.armed)
        self.owner.graph_error.assert_called_once()

    def test_graph_build_declares_output_ports_and_cleans_session_layer(self):
        og = self.module.og
        og.Controller = Mock()
        og.Controller.Keys = types.SimpleNamespace(CREATE_NODES="create", CONNECT="connect", SET_VALUES="values")
        og.AttributePortType = types.SimpleNamespace(INPUT=0, OUTPUT=1)
        og.Type, og.BaseDataType, og.AttributeRole = Mock(), Mock(), Mock()
        names = ("Tick", "Context", "Twist", "Receive", "PrecisionTwist", "PrecisionReceive", "Drive", "Steering",
                 "RearWheel", "Odom", "BaseTF", "MapTF", "Clock", "Joints")
        nodes = [Mock(**{"get_prim_path.return_value": "/ForkliftAGVNav2Graph/" + name}) for name in names]
        og.Controller.edit.return_value = (Mock(), nodes, [], [])
        og.Controller.create_attribute.return_value.is_valid.return_value = True
        og.Controller.attribute.return_value.is_valid.return_value = True
        self.module._owner = None
        self.owner._map_stage = Usd.Stage.CreateInMemory()
        self.owner._forklift = "/Forklift"
        graph = self.module.ActionGraph(self.owner)
        self.assertIn(graph.layer.identifier, self.owner._map_stage.GetSessionLayer().subLayerPaths)
        for call in og.Controller.create_attribute.call_args_list:
            self.assertEqual(call.args[3], 1 if call.args[1].startswith("outputs:") else 0)
        values = og.Controller.edit.call_args.args[1]
        self.assertTrue(values["connect"])
        graph.close()
        self.assertIsNone(self.module._owner)
        self.assertNotIn(graph.layer.identifier, self.owner._map_stage.GetSessionLayer().subLayerPaths)

    def test_precision_commands_require_guard_and_own_separate_velocity_input(self):
        self.gate.arm(True)
        self.module.receive_precision(self.db)
        self.assertFalse(self.gate.armed)
        self.graph.dock_guard = Mock()
        self.gate.arm(True)
        self.module.receive_precision(self.db)
        self.module.drive(self.db)
        self.graph.dock_guard.sweep.assert_called_once_with((4, 5, 0), 0.5, 0.1)
        self.module.receive(self.db)
        self.assertFalse(self.gate.armed)

    def test_precision_obstacle_in_swept_envelope_stops_joint_outputs(self):
        self.graph.dock_guard = Mock()
        self.graph.dock_guard.sweep.side_effect = ValueError("other obstacle")
        self.gate.arm(True)
        self.module.receive_precision(self.db)
        self.module.drive(self.db)
        self.assertEqual(self.db.outputs.wheel, [0])
        self.assertFalse(self.gate.armed)
