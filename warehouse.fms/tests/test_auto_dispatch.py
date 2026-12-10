import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("auto_dispatch_under_test", Path(__file__).resolve().parents[1] / "warehouse_fms" / "auto_dispatch.py")
auto = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = auto  # a dataclass looks its module up here
spec.loader.exec_module(auto)


def slot(port, state="empty", load=None, **extra):
    return {"port": port, "state": state, "loadId": load, **extra}


def load(code, state, location=None, order="ORD_1001"):
    return {"id": code, "orderId": order, "state": state, "location": location}


def kinds(actions):
    return [(a.kind, a.load, a.route or a.port) for a in actions]


def test_a_planned_load_is_created_only_where_its_source_is_free():
    loads = [load("CARTON_1001", "planned"), load("CARTON_1002", "planned", order="ORD_1002"), load("PALLET_1003", "planned", order="ORD_1003")]
    free = [slot("AUTOSTORE_OUT"), slot("ASRS_OUT")]
    assert kinds(auto.plan_actions(loads, free, set(), 0, {})) == [("spawn", "CARTON_1001", "AUTOSTORE_OUT"), ("spawn", "PALLET_1003", "ASRS_OUT")]
    held = [slot("AUTOSTORE_OUT", "occupied", "CARTON_0999"), slot("ASRS_OUT", "empty", blocked=True)]
    assert auto.plan_actions(loads, held, set(), 0, {}) == []


def test_a_load_at_a_source_gets_its_journey_leg_once_and_not_while_busy():
    loads = [load("CARTON_1001", "placed", "AUTOSTORE_OUT"), load("PALLET_1002", "placed", "ASRS_OUT")]
    slots = [slot("AUTOSTORE_OUT", "occupied", "CARTON_1001"), slot("ASRS_OUT", "occupied", "PALLET_1002")]
    assert kinds(auto.plan_actions(loads, slots, set(), 0, {})) == [("dispatch", "CARTON_1001", "RetailToPacking"), ("dispatch", "PALLET_1002", "BulkToOutbound")]
    assert kinds(auto.plan_actions(loads, slots, {"CARTON_1001"}, 0, {})) == [("dispatch", "PALLET_1002", "BulkToOutbound")]
    assert auto.plan_actions(loads, [slot("AUTOSTORE_OUT"), slot("ASRS_OUT")], set(), 0, {}) == []  # the ledger must show the load in the slot


def test_packing_is_emulated_for_a_set_time_then_the_carton_goes_on_to_shipping():
    loads, slots = [load("CARTON_1001", "placed", "PACKING_IN")], [slot("PACKING_IN", "occupied", "CARTON_1001")]
    assert kinds(auto.plan_actions(loads, slots, set(), 10.0, {})) == [("pack_start", "CARTON_1001", "PACKING_IN")]
    assert auto.plan_actions(loads, slots, set(), 12.0, {"CARTON_1001": 10.0}) == []
    assert kinds(auto.plan_actions(loads, slots, set(), 10.0 + auto.PACK_SECONDS, {"CARTON_1001": 10.0})) == [("pack_done", "CARTON_1001", "PACKING_IN")]
    packed = [load("CARTON_1001", "placed", "PACKING_OUT")]
    assert kinds(auto.plan_actions(packed, [slot("PACKING_OUT", "occupied", "CARTON_1001")], set(), 0, {})) == [("dispatch", "CARTON_1001", "RetailToShipping")]


def test_a_load_that_reached_its_dispatch_slot_is_receipted_for_its_kind():
    loads = [load("CARTON_1001", "placed", "SHIPPING_IN"), load("PALLET_1002", "placed", "OUTBOUND_PALLET")]
    slots = [slot("SHIPPING_IN", "occupied", "CARTON_1001"), slot("OUTBOUND_PALLET", "occupied", "PALLET_1002")]
    assert kinds(auto.plan_actions(loads, slots, set(), 0, {})) == [("receipt", "CARTON_1001", "SHIPPING_IN"), ("receipt", "PALLET_1002", "OUTBOUND_PALLET")]
    assert auto.plan_actions([load("CARTON_1001", "at_shipping", "SHIPPING_IN")], slots, set(), 0, {}) == []


def test_requested_replenishment_and_trolley_runs_get_their_route():
    transports = [{"id": "RPL_0001", "kind": "replenishment", "state": "requested", "source": "ASRS_OUT"},
                  {"id": "RPL_0002", "kind": "replenishment", "state": "requested", "source": "INBOUND_OUT"},
                  {"id": "TRL_0003", "kind": "trolley", "state": "requested", "source": "SORTING_OUT"},
                  {"id": "RPL_0004", "kind": "replenishment", "state": "accepted", "source": "ASRS_OUT"}]
    assert kinds(auto.plan_actions([], [], {"RPL_0002"}, 0, {}, transports)) == [("dispatch_transport", "RPL_0001", "AsrsToStingray"), ("dispatch_transport", "TRL_0003", "TrolleyToStaging")]
