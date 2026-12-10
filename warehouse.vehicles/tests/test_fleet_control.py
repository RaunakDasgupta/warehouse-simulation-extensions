"""Verify commissioning transactions without starting a timeline or ROS."""

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from pxr import Sdf, Usd, UsdPhysics


ROOT = Path(__file__).resolve().parents[1]


class FleetControlTests(unittest.TestCase):
    def setUp(self):
        package = types.ModuleType("fleet_test")
        package.__path__ = [str(ROOT / "forklift_nav2")]
        omni = types.ModuleType("omni")
        omni.graph = types.ModuleType("omni.graph")
        omni.graph.core = self.og = types.ModuleType("omni.graph.core")
        omni.timeline, omni.usd = Mock(), Mock()
        self.og.ExecutionAttributeState = types.SimpleNamespace(ENABLED=1)
        mods = patch.dict(sys.modules, {"fleet_test": package, "omni": omni, "omni.graph": omni.graph,
                          "omni.graph.core": self.og, "carb": Mock(), "omni.timeline": omni.timeline,
                          "omni.usd": omni.usd})
        mods.start()
        self.addCleanup(mods.stop)
        spec = importlib.util.spec_from_file_location("fleet_test.fleet_control", ROOT / "forklift_nav2" / "fleet_control.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        root = Sdf.Layer.CreateAnonymous()
        root.subLayerPaths = [str(ROOT.parent / "warehouse.simulator" / "config" / "fleet_vehicles.usda"),
                              str(ROOT / "scenes" / "Final_Assembly.usd")]
        self.stage = Usd.Stage.Open(root, load=Usd.Stage.LoadNone)
        omni.usd.get_context.return_value.get_stage.return_value = self.stage
        self.timeline = omni.timeline.get_timeline_interface.return_value
        self.timeline.is_stopped.return_value = True
        controller = self.og.Controller = Mock()
        controller.Keys = types.SimpleNamespace(CREATE_NODES="create", SET_VALUES="values", CONNECT="connect")
        self.og.AttributePortType = types.SimpleNamespace(INPUT=0, OUTPUT=1)
        self.graphs = {}

        def edit(graph, args):
            if "create" in args:
                path = graph["graph_path"]
                self.stage.DefinePrim(path, "OmniGraph")
                nodes = [Mock(**{"get_prim_path.return_value": path + "/" + name}) for name, kind in args["create"]]
                return path, nodes, None, None
            self.graphs[graph] = args
        controller.edit.side_effect = edit

    def test_isolated_rear_steering_and_watchdogs(self):
        ext, stage = self.module, self.stage
        for name in ("AGV_01", "AGV_02"):
            stage.GetPrimAtPath(ext.ROOT + "/" + name).GetAttribute("warehouse:dispatchReady").Set(True)
        handle = ext.commission_fleet_controls(stage, ["AGV_01", "AGV_02"])
        self.addCleanup(handle.close)
        self.assertEqual(ext.commissioned_fleet_ids(stage), {"AGV_01", "AGV_02"})
        other = Usd.Stage.CreateInMemory()
        self.assertFalse(ext.commissioned_fleet_ids(other))
        ext.omni.usd.get_context.return_value.get_stage.return_value = other
        self.assertFalse(ext.commissioned_fleet_ids(stage))
        ext.omni.usd.get_context.return_value.get_stage.return_value = stage
        for name in ("AGV_01", "AGV_02"):
            expected_target = ext.ROOT + "/" + name
            path = ext.ROOT + "/" + name + "/Control"
            args = self.graphs[path]
            self.assertIn((path + "/Twist.inputs:topicName", "/" + name.lower() + "/cmd_vel"), args["values"])
            self.assertIn((path + "/RearDrive.inputs:robotPath", expected_target), args["values"])
            self.assertIn((path + "/Drive.outputs:wheel", path + "/RearDrive.inputs:velocityCommand"), args["connect"])
            self.assertIn((path + "/Tick.outputs:tick", path + "/Twist.inputs:execIn"), args["connect"])
        first, second = handle.gates
        with Usd.EditContext(stage, handle.layer):
            enabled = stage.GetPrimAtPath(first).CreateAttribute("graph:enabled", Sdf.ValueTypeNames.Bool)
            enabled.Set(False)
            self.assertEqual(ext.commissioned_fleet_ids(stage), {"AGV_02"})
            enabled.Set(True)
        db = Mock()
        db.inputs.stamp, db.inputs.linear, db.inputs.angular = 1.0, [0.5, 0, 0], [0, 0, 0.1]
        db.node.get_prim_path.return_value = first + "/Receive"
        ext.receive(db)
        db.node.get_prim_path.return_value = second + "/Drive"
        ext.drive(db)
        self.assertEqual(db.outputs.wheel, [0.0])
        db.node.get_prim_path.return_value = first + "/Drive"
        ext.drive(db)
        self.assertEqual((db.outputs.steering[0], db.outputs.wheel[0]), ext.wheel_command(0.5, 0.1))
        db.inputs.stamp = 1.0 + ext.COMMAND_TIMEOUT + 0.1
        ext.drive(db)
        self.assertFalse(handle.gates[first].armed)
        self.assertEqual(db.outputs.wheel, [0.0])
        self.assertTrue(handle.gates[second].armed)
        self.assertEqual(ext.commissioned_fleet_ids(stage), {"AGV_02"})
        handle.close()
        self.assertFalse(ext.commissioned_fleet_ids(stage))
        self.assertFalse(stage.GetPrimAtPath(first))
        self.timeline.play.assert_not_called()

    def test_failed_mixed_approval_rolls_back_first_graph_and_never_plays(self):
        with self.assertRaisesRegex(ValueError, "not dispatchReady"):
            self.module.commission_fleet_controls(self.stage, ["AGV_01"])
        for name in ("AGV_01", "AMR_03"):
            self.stage.GetPrimAtPath(self.module.ROOT + "/" + name).GetAttribute("warehouse:dispatchReady").Set(True)
        for ids, error in (([], "Explicit"), (["AMR_03", "AMR_03"], "Explicit"),
                           (["AGV_01", "AMR_03"], "physical chassis")):
            with self.assertRaisesRegex(ValueError, error):
                self.module.commission_fleet_controls(self.stage, ids)
            self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), [])
            self.assertFalse(self.stage.GetPrimAtPath(self.module.ROOT + "/AGV_01/Control"))
        self.timeline.is_stopped.return_value = False
        with self.assertRaisesRegex(ValueError, "stopped timeline"):
            self.module.commission_fleet_controls(self.stage, ["AGV_01"])
        self.timeline.play.assert_not_called()

    def test_carter_commissioning_enables_only_scoped_drive_and_existing_telemetry(self):
        stage = Usd.Stage.CreateInMemory()
        self.module.omni.usd.get_context.return_value.get_stage.return_value = stage
        record = stage.DefinePrim(self.module.ROOT + "/AMR_01", "Xform")
        record.CreateAttribute("warehouse:role", Sdf.ValueTypeNames.Token).Set("carton")
        record.CreateAttribute("warehouse:rosNamespace", Sdf.ValueTypeNames.String).Set("/amr_01")
        record.CreateAttribute("warehouse:dispatchReady", Sdf.ValueTypeNames.Bool).Set(True)
        robot = stage.DefinePrim(record.GetPath().AppendChild("Robot"), "Xform")
        record.CreateRelationship("warehouse:robot").SetTargets([robot.GetPath()])
        chassis = stage.DefinePrim(robot.GetPath().AppendChild("chassis_link"), "Xform")
        UsdPhysics.RigidBodyAPI.Apply(chassis)
        ros = robot.GetVariantSets().AddVariantSet("ROS")
        for name in ("Enabled", "Disabled"):
            ros.AddVariant(name)
        ros.SetVariantSelection("Enabled")
        with ros.GetVariantEditContext():
            path = robot.GetPath().AppendChild("differential_drive")
            stage.DefinePrim(path, "OmniGraph")
            stage.DefinePrim(robot.GetPath().AppendChild("ros_lidars"), "OmniGraph")
            stage.DefinePrim(robot.GetPath().AppendPath("ros_lidars/Publisher"), "OmniGraphNode")
            def node(name, kind):
                prim = stage.DefinePrim(path.AppendChild(name), "OmniGraphNode")
                prim.CreateAttribute("node:type", Sdf.ValueTypeNames.Token).Set(kind)
                return prim
            value = node("node_namespace", "omni.graph.nodes.ConstantString").CreateAttribute("inputs:value", Sdf.ValueTypeNames.String)
            twist = node("ros2_subscribe_twist", "isaacsim.ros2.bridge.ROS2SubscribeTwist")
            twist.CreateAttribute("inputs:nodeNamespace", Sdf.ValueTypeNames.String).SetConnections([value.GetPath()])
            twist.CreateAttribute("inputs:topicName", Sdf.ValueTypeNames.String)
            diff = node("differential_controller_01", "isaacsim.robot.wheeled_robots.DifferentialController")
            out = diff.CreateAttribute("outputs:velocityCommand", Sdf.ValueTypeNames.DoubleArray)
            actuator = node("articulation_controller_01", "isaacsim.core.nodes.IsaacArticulationController")
            actuator.CreateAttribute("inputs:velocityCommand", Sdf.ValueTypeNames.DoubleArray).SetConnections([out.GetPath()])
            actuator.CreateRelationship("inputs:targetPrim").SetTargets([chassis.GetPath()])
        ros.SetVariantSelection("Disabled")
        original = stage.GetRootLayer().ExportToString()
        session = self.module.commission_fleet_controls(stage, ["AMR_01"])
        self.addCleanup(session.close)
        self.assertEqual(ros.GetVariantSelection(), "Enabled")
        self.assertEqual(self.module.commissioned_fleet_ids(stage), {"AMR_01"})
        stage.MuteLayer(session.layer.identifier)
        self.assertFalse(self.module.commissioned_fleet_ids(stage))
        stage.UnmuteLayer(session.layer.identifier)
        self.assertFalse(robot.GetChild("ros_lidars").IsActive())
        self.assertEqual(stage.GetPrimAtPath(path).GetChild("node_namespace").GetAttribute("inputs:value").Get(), "/amr_01")
        self.assertEqual(stage.GetPrimAtPath(path).GetChild("ros2_subscribe_twist").GetAttribute("inputs:topicName").Get(), "cmd_vel")
        session.close()
        self.assertEqual(ros.GetVariantSelection(), "Disabled")
        self.assertEqual(stage.GetRootLayer().ExportToString(), original)
