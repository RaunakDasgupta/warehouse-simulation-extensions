"""Runtime setup for the articulated vehicle used by warehouse missions."""

import math
import os
from pathlib import Path

import carb
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics


class VehicleRuntime:
    def __init__(self, simulator):
        self._simulator = simulator
        self._carrier_visual_offset = None
        self._carrier_visual_start_world = None
        self._carrier_visual_matrix_attr = None

    def install_articulated_carter(self) -> None:
        sim = self._simulator
        assert sim._stage is not None
        assert sim._scene_path is not None
        config = sim._config
        ros_path = config["ros_robot_prim"]
        asset_path = os.environ.get("WAREHOUSE_CARTER_ASSET") or config["ros_robot_asset"]
        if not asset_path.startswith("https://"):
            asset_path = str((sim._scene_path.parent / Path(asset_path)).resolve(strict=True))
        ros_prim = sim._stage.GetPrimAtPath(Sdf.Path(ros_path))
        if not ros_prim.IsValid():
            ros_prim = sim._stage.DefinePrim(ros_path, "Xform")
            if not ros_prim.GetReferences().AddReference(str(asset_path)):
                raise RuntimeError(f"Could not reference the Nova Carter ROS asset: {asset_path}")

        clock_path = f"{config['simulation_root']}/ros_clock"
        clock = sim._stage.GetPrimAtPath(Sdf.Path(clock_path))
        if not clock.IsValid():
            clock = sim._stage.OverridePrim(clock_path)
            clock.GetReferences().AddReference(str(asset_path), Sdf.Path("/ros_clock"))

        sim._set_translate(ros_prim, list(config["ros_robot_start_pose"]))
        sim._set_orientation(ros_prim, float(config.get("robot_start_yaw", 0.0)))
        self._configure_carter_graphs(ros_path)
        self._configure_carrier_appearance(ros_path)
        self._ensure_navigation_floor()
        carb.log_info("[warehouse.vehicles] Articulated Nova Carter and ROS Action Graphs installed")

    def _configure_carrier_appearance(self, ros_path: str) -> None:
        sim = self._simulator
        assert sim._stage is not None
        visual = sim._stage.GetPrimAtPath(Sdf.Path(sim._config["robot_prim"]))
        chassis = sim._stage.GetPrimAtPath(Sdf.Path(f"{ros_path}/chassis_link"))
        if not visual.IsValid() or not chassis.IsValid():
            raise RuntimeError("The warehouse Carter body or articulated chassis is missing")

        UsdGeom.Imageable(visual).MakeVisible()
        static_wheels = sim._stage.GetPrimAtPath(Sdf.Path(f"{sim._config['robot_prim']}/Tire_Base"))
        if static_wheels.IsValid():
            UsdGeom.Imageable(static_wheels).MakeVisible()
        for suffix in (
            "chassis_link/visual",
            "chassis_link/sensors",
            "caster_frame_base/visual",
            "caster_swivel_left/visual",
            "caster_wheel_left/visual",
            "caster_swivel_right/visual",
            "caster_wheel_right/visual",
            "wheel_left/visual",
            "wheel_right/visual",
        ):
            stock_body = sim._stage.GetPrimAtPath(Sdf.Path(f"{ros_path}/{suffix}"))
            if stock_body.IsValid():
                UsdGeom.Imageable(stock_body).MakeInvisible()

        cache = UsdGeom.XformCache()
        visual_world = cache.GetLocalToWorldTransform(visual)
        visual_world.SetTranslateOnly(Gf.Vec3d(*sim._config["ros_robot_start_pose"]))
        chassis_world = cache.GetLocalToWorldTransform(chassis)
        self._carrier_visual_start_world = Gf.Matrix4d(visual_world)
        self._carrier_visual_offset = visual_world * chassis_world.GetInverse()
        xformable = UsdGeom.Xformable(visual)
        xformable.ClearXformOpOrder()
        self._carrier_visual_matrix_attr = xformable.AddTransformOp().GetAttr()
        self._carrier_visual_matrix_attr.Set(visual_world)

    def _configure_carter_graphs(self, ros_path: str) -> None:
        sim = self._simulator
        assert sim._stage is not None
        for suffix in (
            "right_hawk",
            "left_hawk",
            "back_hawk",
            "front_owl",
            "back_owl",
            "left_owl",
            "right_owl",
            "chassis_imu",
        ):
            graph = sim._stage.GetPrimAtPath(Sdf.Path(f"{ros_path}/{suffix}"))
            if graph.IsValid():
                graph.SetActive(False)
        sim._set_attribute(f"{ros_path}/front_hawk/left_camera_render_product", "inputs:width", 640)
        sim._set_attribute(f"{ros_path}/front_hawk/left_camera_render_product", "inputs:height", 360)
        sim._set_attribute(f"{ros_path}/front_hawk/left_camera_publish_image", "inputs:frameSkipCount", 3)
        sim._set_attribute(f"{ros_path}/front_hawk/right_camera_render_product", "inputs:enabled", False)
        sim._set_attribute(f"{ros_path}/front_hawk/right_camera_publish_image", "inputs:enabled", False)
        sim._set_attribute(f"{ros_path}/ros_lidars/publish_front_2d_lidar_scan", "inputs:enabled", False)
        sim._set_attribute(f"{ros_path}/ros_lidars/publish_back_2d_lidar_scan", "inputs:enabled", False)
        sim._set_attribute(f"{ros_path}/ros_lidars/front_3d_lidar_render_product", "inputs:width", 512)
        sim._set_attribute(f"{ros_path}/ros_lidars/front_3d_lidar_render_product", "inputs:height", 256)

    def _ensure_navigation_floor(self) -> None:
        sim = self._simulator
        assert sim._stage is not None
        floor_path = f"{sim._config['simulation_root']}/CarterNavigationFloor"
        floor = UsdGeom.Cube.Define(sim._stage, floor_path)
        floor.CreateSizeAttr(1.0)
        ground_z = float(sim._config["robot_start_pose"][2])
        sim._set_translate(floor.GetPrim(), [-20.0, -160.0, ground_z - 0.05])
        scale = floor.GetPrim().GetAttribute("xformOp:scale")
        if not scale:
            scale = floor.AddScaleOp().GetAttr()
        scale.Set(Gf.Vec3f(80.0, 80.0, 0.1))
        UsdPhysics.CollisionAPI.Apply(floor.GetPrim())
        UsdGeom.Imageable(floor.GetPrim()).MakeInvisible()

    def reset_ros_robot(self) -> None:
        sim = self._simulator
        if not sim._ros_mode or sim._stage is None:
            sim._timeline.pause()
            return
        sim._timeline.stop()
        sim._timeline.pause()
        robot = sim._stage.GetPrimAtPath(Sdf.Path(sim._config["ros_robot_prim"]))
        sim._set_translate(robot, list(sim._config["ros_robot_start_pose"]))
        sim._set_orientation(robot, float(sim._config.get("robot_start_yaw", 0.0)))
        if self._carrier_visual_matrix_attr and self._carrier_visual_start_world:
            self._carrier_visual_matrix_attr.Set(self._carrier_visual_start_world)

    def sync_carrier_visual(self) -> list[float] | None:
        sim = self._simulator
        if (
            sim._stage is None
            or self._carrier_visual_offset is None
            or self._carrier_visual_matrix_attr is None
        ):
            return
        from omni.physx import get_physx_interface

        # With Fabric enabled, USD xforms can still contain the authored start pose.
        pose = get_physx_interface().get_rigidbody_transformation(
            f"{sim._config['ros_robot_prim']}/chassis_link"
        )
        if not pose["ret_val"]:
            return None
        x, y, z, w = pose["rotation"]
        chassis_world = Gf.Matrix4d(1.0).SetRotate(Gf.Quatd(w, x, y, z))
        chassis_world.SetTranslateOnly(Gf.Vec3d(*pose["position"]))
        self._carrier_visual_matrix_attr.Set(self._carrier_visual_offset * chassis_world)
        return list(pose["position"])

    def load_carton(self) -> tuple[list[float], list[float]]:
        sim = self._simulator
        robot_pose = self.sync_carrier_visual()
        if not robot_pose or not math.dist(robot_pose[:2], sim._config["nav2_goal_pose"][:2]) <= 0.35:
            raise RuntimeError("Nav2 arrived but the simulated chassis is not at the pickup port")
        deck = sim._stage.GetPrimAtPath(sim._config["robot_prim"] + "/Conveyor")
        carton = sim._stage.GetPrimAtPath(sim._config["carton_prim"])
        if not deck or not carton:
            raise RuntimeError("Carter pickup deck or mission carton is missing")
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        bounds = cache.ComputeWorldBound(deck).ComputeAlignedRange()
        load = cache.ComputeWorldBound(carton).ComputeAlignedRange()
        if bounds.IsEmpty() or load.IsEmpty():
            raise RuntimeError("Carter pickup deck or carton has no measurable surface")
        position = list(bounds.GetMidpoint())
        position[2] = bounds.GetMax()[2] + load.GetSize()[2] / 2
        sim._set_world_translate(carton, position)
        return robot_pose, position
