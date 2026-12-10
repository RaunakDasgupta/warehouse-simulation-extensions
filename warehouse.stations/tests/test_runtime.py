import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

from pxr import Sdf, Usd, UsdGeom


sys.path.insert(0, str(Path(__file__).parents[1]))
sys.modules.setdefault("carb", SimpleNamespace(log_warn=Mock()))
omni = ModuleType("omni")
omni.ext = SimpleNamespace(IExt=object)
sys.modules.setdefault("omni", omni)
sys.modules.setdefault("omni.ext", omni.ext)

from warehouse_stations.runtime import StationRuntime


def test_station_runtime_preserves_authored_bots_and_creates_mission_prims():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(stage, "/World/Robot")
    UsdGeom.Xform.Define(stage, "/World/AutoStore_SubAssembly")
    for index in range(7):
        system = f"/World/AutoStore_SubAssembly/AutoStore_System_{index:02d}"
        if index == 0:
            system = "/World/AutoStore_SubAssembly/AutoStore_System"
        UsdGeom.Xform.Define(stage, system)
        UsdGeom.Xform.Define(stage, f"{system}/AutoStore_Bot_sim11")
    sim = SimpleNamespace(
        _stage=stage,
        _config={
            "robot_prim": "/World/Robot",
            "ros_robot_prim": "/World/ROSRobot",
            "simulation_root": "/World/Simulation",
            "carton_prim": "/World/Simulation/Carton",
            "bin_pickup_pose": [1.0, 2.0, 0.5],
        },
        _ros_mode=False,
        _set_world_translate=Mock(),
        _set_translate=Mock(),
    )

    stations = StationRuntime(sim)
    stations.ensure_prims()

    assert stations.has_retrieval_bot
    assert stage.GetPrimAtPath(Sdf.Path("/World/Simulation/Carton")).IsValid()
    assert stage.GetPrimAtPath(Sdf.Path("/World/Simulation")).GetAttribute(
        "warehouse:missionStatus"
    ).Get() == "queued"
