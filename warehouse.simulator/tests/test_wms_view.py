import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def view():
    name = "wms_viewmodel"
    spec = importlib.util.spec_from_file_location(name, ROOT / "warehouse.wms" / "warehouse_wms" / "viewmodel.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def order(order_id="ORD_1001", channel="retail", step=0, loads=None):
    return {"id": order_id, "channel": channel, "step": step, "items": [], **({"loads": loads} if loads else {})}


def load(status, state="planned", order_id="ORD_1001"):
    return {"id": "CARTON_1001", "orderId": order_id, "state": state, "missionStatus": status}


def states(steps):
    return [(label, state) for label, state in steps]


def test_retail_stepper_follows_the_reported_mission_and_order_step(view):
    labels = ["Order accepted", "Carton ready", "To packing", "Packing complete", "Ready for dispatch"]
    fresh = view.fulfillment_steps(order(), load("pending"))
    assert states(fresh) == list(zip(labels, ["done", "current", "pending", "pending", "pending"]))
    ready = view.fulfillment_steps(order(), load("carton_ready"))
    assert [s for _, s in ready] == ["done", "done", "current", "pending", "pending"]
    picked = view.fulfillment_steps(order(step=1), load("pickup_complete"))
    assert [s for _, s in picked] == ["done", "done", "done", "current", "pending"]
    shipped = view.fulfillment_steps(order(step=3), load("pickup_complete", "at_shipping"))
    assert [s for _, s in shipped] == ["done"] * 5


def test_ready_for_dispatch_is_never_shown_before_the_load_reaches_shipping(view):
    early = view.fulfillment_steps(order(step=3), load("pickup_complete", "planned"))
    assert early[-1][0] == "Ready for dispatch" and early[-1][1] != "done"


def test_orders_without_a_load_use_three_steps(view):
    steps = view.fulfillment_steps(order(channel="bulk", step=2), None)
    assert states(steps) == [("Order accepted", "done"), ("Packing complete", "done"), ("Ready for dispatch", "current")]


def test_stock_rows_balance_and_report_errors(view):
    snapshot = SimpleNamespace(stock=[{"sku": "S1", "name": "Soap", "total": 10, "reserved": 3, "available": 7, "quarantined": 2}], errors={})
    assert view.stock_rows(snapshot) == [("S1", "Soap", 10, 3, 7, 2)]
    assert view.stock_message(snapshot) == "Across all locations; includes allocated loads."
    failed = SimpleNamespace(stock=[], errors={"stock": "HTTP 503"})
    assert view.stock_rows(failed) == [] and "HTTP 503" in view.stock_message(failed)


def test_cancellation_is_never_shown_as_finished_before_the_load_is_discarded(view):
    waiting = {**order(), "commitment": "cancelling"}
    steps = view.fulfillment_steps(waiting, load("mission_claimed", "placed"))
    assert states(steps) == [("Order accepted", "done"), ("Cancellation requested", "done"),
                             ("Load discarded", "current"), ("Stock released", "pending")]
    assert view.order_status(waiting) == "Cancelling: waiting for the warehouse"
    finished = {**order(), "commitment": "cancelled"}
    assert [s for _, s in view.fulfillment_steps(finished, load("mission_failed", "cancelled"))] == ["done"] * 4
    assert view.order_status(finished) == "Cancelled"


def test_a_pallet_has_its_own_steps(view):
    pallet = {"id": "PALLET_1002", "orderId": "ORD_1002", "state": "placed"}
    steps = view.fulfillment_steps(order("ORD_1002", "bulk"), pallet)
    assert states(steps) == [("Order accepted", "done"), ("Pallet at source", "done"),
                             ("Pallet at outbound", "current"), ("Ready for dispatch", "pending")]


def test_movements_returns_and_reconciliation_are_spelled_out(view):
    snapshot = SimpleNamespace(
        transports=[{"id": "RPL_0001", "kind": "replenishment", "state": "requested", "source": "ASRS_OUT",
                     "destination": "STINGRAY_IN", "sku": "S1", "qty": 4},
                    {"id": "TRL_0002", "kind": "trolley", "state": "accepted", "source": "SORTING_OUT",
                     "destination": "TROLLEY_STAGING", "qty": 2, "orderIds": ["ORD_1", "ORD_2"]}],
        returns=[{"id": "RET_0001", "orderId": "ORD_1", "state": "uncertain", "lines": [{"sku": "S1", "qty": 2}]},
                 {"id": "RET_0002", "orderId": "ORD_1", "state": "requested", "lines": [{"sku": "S1", "qty": 1}]}],
        reconciliation={"ok": False, "issues": [{"kind": "stock_mismatch", "subject": "S1", "detail": "x"}]}, errors={})
    assert view.movement_rows(snapshot) == [
        ("RPL_0001", "Replenishment", "requested", "ASRS_OUT → STINGRAY_IN: 4 × S1"),
        ("TRL_0002", "Trolley", "accepted", "SORTING_OUT → TROLLEY_STAGING: ORD_1, ORD_2")]
    assert view.return_rows(snapshot) == [("RET_0001", "ORD_1", "Quarantined (uncertain)", "2 × S1"),
                                          ("RET_0002", "ORD_1", "Awaiting the warehouse's decision", "1 × S1")]
    assert view.reconciliation_text(snapshot) == (False, "Inventory does not reconcile: S1 (stock_mismatch)")
    assert view.reconciliation_text(SimpleNamespace(reconciliation={"ok": True, "issues": []}, errors={})) == (True, "Inventory reconciles")
    assert view.reconciliation_text(SimpleNamespace(errors={"reconciliation": "HTTP 503"}))[0] is False


def test_order_rows_show_type_and_a_status_that_respects_loads(view):
    snapshot = SimpleNamespace(
        orders=[order("ORD_1001", step=3, loads=[{"id": "CARTON_1001", "state": "planned"}]), order("ORD_1002", "bulk", 3)],
        loads=[load("pickup_complete", "planned")], errors={})
    assert view.order_rows(snapshot) == [("ORD_1001", "Retail", "Packed"), ("ORD_1002", "Bulk", "Ready for dispatch")]


def test_load_card_prefers_the_matching_mission_and_never_invents_fields(view):
    snapshot = SimpleNamespace(
        orders=[order()], loads=[load("carton_ready")],
        latest={"orderId": "ORD_1001", "cartonId": "CARTON_1001", "status": "carton_ready", "vehicle": "AMR_CT_01",
                "origin": "AUTOSTORE_OUT", "destination": "PACKING_IN"},
        errors={})
    card = view.load_card(snapshot, "ORD_1001")
    assert card == {"Load": "CARTON_1001", "State": "planned", "Mission status": "carton_ready", "Origin": "AUTOSTORE_OUT",
                    "Destination": "PACKING_IN", "Vehicle": "AMR_CT_01"}
    other = SimpleNamespace(orders=[order()], loads=[load("pending")], latest={"orderId": "ORD_9"}, errors={})
    assert view.load_card(other, "ORD_1001") == {"Load": "CARTON_1001", "State": "planned", "Mission status": "pending",
                                                 "Origin": "not reported", "Destination": "not reported", "Vehicle": "not reported"}
    assert view.load_card(other, "ORD_7") is None


def test_transport_rows_list_every_load(view):
    snapshot = SimpleNamespace(loads=[load("carton_ready"), {**load("pending"), "id": "CARTON_1002", "orderId": "ORD_1002"}], errors={})
    assert view.transport_rows(snapshot) == [("CARTON_1001", "ORD_1001", "planned", "carton_ready"),
                                             ("CARTON_1002", "ORD_1002", "planned", "pending")]


def slot(port, state, load=None, vehicle=None, blocked=False):
    return {"port": port, "state": state, "loadId": load, "vehicle": vehicle, "blocked": blocked}


def test_handoff_rows_show_only_the_slots_this_load_owns(view):
    snapshot = SimpleNamespace(
        loads=[{**load("carton_ready", "placed"), "location": "AUTOSTORE_OUT"}],
        slots=[slot("AUTOSTORE_OUT", "occupied", "CARTON_1001"), slot("PACKING_IN", "reserved", "CARTON_1001", "AMR_CT_01"),
               slot("ASRS_OUT", "occupied", "CARTON_9"), slot("SHIPPING_IN", "empty")], errors={})
    assert view.handoff_rows(snapshot, "ORD_1001") == [("AUTOSTORE_OUT", "Occupied"), ("PACKING_IN", "Reserved / empty")]
    assert view.handoff_note(snapshot, "ORD_1001") == "PACKING_IN stays empty until AMR_CT_01 delivers CARTON_1001."
    assert view.handoff_rows(snapshot, "ORD_7") == [] and view.handoff_note(snapshot, "ORD_7") is None


def test_handoff_marks_blocked_and_unknown_slots(view):
    snapshot = SimpleNamespace(loads=[load("pending")], errors={}, slots=[
        slot("PACKING_OUT", "occupied", "CARTON_1001", blocked=True), slot("PACKING_IN", "unknown", "CARTON_1001")])
    assert view.handoff_rows(snapshot, "ORD_1001") == [("PACKING_OUT", "Occupied (blocked)"), ("PACKING_IN", "Unknown: reconcile")]


def test_integrity_line_checks_the_ledger_for_duplicates(view):
    clean = SimpleNamespace(loads=[load("pending")], errors={}, slots=[
        slot("A", "occupied", "CARTON_1001"), slot("B", "reserved", "CARTON_1001", "AMR_CT_01")])  # source held + destination reserved
    assert view.integrity(clean) == (True, "No duplicate loads")
    doubled = SimpleNamespace(loads=[load("pending")], errors={},
                              slots=[slot("A", "occupied", "CARTON_1001"), slot("B", "occupied", "CARTON_1001")])
    assert view.integrity(doubled) == (False, "Duplicate loads in the ledger: CARTON_1001")
    broken = SimpleNamespace(loads=[], slots=[], errors={"slots": "HTTP 503"})
    assert view.integrity(broken) == (False, "Cannot check duplicates: slots unavailable (HTTP 503)")
