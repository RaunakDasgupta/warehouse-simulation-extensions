import importlib.util
import sys
from pathlib import Path

import pytest
from pxr import Usd

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def view():
    name = "setup_view_module"
    spec = importlib.util.spec_from_file_location(name, ROOT / "warehouse.simulator" / "warehouse_simulator" / "setup_view.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def stage():
    scene = Usd.Stage.OpenMasked(str(ROOT / "warehouse.simulator" / "Final_Assembly.usd"),
                                 Usd.StagePopulationMask(["/World/Fleet"]), Usd.Stage.LoadNone)
    scene.ExpandPopulationMask()
    scene.SetEditTarget(scene.GetSessionLayer())
    return scene


def test_summary_counts_the_real_scene(view, stage):
    assert view.summary(stage) == {"vehicles": 5, "access_points": 10, "load_templates": 4}


def test_access_point_table_shows_role_and_spawn_from_the_authored_data(view, stage):
    rows = dict((name, (role, spawn)) for name, role, spawn in view.access_point_rows(stage))
    assert rows["AUTOSTORE_OUT"] == ("Source release", "Allowed")
    assert rows["PACKING_IN"] == ("Delivery", "Disabled")
    assert rows["PACKING_OUT"] == ("Existing-load handoff", "Disabled")
    assert len(rows) == 10 and [n for n, (_, s) in rows.items() if s == "Allowed"] == ["AUTOSTORE_OUT", "ASRS_OUT", "INBOUND_OUT", "SORTING_OUT"]


def test_point_form_joins_authored_data_with_live_occupancy(view, stage):
    slots = [{"port": "AUTOSTORE_OUT", "state": "occupied", "loadId": "CARTON_1001", "blocked": False}]
    form = view.point_form(stage, "AUTOSTORE_OUT", slots)
    assert form == {"System": "AutoStore", "Role": "Source release", "Occupancy": "Occupied by CARTON_1001",
                    "Placement Xform": "/World/Fleet/Placements/AUTOSTORE_OUT", "Placement validated": "no (provisional)"}
    assert view.point_form(stage, "PACKING_IN", slots)["Occupancy"] == "not reported"
    assert view.point_form(stage, "PACKING_IN", None)["Occupancy"] == "not reported"
    assert view.point_form(stage, "PACKING_IN", [{"port": "PACKING_IN", "state": "reserved", "loadId": "C1", "blocked": True}]
                           )["Occupancy"] == "Reserved for C1 (blocked)"
    assert view.point_form(stage, "PACKING_IN", [{"port": "PACKING_IN", "state": "empty", "blocked": False}])["Occupancy"] == "Empty"


def test_templates_list_the_four_reusable_loads_and_flag_placeholders(view, stage):
    rows = view.template_rows(stage)
    assert [r[0] for r in rows] == ["SkuPallet", "OpenCarton", "ClosedCarton", "CarriedTrolley"]
    assert rows[1] == ("OpenCarton", "open_carton", "carton", "0.6 × 0.4 × 0.4 m", "placeholder geometry")


def test_chips_are_honest_about_unvalidated_placements(view, stage):
    chips = {label: ok for label, ok in view.chips(stage)}
    assert chips == {"Scene bindings valid": True, "Templates resolved": True,
                     "Placement markers validated": False, "Setup ready": False}
    for marker in stage.GetPrimAtPath("/World/Fleet/Placements").GetChildren():
        marker.GetAttribute("warehouse:placementValidated").Set(True)
    assert dict(view.chips(stage))["Setup ready"] is True
    stage.GetPrimAtPath("/World/Fleet/Ports/ASRS_OUT").GetRelationship("warehouse:spawnTemplate").SetTargets(["/World/Missing"])
    assert dict(view.chips(stage))["Templates resolved"] is False


def test_only_carton_sources_offer_a_planned_carton(view, stage):
    loads = [{"id": "CARTON_1002", "state": "placed"}, {"id": "CARTON_1003", "state": "planned"}, {"id": "CARTON_1004", "state": "planned"}]
    assert view.next_planned_load(stage, "AUTOSTORE_OUT", loads)["id"] == "CARTON_1003"
    assert view.next_planned_load(stage, "ASRS_OUT", loads) is None  # pallet source: no pallet loads exist yet
    assert view.next_planned_load(stage, "PACKING_IN", loads) is None  # not a source
    assert view.next_planned_load(stage, "AUTOSTORE_OUT", []) is None


def test_slot_sync_payload_uses_authored_roles_and_systems(view, stage):
    payload = view.ports_payload(stage)
    assert {"port": "SHIPPING_IN", "role": "delivery", "system": "Shipping"} in payload and len(payload) == 10
