import sys
import os
import urllib.error
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


carb = SimpleNamespace(log_info=lambda *_: None)
omni = ModuleType("omni")
omni.ext = SimpleNamespace(IExt=object)
sys.modules.setdefault("carb", carb)
sys.modules.setdefault("omni", omni)
sys.modules.setdefault("omni.ext", omni.ext)
sys.path.insert(0, str(Path(__file__).parents[1]))

from warehouse_wms.client import WmsClient
from warehouse_wms.observation import contents, observe, order_step, transport_text


def test_status_and_next_mission_use_wms_endpoints():
    client = WmsClient(lambda: "http://localhost:4000/")
    with patch("warehouse_wms.client._request_json", return_value={"missionId": "m-1"}) as request:
        assert client.status() == {"missionId": "m-1"}
        assert client.next_mission() == {"missionId": "m-1"}
    assert [call.args[:2] for call in request.call_args_list] == [
        ("GET", "http://localhost:4000/simulation/status"),
        ("GET", "http://localhost:4000/simulation/missions/next"),
    ]


def test_empty_api_url_skips_requests():
    client = WmsClient(lambda: "")
    with patch("warehouse_wms.client._request_json") as request:
        assert client.status() is None
    request.assert_not_called()


def test_authenticated_claim_distinguishes_empty_queue_from_api_failure():
    client = WmsClient(lambda: "http://localhost:8001/api/v1")
    response = MagicMock()
    response.__enter__.return_value.status = 204
    with patch.dict(os.environ, {"WAREHOUSE_MISSION_TOKEN": "fixture"}), \
            patch("urllib.request.urlopen", return_value=response) as urlopen:
        assert client.next_mission() is None
        assert urlopen.call_args.args[0].get_header("Authorization") == "Bearer fixture"
        urlopen.side_effect = urllib.error.HTTPError("", 401, "Unauthorized", {}, None)
        with pytest.raises(RuntimeError, match="HTTP 401"):
            client.next_mission()


def test_mission_id_is_escaped_before_building_api_path():
        client = WmsClient(lambda: "http://localhost:4000")
        with patch("warehouse_wms.client._request_json") as request:
            client.mission("order/with space")
        request.assert_called_once_with(
            "GET", "http://localhost:4000/simulation/missions/order%2Fwith%20space", None,
        )


def test_step_seven_calls_use_the_storefront_simulation_routes():
    client = WmsClient(lambda: "http://localhost:4000")
    with patch("warehouse_wms.client._request_json") as request:
        client.discard_load("CARTON_1001", epoch=3)
        client.request_replenishment("S1", 4, "ASRS_OUT", "ASRS", "BIN_1")
        client.request_trolley(["ORD_1"])
        client.accept_transport("TRL_0001", "TROLLEY_STAGING")
        client.decide_return("RET_0001", "uncertain", "seal broken")
    assert [c.args for c in request.call_args_list] == [
        ("POST", "http://localhost:4000/simulation/loads/CARTON_1001/discard", {"epoch": 3}),
        ("POST", "http://localhost:4000/simulation/transports/replenishment",
         {"sku": "S1", "qty": 4, "source": "ASRS_OUT", "systemId": "ASRS", "locationId": "BIN_1"}),
        ("POST", "http://localhost:4000/simulation/transports/trolley", {"orderIds": ["ORD_1"]}),
        ("POST", "http://localhost:4000/simulation/transports/TRL_0001/accept", {"location": "TROLLEY_STAGING"}),
        ("POST", "http://localhost:4000/simulation/returns/RET_0001/decision", {"outcome": "uncertain", "reason": "seal broken"}),
    ]
    with pytest.raises(ValueError):
        client.decide_return("RET_0001", "maybe")


def test_observation_joins_real_order_and_stock_without_claiming():
    order = {"id": "O7", "step": 2, "items": [{"id": "abc", "qty": 2, "name": "Soap"}]}
    stock = [{"sku": "S3", "name": "Soap", "total": 2, "reserved": 2, "available": 0}]
    loads = [{"id": "C7", "orderId": "O7", "state": "planned"}]
    slots = [{"port": "AUTOSTORE_OUT", "state": "empty"}]
    reconciliation = {"ok": True, "issues": []}
    with patch("warehouse_wms.client._request_json", side_effect=[
        [order], [{"id": "abc", "sku": "S3", "stock": 0}],
        {"orderId": "O7", "missionId": 18, "status": "carton_ready", "cartonId": "C7"}, stock, loads, slots, [], [], reconciliation,
    ]) as request:
        snapshot = observe("http://fixture")
    assert [c.args[:2] for c in request.call_args_list] == [
        ("GET", "http://fixture/orders"), ("GET", "http://fixture/products"),
        ("GET", "http://fixture/simulation/status"), ("GET", "http://fixture/simulation/stock"),
        ("GET", "http://fixture/simulation/loads"), ("GET", "http://fixture/simulation/slots"),
        ("GET", "http://fixture/simulation/transports"), ("GET", "http://fixture/simulation/returns"),
        ("GET", "http://fixture/simulation/reconciliation"),
    ]
    assert not snapshot.errors and snapshot.stock == stock and snapshot.loads == loads and snapshot.slots == slots
    assert snapshot.reconciliation == reconciliation
    assert order_step(order) == "Packed"
    assert "S3  |  Soap  |  Qty: 2  |  Available: 0" == contents(snapshot, order)
    assert "C7" in transport_text(snapshot, "O7")
    assert "C7" not in transport_text(snapshot, "O8")


def test_observation_distinguishes_empty_from_failure_by_resource():
    with patch("warehouse_wms.client._request_json", side_effect=[[], [], None, [], [], [], [], [], {"ok": True, "issues": []}]):
        empty = observe("http://fixture")
    assert not empty.errors and not empty.orders
    assert "No mission" in transport_text(empty)
    with patch("warehouse_wms.client._request_json", side_effect=[
        [{"id": "O1", "items": None}], [], RuntimeError("HTTP 401"), {"not": "a list"}, RuntimeError("HTTP 500"), [], [], [],
        {"unexpected": True},
    ]):
        broken = observe("http://fixture")
    assert set(broken.errors) == {"orders", "transport", "stock", "loads", "reconciliation"}
    assert "HTTP 401" in transport_text(broken)
    assert "Invalid stock" in broken.errors["stock"]
    with patch("warehouse_wms.client._request_json") as request:
        assert len(observe("").errors) == 9
    request.assert_not_called()


def test_storefront_read_uses_storefront_not_mission_credential():
    client = WmsClient(lambda: "http://fixture")
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b"[]"
    with patch.dict(os.environ, {"WAREHOUSE_MISSION_TOKEN": "mission", "WAREHOUSE_STOREFRONT_TOKEN": "shop"}), \
            patch("urllib.request.urlopen", return_value=response) as urlopen:
        assert client.storefront_rows("orders") == []
        assert urlopen.call_args.args[0].get_header("Authorization") == "Bearer shop"
