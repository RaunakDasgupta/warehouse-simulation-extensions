import hashlib
import importlib.util
import math
import sys
from pathlib import Path

import pytest
from pxr import Sdf, Usd

ROOT = Path(__file__).parents[2]
SCENE = ROOT / "warehouse.simulator" / "Final_Assembly.usd"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def sc():
    return load("sim_commissioning_module", ROOT / "warehouse.simulator" / "warehouse_simulator" / "sim_commissioning.py")


def _prim(stage, path, **attrs):
    prim = stage.DefinePrim(path, "Xform")
    for name, value in attrs.items():
        kind = Sdf.ValueTypeNames.Bool if isinstance(value, bool) else Sdf.ValueTypeNames.String
        prim.CreateAttribute("warehouse:" + name, kind, custom=True).Set(value)
    return prim


def _vehicle(stage, name, role, robots=1):
    prim = _prim(stage, f"/World/Fleet/Vehicles/{name}", role=role, dispatchReady=False)
    rel = prim.CreateRelationship("warehouse:robot", custom=True)
    for i in range(robots):
        rel.AddTarget(f"/World/Fleet/Vehicles/{name}/Robot{i}")
    return prim


@pytest.fixture
def stage():
    s = Usd.Stage.CreateInMemory()
    _vehicle(s, "AGV_01", "pallet")
    _vehicle(s, "AMR_01", "carton")
    _vehicle(s, "AMR_03", "trolley")
    _vehicle(s, "ODD_01", "forklift")
    _vehicle(s, "TWO_01", "carton", robots=2)
    for name, role in (("A_OUT", "source_release"), ("B_IN", "delivery"), ("C_IN", "delivery"), ("D_IN", None)):
        port = _prim(s, f"/World/Fleet/Ports/{name}", dockingValidated=False, **({"portRole": role} if role else {}))
        if name != "C_IN":  # C_IN points at a marker that does not exist
            _prim(s, f"/World/Fleet/Placements/{name}", placementValidated=False)
        port.CreateRelationship("warehouse:placementXform", custom=True).AddTarget(f"/World/Fleet/Placements/{name}")
    return s


def root_text(stage):
    return stage.GetRootLayer().ExportToString()


def test_plan_uses_estimates_and_only_eligible_prims(sc, stage):
    p = sc.plan(stage)
    assert p == {"vehicles": {"AGV_01": 1.94, "AMR_01": 0.8, "AMR_03": 1.4}, "ports": ["A_OUT", "B_IN"], "placements": ["A_OUT", "B_IN"]}


def test_plan_keeps_an_authored_radius(sc, stage):
    stage.GetPrimAtPath("/World/Fleet/Vehicles/AMR_01").CreateAttribute("warehouse:loadedRadius", Sdf.ValueTypeNames.Double).Set(1.7)
    assert sc.plan(stage)["vehicles"]["AMR_01"] == 1.7


def test_apply_writes_only_the_session_layer_and_is_idempotent(sc, stage):
    before = root_text(stage)
    lines = sc.apply(stage)
    assert root_text(stage) == before
    assert "dispatchReady" in stage.GetSessionLayer().ExportToString()
    agv = stage.GetPrimAtPath("/World/Fleet/Vehicles/AGV_01")
    assert agv.GetAttribute("warehouse:dispatchReady").Get() is True
    assert agv.GetAttribute("warehouse:loadedRadius").Get() == 1.94
    assert agv.GetAttribute("warehouse:commissionSource").Get() == "simulation"
    assert stage.GetPrimAtPath("/World/Fleet/Ports/A_OUT").GetAttribute("warehouse:dockingValidated").Get() is True
    assert stage.GetPrimAtPath("/World/Fleet/Placements/B_IN").GetAttribute("warehouse:placementValidated").Get() is True
    skipped = [line for line in lines if line.startswith("Skipped")]
    assert any("ODD_01" in line and "role" in line for line in skipped)
    assert any("TWO_01" in line and "exactly one" in line for line in skipped)
    assert any("C_IN" in line and "marker" in line for line in skipped)
    assert any("D_IN" in line and "portRole" in line for line in skipped)
    assert not stage.GetPrimAtPath("/World/Fleet/Vehicles/ODD_01").GetAttribute("warehouse:dispatchReady").Get()
    snapshot = stage.GetSessionLayer().ExportToString()
    again = sc.apply(stage)
    assert stage.GetSessionLayer().ExportToString() == snapshot
    assert all("[unchanged]" in line for line in again if not line.startswith("Skipped"))


def test_clear_resets_only_what_was_commissioned(sc, stage):
    sc.apply(stage)
    sc.set_vehicle(stage, "ODD_01", False)  # manual prims are cleared too: they carry a source
    lines = sc.clear(stage)
    s = sc.status(stage)
    assert not any(v["ready"] or v["radius"] is not None or v["source"] for v in s["vehicles"].values())
    assert not any(p["valid"] for p in s["ports"].values())
    assert any("AGV_01" in line for line in lines)
    assert sc.clear(stage) == ["Nothing to clear: no prim carries a commissioning source."]


