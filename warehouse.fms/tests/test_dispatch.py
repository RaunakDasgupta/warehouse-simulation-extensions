import sys
import math
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


sys.modules.setdefault("carb", SimpleNamespace(log_info=lambda *_: None))
omni = ModuleType("omni")
omni.ext = SimpleNamespace(IExt=object)
sys.modules.setdefault("omni", omni)
sys.modules.setdefault("omni.ext", omni.ext)
sys.path.insert(0, str(Path(__file__).parents[1]))

from warehouse_fms.dispatch import FmsDispatch


def test_dispatch_claims_only_queued_or_claimed_missions():
    assert FmsDispatch.can_start({"missionId": "m-1", "status": "queued"})
    assert FmsDispatch.can_start({"missionId": "m-1", "status": "mission_claimed"})
    assert not FmsDispatch.can_start({"missionId": "m-1", "status": "completed"})
    assert not FmsDispatch.can_start({"status": "queued"})


def test_polling_and_handoff_status_are_mapped_explicitly():
    assert FmsDispatch.poll_path(True) == "/simulation/status"
    assert FmsDispatch.poll_path(False) == "/simulation/missions/next"
    assert FmsDispatch.handoff_status({"status": "nav2_arrived"}) == "arrived"
    assert FmsDispatch.handoff_status({"status": "nav2_failed"}) == "failed"
    assert FmsDispatch.handoff_status({}) == "pending"


@pytest.fixture
def fleet():
    pytest.importorskip("pxr.Usd")
    from pxr import Sdf, Usd, UsdGeom, UsdPhysics

    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 0.01)
    fleet = "/World/Fleet"
    ports = UsdGeom.Xform.Define(stage, fleet + "/Ports")
    ports.AddTranslateOp().Set((100, 200, 30))
    ports.AddRotateZOp().Set(90)
    for i, name in enumerate(("DockA", "DockB"), start=1):
        port = UsdGeom.Xform.Define(stage, ports.GetPath().AppendChild(name))
        translate = port.AddTranslateOp()
        translate.Set((10*i, 0, 0), 0)
        translate.Set((100*i, 0, 0), 24)
        port.AddRotateZOp().Set(45*i)
        p = port.GetPrim()
        station = stage.DefinePrim(f"/World/Station{i}", "Xform")
        p.CreateRelationship("warehouse:station").SetTargets([station.GetPath()])
        p.CreateAttribute("warehouse:dockingValidated", Sdf.ValueTypeNames.Bool).Set(True)
    for route_id, role in (
        ("RetailToPacking", "carton"), ("RetailToShipping", "carton"),
        ("BulkToOutbound", "pallet"), ("InboundToStingray", "pallet"),
        ("AsrsToStingray", "carton"), ("TrolleyToStaging", "trolley")
    ):
        mission = stage.DefinePrim(f"{fleet}/Missions/{route_id}", "Scope")
        mission.CreateAttribute("warehouse:role", Sdf.ValueTypeNames.Token).Set(role)
        for field, name in (("source", "DockA"), ("destination", "DockB")):
            mission.CreateRelationship("warehouse:" + field).SetTargets([ports.GetPath().AppendChild(name)])
    for vehicle_id, role in (("AGV_01", "pallet"), ("AGV_02", "pallet"), ("AMR_01", "carton"),
                             ("AMR_02", "carton"), ("AMR_03", "trolley")):
        vehicle = stage.DefinePrim(f"{fleet}/Vehicles/{vehicle_id}", "Xform")
        rig = stage.DefinePrim("/World/OriginalAGV", "Xform") if vehicle_id == "AGV_01" else vehicle
        if vehicle_id.startswith("AMR"):
            rig = stage.DefinePrim(vehicle.GetPath().AppendChild("Rig"), "Xform")
        UsdPhysics.RigidBodyAPI.Apply(stage.DefinePrim(rig.GetPath().AppendChild("Chassis"), "Xform"))
        vehicle.CreateRelationship("warehouse:robot").SetTargets([rig.GetPath()])
        vehicle.CreateAttribute("warehouse:role", Sdf.ValueTypeNames.Token).Set(role)
        vehicle.CreateAttribute("warehouse:rosNamespace", Sdf.ValueTypeNames.String).Set("/" + vehicle_id.lower())
        vehicle.CreateAttribute("warehouse:dispatchReady", Sdf.ValueTypeNames.Bool).Set(False)
    return stage


def plan(stage, route="RetailToPacking"):
    return FmsDispatch.preflight_route(stage, route, time_code=24, map_frame="map")


