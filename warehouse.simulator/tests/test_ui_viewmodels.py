"""View-models behind the redesigned Simulator, WMS and FMS windows. Plain Python; the Kit widgets are checked by screenshot."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pxr import Usd

ROOT = Path(__file__).parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def fleet_stage():
    stage = Usd.Stage.OpenMasked(str(ROOT / "warehouse.simulator" / "Final_Assembly.usd"), Usd.StagePopulationMask(["/World/Fleet"]), Usd.Stage.LoadNone)
    stage.ExpandPopulationMask()
    return stage


@pytest.fixture(scope="module")
def setup_view():
    return load("ui_setup_view", ROOT / "warehouse.simulator" / "warehouse_simulator" / "setup_view.py")


@pytest.fixture(scope="module")
def wms():
    return load("ui_wms_viewmodel", ROOT / "warehouse.wms" / "warehouse_wms" / "viewmodel.py")


def test_fms_example_movements_come_from_the_authored_legs(fleet_stage):
    load("route_network", ROOT / "warehouse.fms" / "warehouse_fms" / "route_network.py")
    load("fleet_scheduler", ROOT / "warehouse.fms" / "warehouse_fms" / "fleet_scheduler.py")
    console = load("ui_fleet_console", ROOT / "warehouse.fms" / "warehouse_fms" / "fleet_console.py")
    items = console.example_movements(fleet_stage, "/World/Fleet/Missions")
    assert ("Trolley AMR", "SORTING_OUT -> TROLLEY_STAGING", "Sorting to trolley staging. The AMR carries the trolley.") in items
    assert ("Carton AMR", "AUTOSTORE_OUT -> PACKING_IN", "AutoStore to packing. The same carton goes on to shipping.") in items
    assert len(items) == 6 and console.example_movements(None, "/x") == []


def test_setup_cards_and_vehicle_rows_read_the_scene(setup_view, fleet_stage):
    cards = setup_view.template_cards(fleet_stage)
    assert [c[:2] for c in cards] == [("thumb_sku_pallet", "SKU pallet"), ("thumb_open_carton", "Open carton"),
                                      ("thumb_closed_carton", "Closed carton"), ("thumb_carried_trolley", "Carried trolley")]
    assert cards[0][2] == "1.2 × 0.8 × 1.5 m" and "placeholder" in cards[0][3]
    rows = setup_view.vehicle_rows(fleet_stage)
    assert [r[0] for r in rows] == ["AGV_01", "AGV_02", "AMR_01", "AMR_02", "AMR_03"]
    assert rows[0][1:] == ("pallet", "/agv_01", "Not approved")


def order(order_id, channel="retail", step=0, loads=None, **extra):
    return {"id": order_id, "channel": channel, "step": step, "items": [{"id": "p1", "name": "Soap", "qty": 3}], "loads": loads, **extra}


def snapshot(**fields):
    base = dict(orders=[], loads=[], slots=[], stock=[], products={"p1": {"id": "p1", "sku": "SKU_1"}}, errors={}, latest=None)
    return SimpleNamespace(**{**base, **fields})


def test_orders_table_reads_where_each_order_is_in_its_journey(wms):
    carton = {"id": "CARTON_1", "orderId": "A", "state": "in_transit", "missionStatus": "pickup_complete"}
    shipped = {"id": "CARTON_3", "orderId": "C", "state": "at_shipping", "missionStatus": "pickup_complete"}
    snap = snapshot(orders=[order("A", step=1, loads=[{"id": "CARTON_1", "state": "in_transit"}]),
                            order("B", "bulk", loads=[{"id": "PALLET_2", "state": "planned"}]),
                            order("C", step=3, loads=[{"id": "CARTON_3", "state": "at_shipping"}]),
                            order("D", commitment="cancelling"), order("E", commitment="cancelled")],
                    loads=[carton, {"id": "PALLET_2", "orderId": "B", "state": "planned"}, shipped])
    assert wms.order_table(snap) == [("A", "Retail", "Packing", "warn"), ("B", "Bulk", "Queued", "off"), ("C", "Retail", "Ready for dispatch", "ok"),
                                     ("D", "Retail", "Cancelling", "warn"), ("E", "Retail", "Cancelled", "bad")]
    assert wms.counts(snap) == (5, 1, 1)


def test_selected_order_contents_handoff_and_connection(wms):
    snap = snapshot(orders=[order("A", loads=[{"id": "CARTON_1", "state": "placed"}])],
                    loads=[{"id": "CARTON_1", "orderId": "A", "state": "placed"}],
                    slots=[{"port": "AUTOSTORE_OUT", "state": "occupied", "loadId": "CARTON_1"},
                           {"port": "PACKING_IN", "state": "reserved", "loadId": "CARTON_1", "vehicle": "AMR_01"}])
    assert wms.contents_rows(snap, snap.orders[0]) == ([("SKU_1", "Soap", 3)], "3 units allocated to CARTON_1.")
    assert wms.handoff_items(snap, "A") == [("AUTOSTORE_OUT", "Released", "ok"), ("PACKING_IN", "Reserved / empty", "warn")]
    assert wms.connection(snap) == (True, "WMS connected")
    assert wms.connection(snapshot(errors={"orders": "HTTP 503"})) == (False, "WMS unreachable")
    assert wms.connection(None) == (False, "WMS not connected")


def test_import_summary_reports_validation_honestly(wms):
    assert wms.import_summary(None, "") == ("Inventory baseline: not chosen", "Not validated", "off")
    assert wms.import_summary({"rows": [{}] * 4, "issues": []}, "inv.csv") == ("Inventory baseline: inv.csv", "Validated (4 rows)", "ok")
    assert wms.import_summary({"rows": [], "issues": [{"row": 2}]}, "inv.csv")[1:] == ("1 problem rows", "bad")
    assert wms.import_summary({"fatal": "Choose a .csv file."}, "x.txt")[2] == "bad"
