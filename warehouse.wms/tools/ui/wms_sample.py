"""SAMPLE data and a stand-in WMS owner for the Simulator window harness (no storefront is attached). The real window layer draws it."""
from pathlib import Path
from types import SimpleNamespace

from warehouse_wms import window
from warehouse_wms.observation import Snapshot


def sample():
    orders = [{"id": "ORD_1001", "channel": "retail", "step": 1, "date": "2026-12-07", "total": 570.0,
               "items": [{"id": "p1", "name": "Detergent 1 kg", "qty": 3}, {"id": "p2", "name": "Shampoo 500 ml", "qty": 2}], "loads": [{"id": "CARTON_1001", "state": "in_transit"}]},
              {"id": "ORD_1002", "channel": "bulk", "step": 0, "date": "2026-12-07", "total": 4000.0, "items": [{"id": "p1", "name": "Detergent 1 kg", "qty": 10}], "loads": [{"id": "PALLET_1002", "state": "planned"}]},
              {"id": "ORD_1003", "channel": "retail", "step": 3, "date": "2026-12-06", "total": 120.0, "items": [{"id": "p2", "name": "Shampoo 500 ml", "qty": 1}], "loads": [{"id": "CARTON_1003", "state": "at_shipping"}]}]
    snap = Snapshot(orders=orders, products={"p1": {"id": "p1", "sku": "SKU_101", "name": "Detergent 1 kg", "price": 190, "stock": 57}, "p2": {"id": "p2", "sku": "SKU_102", "name": "Shampoo 500 ml", "price": 120, "stock": 38}})
    snap.latest = {"orderId": "ORD_1001", "missionId": 4, "cartonId": "CARTON_1001", "status": "nav2_arrived", "origin": "AUTOSTORE_OUT", "destination": "PACKING_IN", "vehicle": "AMR_01", "progress": 90}
    snap.stock = [{"sku": "SKU_101", "name": "Detergent 1 kg", "total": 60, "reserved": 3, "available": 57, "quarantined": 0},
                  {"sku": "SKU_102", "name": "Shampoo 500 ml", "total": 40, "reserved": 2, "available": 38, "quarantined": 1}]
    snap.loads = [{"id": "CARTON_1001", "orderId": "ORD_1001", "state": "in_transit", "missionStatus": "nav2_arrived", "contents": [{"sku": "SKU_101", "name": "Detergent 1 kg", "qty": 3}, {"sku": "SKU_102", "name": "Shampoo 500 ml", "qty": 2}]},
                  {"id": "PALLET_1002", "orderId": "ORD_1002", "state": "planned"}, {"id": "CARTON_1003", "orderId": "ORD_1003", "state": "at_shipping", "missionStatus": "pickup_complete"}]
    snap.slots = [{"port": "AUTOSTORE_OUT", "state": "occupied", "loadId": "CARTON_1001"}, {"port": "PACKING_IN", "state": "reserved", "loadId": "CARTON_1001", "vehicle": "AMR_01"}]
    snap.transports = [{"id": "RPL_0001", "kind": "replenishment", "state": "requested", "source": "ASRS_OUT", "destination": "STINGRAY_IN", "sku": "SKU_101", "qty": 4}]
    snap.returns = [{"id": "RET_0001", "orderId": "ORD_1003", "state": "requested", "lines": [{"sku": "SKU_102", "qty": 1}]}]
    snap.reconciliation = {"ok": True, "issues": []}
    return snap


def owner():
    ext = SimpleNamespace(_snapshot=sample(), _selected="ORD_1001", _view="Orders", _message="Storefront responded at 12:00:00", _csv_path="C:/data/inventory.csv",
                          _import_result={"rows": [{}] * 12, "issues": []}, _show_carton=False, _history=False)
    ext._csv_name = lambda: Path(ext._csv_path).name
    for name in ("_toggle_csv", "_validate_import", "_toggle_history", "_refresh", "_set_csv", "_decide", "_select_load", "_toggle_carton"):
        setattr(ext, name, lambda *a, **k: None)

    def redraw():
        ext._body.rebuild()
        window.refresh_chrome(ext)

    def tab(name):
        ext._view = name
        redraw()

    ext._tab, ext._select_index = tab, lambda i: None
    ext._build = lambda: window.content(ext)

    def build_page():
        window.build_page(ext)
        redraw()

    ext.build_page = build_page
    ext.show = tab
    return ext