def test_clear_leaves_prims_it_never_touched_and_restores_the_authored_radius(sc, stage):
    stage.GetPrimAtPath("/World/Fleet/Vehicles/AMR_01").CreateAttribute("warehouse:loadedRadius", Sdf.ValueTypeNames.Double).Set(1.7)
    stage.GetPrimAtPath("/World/Fleet/Ports/D_IN").GetAttribute("warehouse:dockingValidated").Set(True)  # authored by the scene
    sc.apply(stage)
    sc.clear(stage)
    assert stage.GetPrimAtPath("/World/Fleet/Vehicles/AMR_01").GetAttribute("warehouse:loadedRadius").Get() == 1.7
    assert stage.GetPrimAtPath("/World/Fleet/Ports/D_IN").GetAttribute("warehouse:dockingValidated").Get() is True


def test_manual_vehicle_uses_manual_source_and_validates_input(sc, stage):
    sc.set_vehicle(stage, "AMR_03", True)
    assert sc.status(stage)["vehicles"]["AMR_03"] == {"ready": True, "radius": 1.4, "source": "manual"}
    sc.set_vehicle(stage, "AMR_03", True, 1.5)
    assert sc.status(stage)["vehicles"]["AMR_03"]["radius"] == 1.5
    sc.set_vehicle(stage, "AMR_03", False)
    assert sc.status(stage)["vehicles"]["AMR_03"]["ready"] is False
    for bad in (0, -1, 10, 11, math.nan, math.inf, True, "2"):
        with pytest.raises(ValueError):
            sc.set_vehicle(stage, "AGV_01", True, bad)
    with pytest.raises(ValueError):
        sc.set_vehicle(stage, "NOPE", True)
    with pytest.raises(ValueError):
        sc.set_vehicle(stage, "ODD_01", True)
    with pytest.raises(ValueError):
        sc.set_vehicle(stage, "AGV_01", "yes")
    assert sc.status(stage)["vehicles"]["AGV_01"]["ready"] is False


def test_manual_port_sets_the_marker_and_rejects_unknown_names(sc, stage):
    sc.set_port(stage, "B_IN", True)
    s = sc.status(stage)
    assert s["ports"]["B_IN"] == {"valid": True, "source": "manual"}
    assert stage.GetPrimAtPath("/World/Fleet/Placements/B_IN").GetAttribute("warehouse:placementValidated").Get() is True
    sc.set_port(stage, "B_IN", False)
    assert sc.status(stage)["ports"]["B_IN"]["valid"] is False
    with pytest.raises(ValueError):
        sc.set_port(stage, "NOPE", True)


def test_flags_are_created_with_the_right_types_when_missing(sc):
    s = Usd.Stage.CreateInMemory()
    prim = s.DefinePrim("/World/Fleet/Vehicles/AMR_01", "Xform")
    prim.CreateAttribute("warehouse:role", Sdf.ValueTypeNames.String, custom=True).Set("carton")
    prim.CreateRelationship("warehouse:robot", custom=True).AddTarget("/World/Fleet/Vehicles/AMR_01/Robot")
    sc.apply(s)
    types = {n: prim.GetAttribute("warehouse:" + n).GetTypeName() for n in ("dispatchReady", "loadedRadius", "commissionSource")}
    assert types == {"dispatchReady": Sdf.ValueTypeNames.Bool, "loadedRadius": Sdf.ValueTypeNames.Double,
                     "commissionSource": Sdf.ValueTypeNames.String}


def stand_in_for_remote_carter(stage):
    """The AMRs' physical rig is a remote Nova Carter payload that pytest cannot fetch: load what resolves and give the chassis the rigid body the preflight looks for."""
    from pxr import UsdPhysics

    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for name in ("AMR_01", "AMR_02", "AMR_03"):
            robot = f"/World/Fleet/Vehicles/{name}/Robot"
            stage.Load(robot)
            UsdPhysics.RigidBodyAPI.Apply(stage.GetPrimAtPath(robot + "/chassis_link"))


def test_real_scene_commissioning_passes_fms_preflight_without_touching_the_file(sc):
    preflight = load("route_preflight_module", ROOT / "warehouse.fms" / "warehouse_fms" / "route_preflight.py")
    digest = hashlib.sha256(SCENE.read_bytes()).hexdigest()
    real = Usd.Stage.OpenMasked(str(SCENE), Usd.StagePopulationMask(["/World/Fleet"]), Usd.Stage.LoadNone)
    real.ExpandPopulationMask()
    root_before = root_text(real)
    with pytest.raises(ValueError, match="docking is not validated"):
        preflight.preflight_route(real, "RetailToPacking", time_code=0.0, map_frame="map")

    stand_in_for_remote_carter(real)
    lines = sc.apply(real)
    assert not [line for line in lines if line.startswith("Skipped")]
    assert sc.plan(real)["vehicles"] == {"AGV_01": 1.94, "AGV_02": 1.94, "AMR_01": 0.8, "AMR_02": 0.8, "AMR_03": 1.4}
    result = preflight.preflight_route(real, "RetailToPacking", time_code=0.0, map_frame="map")
    amrs = [v for v in result["vehicles"] if v["vehicle_id"].startswith("AMR") and v["dispatch_ready"]]
    assert amrs
    assert all(sc.status(real)["ports"][name]["valid"] for name in ("AUTOSTORE_OUT", "PACKING_IN"))

    assert root_text(real) == root_before
    assert hashlib.sha256(SCENE.read_bytes()).hexdigest() == digest
    assert "dispatchReady" in real.GetSessionLayer().ExportToString()

    sc.clear(real)
    with pytest.raises(ValueError, match="docking is not validated"):
        preflight.preflight_route(real, "RetailToPacking", time_code=0.0, map_frame="map")
