"""USD scene operations for AutoStore and station-side mission objects."""

from __future__ import annotations

import carb
from pxr import Gf, Sdf, UsdGeom


AUTOSTORE_SYSTEM_NAMES = (
    "AutoStore_System",
    "AutoStore_System_01",
    "AutoStore_System_02",
    "AutoStore_System_03",
    "AutoStore_System_04",
    "AutoStore_System_05",
    "AutoStore_System_06",
)


class StationRuntime:
    def __init__(self, simulator):
        self._simulator = simulator
        self._roof_bot_paths: list[str] = []
        self._roof_bot_start_poses: list[list[float]] = []
        self._roof_system_start_poses: list[list[float]] = []

    def ensure_prims(self) -> None:
        sim = self._simulator
        stage, config = sim._stage, sim._config
        robot_path = config["ros_robot_prim"] if sim._ros_mode else config["robot_prim"]
        for path in (robot_path, "/World/AutoStore_SubAssembly"):
            if not stage.GetPrimAtPath(Sdf.Path(path)).IsValid():
                raise RuntimeError(f"Required warehouse prim is missing: {path}")
        root_path = config["simulation_root"]
        root = stage.GetPrimAtPath(Sdf.Path(root_path))
        if not root.IsValid():
            root = UsdGeom.Xform.Define(stage, root_path).GetPrim()
        if not root.HasAttribute("warehouse:missionStatus"):
            root.CreateAttribute("warehouse:missionStatus", Sdf.ValueTypeNames.String).Set("queued")
        if not root.HasAttribute("warehouse:missionProgress"):
            root.CreateAttribute("warehouse:missionProgress", Sdf.ValueTypeNames.Float).Set(0.0)
        carton_path = config["carton_prim"]
        if not stage.GetPrimAtPath(Sdf.Path(carton_path)).IsValid():
            carton = UsdGeom.Cube.Define(stage, carton_path)
            carton.CreateSizeAttr(1.0)
            carton.AddTranslateOp().Set(Gf.Vec3d(*config["bin_pickup_pose"]))
            carton.AddScaleOp().Set(Gf.Vec3f(0.65, 0.45, 0.35))
            UsdGeom.Gprim(carton).CreateDisplayColorAttr([Gf.Vec3f(0.94, 0.48, 0.08)])
        for placeholder_path in (
            f"{config['simulation_root']}/AutoStoreRetrievalRobot",
            f"{config['simulation_root']}/AutoStoreRoofFleet",
        ):
            placeholder = stage.GetPrimAtPath(Sdf.Path(placeholder_path))
            if placeholder.IsValid():
                UsdGeom.Imageable(placeholder).MakeInvisible()

        self._roof_bot_paths = []
        self._roof_bot_start_poses = []
        self._roof_system_start_poses = []
        xform_cache = UsdGeom.XformCache()
        for system_name in AUTOSTORE_SYSTEM_NAMES:
            system_path = f"/World/AutoStore_SubAssembly/{system_name}"
            system = stage.GetPrimAtPath(Sdf.Path(system_path))
            if not system.IsValid():
                continue
            bot_path = f"{system_path}/AutoStore_Bot_sim11"
            bot = stage.GetPrimAtPath(Sdf.Path(bot_path))
            if not bot.IsValid():
                carb.log_warn(f"[warehouse.stations] AutoStore bot missing: {bot_path}")
                continue
            bot_position = xform_cache.GetLocalToWorldTransform(bot).ExtractTranslation()
            system_position = xform_cache.GetLocalToWorldTransform(system).ExtractTranslation()
            self._roof_bot_paths.append(system_path)
            self._roof_bot_start_poses.append([float(value) for value in bot_position])
            self._roof_system_start_poses.append([float(value) for value in system_position])
        if len(self._roof_bot_paths) != len(AUTOSTORE_SYSTEM_NAMES):
            raise RuntimeError(
                f"Expected {len(AUTOSTORE_SYSTEM_NAMES)} real AutoStore bots; "
                f"found {len(self._roof_bot_paths)}"
            )

    @property
    def has_retrieval_bot(self) -> bool:
        return bool(self._roof_bot_paths)

    def set_retrieval_bot_position(self, position: list[float]) -> None:
        self._set_bot_position(0, position)

    def animate_roof_fleet(self, elapsed: float) -> None:
        for index, start_pose in enumerate(self._roof_bot_start_poses[1:], start=1):
            cycle = (elapsed * (0.13 + index * 0.011) + index * 0.29) % 2.0
            amount = cycle if cycle <= 1.0 else 2.0 - cycle
            x = 16.6 + (30.4 - 16.6) * amount
            self._set_bot_position(index, [x, start_pose[1], start_pose[2]])

    def _set_bot_position(self, index: int, position: list[float]) -> None:
        if index >= len(self._roof_bot_paths):
            return
        bot_start = self._roof_bot_start_poses[index]
        system_start = self._roof_system_start_poses[index]
        system_target = [
            system_start[axis] + float(position[axis]) - bot_start[axis]
            for axis in range(3)
        ]
        system = self._simulator._stage.GetPrimAtPath(Sdf.Path(self._roof_bot_paths[index]))
        self._simulator._set_world_translate(system, system_target)