@pytest.mark.parametrize(("route", "ids"), [
    ("RetailToPacking", ["AMR_01", "AMR_02"]), ("RetailToShipping", ["AMR_01", "AMR_02"]),
    ("BulkToOutbound", ["AGV_01", "AGV_02"]), ("InboundToStingray", ["AGV_01", "AGV_02"]),
    ("AsrsToStingray", ["AMR_01", "AMR_02"]), ("TrolleyToStaging", ["AMR_03"]),
])
def test_ppt_preflight_measures_ports_and_lists_candidates(fleet, route, ids):
    p = plan(fleet, route)
    assert [v["vehicle_id"] for v in p["vehicles"]] == ids
    for v in p["vehicles"]:
        vehicle_id = v["vehicle_id"]
        expected = "/World/OriginalAGV" if vehicle_id == "AGV_01" else "/World/Fleet/Vehicles/" + vehicle_id
        assert v["robot"] == (expected + "/Rig" if vehicle_id.startswith("AMR") else expected)
        assert v["action"] == "/" + v["vehicle_id"].lower() + "/navigate_to_pose"
        assert v["dispatch_ready"] is False
    assert p["action_type"] == "nav2_msgs/action/NavigateToPose"
    for i, g in enumerate(p["goals"], start=1):
        assert g["frame_id"] == "map"
        assert g["station"] == f"/World/Station{i}"
        assert g["position"] == pytest.approx((1, 2+i, 0.3))
        angle = math.radians(90 + i*45) / 2
        q = g["orientation"]
        assert math.hypot(*q) == pytest.approx(1)
        assert abs(q[2]*math.sin(angle) + q[3]*math.cos(angle)) == pytest.approx(1)


@pytest.mark.parametrize(("record", "relationship", "targets"), [
    ("Missions/RetailToPacking", "destination", []),
    ("Missions/RetailToPacking", "source", ["/World/Station1"]),
    ("Missions/RetailToPacking", "source", ["/World/Fleet/Ports/DockA", "/World/Fleet/Ports/DockB"]),
    ("Ports/DockB", "station", ["/World/Missing"]),
    ("Vehicles/AMR_01", "robot", ["/World/Fleet/Vehicles/AMR_01.warehouse:role"]),
])
def test_invalid_relationship_blocks_whole_preflight(fleet, record, relationship, targets):
    fleet.GetPrimAtPath("/World/Fleet/" + record).GetRelationship("warehouse:" + relationship).SetTargets(targets)
    with pytest.raises(ValueError):
        plan(fleet)


def test_preflight_observes_live_edits_and_never_uses_an_unvalidated_port(fleet):
    plan(fleet)
    dock = fleet.GetPrimAtPath("/World/Fleet/Ports/DockB")
    dock.GetAttribute("warehouse:dockingValidated").Set(False)
    with pytest.raises(ValueError, match="DockB.*not validated"):
        plan(fleet)
    dock.RemoveProperty("warehouse:dockingValidated")
    with pytest.raises(ValueError, match="dockingValidated"):
        plan(fleet)


def test_ambiguous_endpoint_or_unknown_route_is_not_dispatchable(fleet):
    fleet.GetPrimAtPath("/World/Fleet/Vehicles/AMR_01").GetAttribute("warehouse:rosNamespace").Set(
        "/agv_01")
    with pytest.raises(ValueError, match="ambiguous"):
        plan(fleet)
    with pytest.raises(ValueError, match="Unknown PPT route"):
        plan(fleet, "AdHoc")


def test_record_only_self_binding_and_wrong_roster_role_are_rejected(fleet):
    truck = "/World/Fleet/Vehicles/AGV_02"
    fleet.GetPrimAtPath(truck).GetAttribute("warehouse:role").Set("carton")
    with pytest.raises(ValueError, match="expected warehouse:role pallet"):
        plan(fleet)
    fleet.GetPrimAtPath(truck).GetAttribute("warehouse:role").Set("pallet")
    fleet.RemovePrim(truck + "/Chassis")
    with pytest.raises(ValueError, match="not a physical rig"):
        plan(fleet)


def test_ros_goal_adapter_uses_preflight_pose_and_supplied_stamp():
    action = pytest.importorskip("nav2_msgs.action")
    from builtin_interfaces.msg import Time
    from warehouse_fms_ros import to_navigate_to_pose_goal

    goal = {"frame_id": "map", "position": [1.25, -2.5, 0.3], "orientation": [0., 0., -0.6, 0.8]}
    stamp = Time(sec=17, nanosec=125)
    request = to_navigate_to_pose_goal(goal, stamp=stamp)
    assert isinstance(request, action.NavigateToPose.Goal)
    assert request.pose.header.frame_id == goal["frame_id"]
    assert request.pose.header.stamp == stamp
    p, q = request.pose.pose.position, request.pose.pose.orientation
    assert [p.x, p.y, p.z] == goal["position"]
    assert [q.x, q.y, q.z, q.w] == goal["orientation"]
