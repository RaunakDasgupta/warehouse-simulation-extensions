import importlib
import math
import sys
import types
from pathlib import Path
from types import SimpleNamespace

from pxr import Sdf, Usd

PACKAGE = Path(__file__).resolve().parents[1] / "forklift_nav2"


def state_module():
    package = types.ModuleType("fleet_state_pkg")
    package.__path__ = [str(PACKAGE)]
    sys.modules["fleet_state_pkg"] = package
    return importlib.import_module("fleet_state_pkg.fleet_state")


def stage_with(**attributes):
    stage = Usd.Stage.CreateInMemory()
    record = stage.DefinePrim("/World/Fleet/Vehicles/AMR_01", "Xform")
    for name, value in attributes.items():
        record.CreateAttribute(f"warehouse:{name}", Sdf.ValueTypeNames.Double).Set(value)
    return stage


ROW = SimpleNamespace(name="AMR_01", ready=True)


def test_state_lines_show_measured_and_authored_values_and_never_invent_the_rest():
    module = state_module()
    lines = module.details(stage_with(batteryPercent=87.0, loadedRadius=0.9), ROW, live={"AMR_01"}, pose=(12.34, -5.0))
    assert lines == [
        "Pose: 12.3 m, -5.0 m  |  Controller: scoped controls (Vehicles window)",
        "Battery (authored start): 87 %  |  Loaded radius: 0.90 m",
        "Approved for dispatch: yes  |  Commissioned: yes",
    ]
    bare = module.details(stage_with(), SimpleNamespace(name="AMR_01", ready=False), live=set(), pose=None)
    assert bare == [
        "Pose: not reported  |  Controller: none (no command subscriber)",
        "Battery (authored start): not reported  |  Loaded radius: not measured",
        "Approved for dispatch: no  |  Commissioned: no",
    ]
    nan = module.details(stage_with(batteryPercent=math.nan, loadedRadius=0.0), ROW, live=set())
    assert "not reported" in nan[1] and "not measured" in nan[1]
