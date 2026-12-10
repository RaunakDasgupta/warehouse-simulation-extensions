"""Composed-scene tests: no network resolver, Kit timeline, DDS or ROS process."""

import itertools
import json
import math
import unittest
from pathlib import Path

from PIL import Image
from pxr import Gf, Usd, UsdGeom, UsdPhysics


VEHICLES = Path(__file__).resolve().parents[1]
MAP = VEHICLES / "maps" / "map-20261202-112654-808738"
ROOT = "/World/Fleet/Vehicles"
ROLES = dict(AGV_01="pallet", AGV_02="pallet", AMR_01="carton", AMR_02="carton", AMR_03="trolley")


class FleetSceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        entrypoint = VEHICLES.parent / "warehouse.simulator" / "Final_Assembly.usd"
        cls.stage = Usd.Stage.Open(str(entrypoint), load=Usd.Stage.LoadNone)

    def test_roster_survives_unloaded_carters_and_forks_are_independent(self):
        stage = self.stage
        self.assertFalse(stage.GetCompositionErrors())
        self.assertEqual({p.GetName() for p in stage.GetPrimAtPath(ROOT).GetChildren()}, ROLES.keys())
        self.assertFalse(stage.GetPrimAtPath("/World/Nova_Carter").IsActive())
        self.assertFalse(stage.GetPrimAtPath("/World/Forklift_B01_PR_V_NVD_01").IsActive())
        targets = set()
        for name, role in ROLES.items():
            record = stage.GetPrimAtPath(f"{ROOT}/{name}")
            self.assertEqual(record.GetAttribute("warehouse:role").Get(), role)
            self.assertIs(record.GetAttribute("warehouse:dispatchReady").Get(), False)
            self.assertEqual(record.GetAttribute("warehouse:rosNamespace").Get(), "/" + name.lower())
            target, = record.GetRelationship("warehouse:robot").GetTargets()
            targets.add(target)
            robot = stage.GetPrimAtPath(target)
            if role == "pallet":
                self.assertEqual(robot, record)
                self.assertEqual(robot.GetCustomDataByKey("warehouse:physicsRig"), 1)
                self.assertTrue(robot.HasAPI(UsdPhysics.ArticulationRootAPI))
                joints = [p for p in Usd.PrimRange(robot) if p.IsA(UsdPhysics.Joint)]
                self.assertEqual({j.GetName() for j in joints}, {"Steering", "RearDrive", "Load1", "Load2", "Load3", "Load4"})
                for joint in joints:
                    for rel in ("physics:body0", "physics:body1"):
                        body, = joint.GetRelationship(rel).GetTargets()
                        self.assertTrue(body.HasPrefix(target) and stage.GetPrimAtPath(body).HasAPI(UsdPhysics.RigidBodyAPI))
            else:
                self.assertTrue(robot.HasPayload() and not robot.IsLoaded())
                arc, = robot.GetMetadata("payload").GetAddedOrExplicitItems()
                self.assertTrue(arc.assetPath.endswith("/Isaac/6.0/Isaac/Samples/ROS2/Robots/Nova_Carter_ROS.usd"))
                self.assertEqual(str(arc.primPath), "/nova_carter_ros2_sensors")
                self.assertEqual(robot.GetMetadata("variantSelection")["ROS"], "Disabled")
        self.assertEqual(len(targets), 5)

    def test_namespaced_telemetry_is_chassis_bound_without_command_inputs(self):
        clock = self.stage.GetPrimAtPath("/World/Fleet/Clock/Publish")
        self.assertEqual(clock.GetAttribute("inputs:topicName").Get(), "/clock")
        fleet = self.stage.GetPrimAtPath("/World/Fleet")
        types = [p.GetAttribute("node:type").Get() for p in Usd.PrimRange.AllPrims(fleet)]
        self.assertEqual(types.count("isaacsim.ros2.bridge.ROS2PublishClock"), 1)
        self.assertFalse(any(t and ("Controller" in t or "Subscribe" in t) for t in types))
        for name, role in ROLES.items():
            record = self.stage.GetPrimAtPath(f"{ROOT}/{name}")
            target, = record.GetRelationship("warehouse:robot").GetTargets()
            graph = (record if role == "pallet" else self.stage.GetPrimAtPath(target)).GetChild("Telemetry")
            body = target.AppendChild("Chassis" if role == "pallet" else "chassis_link")
            self.assertEqual(graph.GetChild("Measure").GetRelationship("inputs:chassisPrim").GetTargets(), [body])
            for node, topic, parent, child in (("Odom", "odom", "odomFrameId", "chassisFrameId"),
                                              ("TF", "tf", "parentFrameId", "childFrameId")):
                prim = graph.GetChild(node)
                self.assertEqual(prim.GetAttribute("inputs:nodeNamespace").Get(), "/" + name.lower())
                self.assertEqual(prim.GetAttribute("inputs:topicName").Get(), topic)
                self.assertEqual(prim.GetAttribute("inputs:" + parent).Get(), name.lower() + "/odom")
                self.assertEqual(prim.GetAttribute("inputs:" + child).Get(), name.lower() + "/base_link")
                for attr in prim.GetAuthoredAttributes():
                    for connection in attr.GetConnections():
                        self.assertTrue(connection.HasPrefix(graph.GetPath()) and self.stage.GetAttributeAtPath(connection))

    def test_amrs_show_the_original_conveyor_and_publish_their_own_forward_camera(self):
        for name in ("AMR_01", "AMR_02", "AMR_03"):
            robot = self.stage.GetPrimAtPath(f"{ROOT}/{name}/Robot")
            body = robot.GetChild("chassis_link")
            original = body.GetChild("WarehouseCarter")
            self.assertTrue(original and original.GetChild("Conveyor").IsDefined(), name)
            self.assertTrue(original.GetChild("Tire_Base").IsDefined())
            self.assertEqual(body.GetChild("visual").GetAttribute("visibility").Get(), "invisible")
            optical = body.GetChild("FrontOptical")
            camera = optical.GetChild("Camera")
            self.assertTrue(camera.IsA(UsdGeom.Camera))
            cache = UsdGeom.XformCache()
            for prim, axis in ((camera, (0, 0, -1)), (optical, (0, 0, 1))):
                matrix, _ = cache.ComputeRelativeTransform(prim, body)
                self.assertTrue(Gf.IsClose(matrix.TransformDir(Gf.Vec3d(*axis)), Gf.Vec3d(1, 0, 0), 1e-6))
            graph = robot.GetChild("Telemetry")
            product = graph.GetChild("RenderProduct")
            self.assertEqual(product.GetRelationship("inputs:cameraPrim").GetTargets(), [camera.GetPath()])
            for node, topic in (("RGB", "front_camera/image_raw"), ("CameraInfo", "front_camera/camera_info")):
                pub = graph.GetChild(node)
                self.assertEqual(pub.GetAttribute("inputs:renderProductPath").GetConnections(),
                                 [product.GetPath().AppendProperty("outputs:renderProductPath")])
                self.assertEqual(pub.GetAttribute("inputs:topicName").Get(), topic)
                self.assertEqual(pub.GetAttribute("inputs:nodeNamespace").Get(), "/" + name.lower())
                self.assertEqual(pub.GetAttribute("inputs:frameId").Get(), name.lower() + "/front_camera_optical")

    def test_staged_footprints_are_separate_and_on_free_not_unknown_map_cells(self):
        metadata = json.loads((MAP / "scene.json").read_text())
        self.assertEqual(metadata["forklift_prim"], "/World/Forklift_B01_PR_V_NVD_01")
        ox, oy = metadata["origin_m"]
        r = metadata["resolution_m"]
        starts = []
        with Image.open(MAP / "map.png") as image:
            grid = image.convert("L")
        for name, role in ROLES.items():
            record = self.stage.GetPrimAtPath(f"{ROOT}/{name}")
            target, = record.GetRelationship("warehouse:robot").GetTargets()
            robot = self.stage.GetPrimAtPath(target)
            x, y, _ = UsdGeom.XformCache().GetLocalToWorldTransform(robot).ExtractTranslation()
            radius = 2.4 if role == "pallet" else 1.3
            starts.append((x, y, radius))
            extent = (math.floor((x-radius-ox)/r), grid.height-1-math.floor((y+radius-oy)/r),
                      1+math.floor((x+radius-ox)/r), grid.height-math.floor((y-radius-oy)/r))
            self.assertEqual(grid.crop(extent).getextrema(), (255, 255), name)
        for (x, y, r), (xx, yy, rr) in itertools.combinations(starts, 2):
            self.assertGreater(max(abs(x-xx), abs(y-yy)), r+rr)

    def test_world_odom_scan_and_sensor_tf_use_actual_unit_measurements(self):
        xforms = UsdGeom.XformCache()
        self.assertEqual(UsdGeom.GetStageMetersPerUnit(self.stage), 1.0)
        for name, role in ROLES.items():
            record = self.stage.GetPrimAtPath(f"{ROOT}/{name}")
            target, = record.GetRelationship("warehouse:robot").GetTargets()
            body = self.stage.GetPrimAtPath(target.AppendChild("Chassis" if role == "pallet" else "chassis_link"))
            graph = (record if role == "pallet" else self.stage.GetPrimAtPath(target)).GetChild("Telemetry")
            ns = "/" + name.lower()

            def attr(node, port):
                return graph.GetChild(node).GetAttribute(port)

            def targets(node, rel):
                return graph.GetChild(node).GetRelationship(rel).GetTargets()

            def wired(node, dst, source, src):
                a = attr(node, "inputs:" + dst)
                self.assertEqual(a.GetConnections(), [attr(source, "outputs:" + src).GetPath()], str(a.GetPath()))

            self.assertEqual(attr("WorldPose", "node:type").Get(), "isaacsim.core.nodes.IsaacReadWorldPose")
            self.assertEqual(attr("WorldPose", "node:typeVersion").Get(), 2)
            self.assertEqual(targets("WorldPose", "inputs:prim"), [body.GetPath()])
            for node, pos, quat in (("Odom", "position", "orientation"), ("TF", "translation", "rotation")):
                wired(node, pos, "WorldPose", "translation")
                wired(node, quat, "WorldPose", "orientation")
            wired("Odom", "linearVelocity", "Measure", "linearVelocity")
            wired("Odom", "angularVelocity", "Measure", "angularVelocity")
            self.assertEqual(attr("MapTF", "inputs:childFrameId").Get(), attr("TF", "inputs:parentFrameId").Get())
            self.assertEqual(attr("MapTF", "inputs:parentFrameId").Get(), "map")
            self.assertEqual(attr("MapTF", "inputs:rotation").Get(), Gf.Quatd.GetIdentity())
            self.assertEqual(attr("MapTF", "inputs:translation").Get(), Gf.Vec3d(0))

            sensor_path, = targets("RayRead", "inputs:raycastSensorPrim")
            self.assertTrue(sensor_path.HasPrefix(body.GetPath()))
            sensor = self.stage.GetPrimAtPath(sensor_path)
            self.assertEqual(sensor.GetTypeName(), "IsaacRaycastSensor")
            self.assertEqual(targets("MountPose", "inputs:parentPrim"), [body.GetPath()])
            mounts = [sensor_path]
            frames = [attr("Scan", "inputs:frameId").Get()]
            if role != "pallet":
                mounts.append(body.GetPath().AppendChild("FrontOptical"))
                frames.append(attr("RGB", "inputs:frameId").Get())
            self.assertEqual(targets("MountPose", "inputs:targetPrims"), mounts)
            relative, reset = xforms.ComputeRelativeTransform(sensor, body)
            self.assertFalse(reset)
            self.assertTrue(Gf.IsClose(relative.ExtractTranslation(),
                                       Gf.Vec3d(1.35 if role == "pallet" else 0.55, 0, 1.05), 1e-8))
            self.assertTrue(Gf.IsClose(relative.ExtractRotationMatrix(), Gf.Matrix3d(1), 1e-8))
            self.assertTrue(Gf.IsClose(relative * xforms.GetLocalToWorldTransform(body),
                                       xforms.GetLocalToWorldTransform(sensor), 1e-8))
            wired("MountTF", "orientations", "MountPose", "orientations")
            wired("MountTF", "translations", "MountPose", "translations")
            wired("MountTF", "execIn", "MountPose", "execOut")
            self.assertEqual(list(attr("MountTF", "inputs:parentFrames").Get()), [name.lower() + "/base_link"] * len(mounts))
            self.assertEqual(list(attr("MountTF", "inputs:childFrames").Get()), frames)
            self.assertEqual(attr("Scan", "inputs:frameId").Get(), name.lower() + "/scan")
            for node in ("MapTF", "MountTF", "Scan"):
                self.assertEqual(attr(node, "inputs:nodeNamespace").Get(), ns)
                self.assertEqual(attr(node, "inputs:topicName").Get(), "scan" if node == "Scan" else "tf")
                wired(node, "timeStamp", "Time", "simulationTime")
            self.assertEqual(attr("RayRead", "node:type").Get(), "isaacsim.sensors.physics.IsaacReadRaycastSensor")
            self.assertEqual(attr("Scan", "node:typeVersion").Get(), 3)
            wired("Scan", "linearDepthData", "RayRead", "depths")
            wired("Scan", "execIn", "RayRead", "execOut")
            self.assertIsNone(attr("Scan", "inputs:linearDepthData").Get())
            self.assertTrue(sensor.GetAttribute("enabled").Get())
            count = sensor.GetAttribute("numRays").Get()
            self.assertEqual(attr("Scan", "inputs:numCols").Get(), count)
            self.assertEqual(attr("Scan", "inputs:numRows").Get(), 1)
            origins, dirs, delays = [sensor.GetAttribute(n).Get() for n in ("rayOrigins", "rayDirections", "rayTimeOffsets")]
            self.assertEqual((len(origins), len(dirs), len(delays)), (count, count, count))
            low, high = attr("Scan", "inputs:azimuthRange").Get()
            step = attr("Scan", "inputs:horizontalResolution").Get()
            self.assertAlmostEqual(high, low + (count - 1) * step)
            self.assertAlmostEqual(count * step, 360)
            self.assertEqual(tuple(attr("Scan", "inputs:depthRange").Get()),
                             tuple(sensor.GetAttribute(n).Get() for n in ("minRange", "maxRange")))
            for i, (origin, direction, delay) in enumerate(zip(origins, dirs, delays)):
                a = math.radians(low + i * step)
                self.assertTrue(Gf.IsClose(direction, Gf.Vec3f(math.cos(a), math.sin(a), 0), 1e-6))
                self.assertEqual((origin, delay), (Gf.Vec3f(0), 0))
