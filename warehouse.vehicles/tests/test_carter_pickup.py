import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from pxr import Gf, Usd, UsdGeom


@pytest.fixture
def pickup():
    spec = importlib.util.spec_from_file_location(
        "carter_runtime", Path(__file__).parents[1] / "forklift_nav2" / "runtime.py"
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"carb": Mock()}):
        spec.loader.exec_module(module)
    stage = Usd.Stage.CreateInMemory()
    deck = UsdGeom.Cube.Define(stage, "/Vehicle/Conveyor")
    deck.CreateSizeAttr(1)
    deck.AddTranslateOp().Set(Gf.Vec3d(8, 4, 1))
    UsdGeom.Cube.Define(stage, "/Carton").CreateSizeAttr(0.4)
    sim = SimpleNamespace(
        _stage=stage, _set_world_translate=Mock(),
        _config={"robot_prim": "/Vehicle", "carton_prim": "/Carton", "nav2_goal_pose": [8, 4, 0]},
    )
    return module.VehicleRuntime(sim), sim


def test_confirmed_arrival_places_carton_bottom_on_measured_deck(pickup):
    vehicle, sim = pickup
    with patch.object(vehicle, "sync_carrier_visual", return_value=[8.1, 4, 0]):
        pose, carton = vehicle.load_carton()
    assert pose == [8.1, 4, 0]
    assert carton == pytest.approx([8, 4, 1.7])
    sim._set_world_translate.assert_called_once_with(sim._stage.GetPrimAtPath("/Carton"), carton)


@pytest.mark.parametrize("measured", [None, [-2.8, -194.7, 0]])
def test_nav2_success_without_physical_arrival_does_not_transfer(pickup, measured):
    vehicle, sim = pickup
    with patch.object(vehicle, "sync_carrier_visual", return_value=measured):
        with pytest.raises(RuntimeError, match="simulated chassis"):
            vehicle.load_carton()
    sim._set_world_translate.assert_not_called()
