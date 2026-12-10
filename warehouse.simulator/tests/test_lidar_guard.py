import importlib.util
from pathlib import Path

from pxr import Sdf, Usd

SIM = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lidar_guard_under_test", SIM / "warehouse_simulator" / "lidar_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def fleet_stage():
    stage = Usd.Stage.CreateInMemory()
    for name, base in (("AGV_01", "Chassis"), ("AMR_01", "Robot/chassis_link")):
        record = f"/World/Fleet/Vehicles/{name}"
        stage.DefinePrim(f"{record}/{base}/FleetScan", "Xform")
        stage.DefinePrim(f"{record}/{base}/FleetScan/Rays")
        graph = stage.DefinePrim(f"{record}/Telemetry", "OmniGraph")
        for node in ("Measure", "Odom", "TF", "RayRead", "Scan", "MountPose", "MountTF", "MapTF"):
            stage.DefinePrim(f"{graph.GetPath()}/{node}")
        stage.GetPrimAtPath(f"{graph.GetPath()}/MountPose").CreateRelationship("inputs:targetPrims").SetTargets(
            [Sdf.Path(f"{record}/{base}/FleetScan/Rays")])
    return stage


def test_the_lidar_and_only_the_nodes_that_read_it_are_switched_off():
    stage = fleet_stage()
    off = guard.suspend_lidar(stage)
    assert sum(p.endswith("/FleetScan") for p in off) == 2
    for name, base in (("AGV_01", "Chassis"), ("AMR_01", "Robot/chassis_link")):
        record = f"/World/Fleet/Vehicles/{name}"
        assert not stage.GetPrimAtPath(f"{record}/{base}/FleetScan").IsActive()
        for node in guard.LIDAR_NODES:
            assert not stage.GetPrimAtPath(f"{record}/Telemetry/{node}").IsActive()
        for node in ("Measure", "Odom", "TF"):  # odometry and the chassis TF keep running
            assert stage.GetPrimAtPath(f"{record}/Telemetry/{node}").IsActive()
        assert stage.GetPrimAtPath(f"{record}/Telemetry/MapTF").IsActive()  # the lidar guard leaves the map frame alone
        targets = stage.GetPrimAtPath(f"{record}/Telemetry/MountPose").GetRelationship("inputs:targetPrims").GetTargets()
        assert [str(t) for t in targets] == [record]  # a node must not point at the sensor that went away


def test_the_dynamic_map_frame_publishers_are_switched_off_and_nothing_else():
    stage = fleet_stage()
    off = guard.suspend_map_tf(stage)
    assert sorted(off) == ["/World/Fleet/Vehicles/AGV_01/Telemetry/MapTF", "/World/Fleet/Vehicles/AMR_01/Telemetry/MapTF"]
    for name in ("AGV_01", "AMR_01"):
        for node in ("Measure", "Odom", "TF", "RayRead", "Scan", "MountPose", "MountTF"):
            assert stage.GetPrimAtPath(f"/World/Fleet/Vehicles/{name}/Telemetry/{node}").IsActive()
    assert guard.suspend_map_tf(stage) == []  # already off
    assert guard.suspend_map_tf(Usd.Stage.CreateInMemory()) == []


def test_a_stage_without_a_fleet_is_left_alone_and_nothing_is_reported():
    stage = Usd.Stage.CreateInMemory()
    assert guard.suspend_lidar(stage) == []
    assert guard.describe([]) == ""
    assert "crashes" in guard.describe(["/a/FleetScan"])
