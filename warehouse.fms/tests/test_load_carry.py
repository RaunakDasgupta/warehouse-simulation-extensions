import importlib.util
import sys
from pathlib import Path

from pxr import Gf, Usd, UsdGeom

spec = importlib.util.spec_from_file_location("load_carry_under_test", Path(__file__).resolve().parents[1] / "warehouse_fms" / "load_carry.py")
carry = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = carry
spec.loader.exec_module(carry)


def scene():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(stage, "/World/Loads")
    load = UsdGeom.Xform.Define(stage, "/World/Loads/CARTON_1")
    UsdGeom.Xformable(load).AddTransformOp().Set(Gf.Matrix4d().SetTranslate(Gf.Vec3d(1, 2, 0.5)))
    marker = UsdGeom.Xform.Define(stage, "/World/Fleet/Placements/PACKING_IN")
    UsdGeom.Xformable(marker).AddTranslateOp().Set(Gf.Vec3d(30, -4, 0.1))
    return stage


def test_a_carried_load_follows_the_vehicle_in_x_y_and_keeps_its_height():
    stage = scene()
    assert carry.near(stage, "CARTON_1", (1.2, 2.1), 0.5) and not carry.near(stage, "CARTON_1", (9, 9), 0.5)
    assert carry.carry(stage, "CARTON_1", (10.0, -3.0))
    assert carry.position(stage, "CARTON_1") == (10.0, -3.0, 0.5)


def test_a_load_is_set_down_on_the_placement_marker_and_unknown_loads_are_left_alone():
    stage = scene()
    assert carry.snap_to(stage, "CARTON_1", "/World/Fleet/Placements/PACKING_IN")
    assert carry.position(stage, "CARTON_1") == (30.0, -4.0, 0.1)
    assert not carry.carry(stage, "CARTON_9", (0, 0)) and not carry.snap_to(stage, "CARTON_1", "/World/Nowhere")
    assert carry.position(stage, "CARTON_9") is None
