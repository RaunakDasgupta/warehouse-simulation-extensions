import importlib.util
import json
import sys
from pathlib import Path

import pytest
from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def spawn():
    name = "load_spawn_module"
    spec = importlib.util.spec_from_file_location(name, ROOT / "warehouse.simulator" / "warehouse_simulator" / "load_spawn.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def stage():
    scene = Usd.Stage.OpenMasked(str(ROOT / "warehouse.simulator" / "Final_Assembly.usd"),
                                 Usd.StagePopulationMask(["/World/Fleet", "/World/Loads", "/World/Stray"]), Usd.Stage.LoadNone)
    scene.ExpandPopulationMask()
    scene.SetEditTarget(scene.GetSessionLayer())
    return scene


def test_port_info_reads_the_authored_role_template_and_placement(spawn, stage):
    source = spawn.port_info(stage, "AUTOSTORE_OUT")
    assert (source.role, source.system, source.template) == ("source_release", "AutoStore", "/World/Fleet/LoadTemplates/OpenCarton")
    assert source.placement == "/World/Fleet/Placements/AUTOSTORE_OUT" and source.placement_validated is False
    delivery = spawn.port_info(stage, "PACKING_IN")
    assert (delivery.role, delivery.template) == ("delivery", None)
    with pytest.raises(ValueError, match="NOWHERE"):
        spawn.port_info(stage, "NOWHERE")


def test_spawn_creates_one_identified_object_at_the_placement_and_repeats_create_nothing(spawn, stage):
    contents = [{"sku": "R-1", "name": "Soap", "qty": 2}]
    path = spawn.spawn_load(stage, "AUTOSTORE_OUT", "CARTON_1001", contents)
    assert path == "/World/Loads/CARTON_1001"
    prim = stage.GetPrimAtPath(path)
    at = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
    placement = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath("/World/Fleet/Placements/AUTOSTORE_OUT")).ExtractTranslation()
    assert Gf.IsClose(at, placement, 1e-6)
    assert prim.GetAttribute("warehouse:loadId").Get() == "CARTON_1001"
    assert prim.GetAttribute("warehouse:port").Get() == "AUTOSTORE_OUT"
    assert prim.GetAttribute("warehouse:templateKind").Get() == "open_carton"
    assert json.loads(prim.GetAttribute("warehouse:contents").Get()) == contents
    assert spawn.spawn_load(stage, "AUTOSTORE_OUT", "CARTON_1001", contents) == path
    assert spawn.scene_loads(stage) == {"CARTON_1001": "AUTOSTORE_OUT"}
    assert len(stage.GetPrimAtPath("/World/Loads").GetChildren()) == 1


def test_spawn_refuses_non_sources_unknown_ports_and_clashing_identities(spawn, stage):
    with pytest.raises(ValueError, match="not an approved source"):
        spawn.spawn_load(stage, "PACKING_IN", "CARTON_1001", [])
    with pytest.raises(ValueError, match="NOWHERE"):
        spawn.spawn_load(stage, "NOWHERE", "CARTON_1001", [])
    with pytest.raises(ValueError, match="load ID"):
        spawn.spawn_load(stage, "AUTOSTORE_OUT", "bad id/../x", [])
    spawn.spawn_load(stage, "AUTOSTORE_OUT", "CARTON_1001", [])
    with pytest.raises(ValueError, match="already exists"):
        spawn.spawn_load(stage, "ASRS_OUT", "CARTON_1001", [])


def test_duplicates_and_nearby_objects_are_detected_from_the_scene(spawn, stage):
    spawn.spawn_load(stage, "AUTOSTORE_OUT", "CARTON_1001", [])
    assert spawn.duplicates(stage) == []
    copy = stage.DefinePrim("/World/Stray", "Xform")
    copy.CreateAttribute("warehouse:loadId", spawn.STRING).Set("CARTON_1001")
    assert spawn.duplicates(stage) == ["CARTON_1001"]
    assert spawn.occupants(stage, "AUTOSTORE_OUT") == ["CARTON_1001"]
    assert spawn.occupants(stage, "ASRS_OUT") == []
