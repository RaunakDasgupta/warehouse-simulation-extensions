"""Missions as the extensions see them. Gate 0 (warehouse.simulator/tools/gate0/storefront_probe.py) runs these three by name and expects
5 passed, so keep the names."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.conftest import API
from tests.test_orders import ADDRESS, add_product, pay
from tests.test_simulation import SIM, order, worker_token  # noqa: F401 (worker_token is an autouse fixture)


def test_mission_insert_failure_rolls_back_order_stock_and_payment_use(client, admin, customer, monkeypatch):
    from app.services import orders as order_service

    product = add_product(client, admin, "R-1", 100, 5)
    ref = pay(client, customer, 100).json()["ref"]
    body = {"shipping": ADDRESS, "paymentRef": ref, "groups": [{"channel": "retail", "items": [{"id": product["id"], "qty": 1}]}]}

    def broken(**_):
        raise RuntimeError("mission insert failed")

    monkeypatch.setattr(order_service, "Mission", broken)
    with pytest.raises(RuntimeError, match="mission insert failed"):
        client.post(f"{API}/orders", headers=customer, json=body)
    assert client.get(f"{API}/orders", headers=customer).json() == []
    assert {p["sku"]: p["stock"] for p in client.get(f"{API}/products").json()}["R-1"] == 5
    monkeypatch.undo()
    client.headers["Authorization"] = "Bearer test-token"  # undo() also removed the worker token
    assert client.post(f"{API}/orders", headers=customer, json=body).status_code == 201  # the payment was not used up


def test_checkout_and_concurrent_claim(client, admin, customer):
    made = order(client, admin, customer)
    pending = client.get(f"{SIM}/status").json()
    assert pending["orderId"] == made["id"] and pending["status"] == "pending" and pending["cartonId"] == made["loads"][0]["id"]
    with ThreadPoolExecutor(5) as pool:
        answers = list(pool.map(lambda _: client.get(f"{SIM}/missions/next"), range(5)))
    claimed = [a.json() for a in answers if a.status_code == 200]
    assert len(claimed) == 1 and sorted(a.status_code for a in answers) == [200, 204, 204, 204, 204]
    assert claimed[0] == {**pending, "status": "mission_claimed"}
    assert client.get(f"{SIM}/missions/{claimed[0]['missionId']}").json() == claimed[0]
    assert client.get(f"{SIM}/loads").json()[0]["missionStatus"] == "mission_claimed"


@pytest.mark.parametrize("status", ["nav2_failed", "mission_failed", "timed_out"])
def test_full_simulator_failure_report(client, admin, customer, status):
    made = order(client, admin, customer)
    mission = client.get(f"{SIM}/missions/next").json()
    report = {"missionId": mission["missionId"], "orderId": made["id"], "cartonId": mission["cartonId"], "vehicle": "AMR_01",
              "origin": "AUTOSTORE_OUT", "destination": "PACKING_IN", "status": status, "progress": 40.0,
              "navigationMode": "ros_nav2", "robotPose": {"x": 1.0, "y": 2.0, "z": 0.0}, "cartonPose": [1.0, 2.0, 0.5],
              "telemetry": {"isaacLive": True}, "updatedAt": "2026-12-11T10:00:00Z", "error": "Nav2 aborted"}
    answer = client.patch(f"{SIM}/missions/{mission['missionId']}", json=report)
    assert answer.status_code == 200
    latest = client.get(f"{SIM}/status").json()
    assert latest == {**report, "runId": None, "epoch": None}  # the WMS view reads vehicle, origin, destination and progress from here
    assert client.patch(f"{SIM}/missions/{mission['missionId']}", json={**report, "status": "carton_ready"}).status_code == 409
    assert client.post(f"{API}/orders/{made['id']}/cancel", headers=customer).json()["commitment"] == "cancelled"  # nothing was picked
