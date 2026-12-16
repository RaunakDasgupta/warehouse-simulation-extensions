"""The /simulation ledger the Isaac Sim extensions drive: the acceptance pack's cases, one request at a time."""
import pytest

from tests.conftest import API
from tests.test_orders import ADDRESS, add_product, pay

SIM = f"{API}/simulation"
PORTS = [{"port": "AUTOSTORE_OUT", "role": "source_release", "system": "AutoStore"},
         {"port": "PACKING_IN", "role": "delivery", "system": "Packing"},
         {"port": "SHIPPING_IN", "role": "delivery", "system": "Shipping"}]


@pytest.fixture(autouse=True)
def worker_token(client, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "warehouse_mission_token", "test-token")
    monkeypatch.setitem(client.headers, "Authorization", "Bearer test-token")


def order(client, admin, customer, sku="R-1", channel="retail", price=100):
    add_product(client, admin, sku, price, 10, channel)
    ref = pay(client, customer, price).json()["ref"]
    groups = [{"channel": channel, "items": [{"id": sku.lower(), "qty": 1}]}]
    made = client.post(f"{API}/orders", headers=customer, json={"shipping": ADDRESS, "paymentRef": ref, "groups": groups}).json()
    return made[0]


def post(client, path, body=None):
    return client.post(f"{SIM}{path}", json=body or {})


def to_shipping(client, load):
    client.post(f"{SIM}/slots/sync", json={"ports": PORTS})
    steps = [("AUTOSTORE_OUT", "reserve", None), ("AUTOSTORE_OUT", "spawn", None), ("SHIPPING_IN", "reserve", "carter_1"),
             ("AUTOSTORE_OUT", "departure", "carter_1"), ("SHIPPING_IN", "placement", "carter_1")]
    for port, action, vehicle in steps:
        r = post(client, f"/slots/{port}/{action}", {"loadId": load, "vehicle": vehicle})
        assert r.status_code == 200, (port, action, r.json())
    return post(client, f"/loads/{load}/receipt", {"location": "SHIPPING_IN"})


def test_checkout_plans_a_load_and_a_mission_that_the_worker_claims_and_ships(client, admin, customer):
    made = order(client, admin, customer)
    load = made["loads"][0]["id"]
    assert made["commitment"] == "open" and load == f"CARTON_{made['id'][4:]}"
    mission = client.get(f"{SIM}/missions/next").json()
    assert mission["orderId"] == made["id"] and mission["status"] == "mission_claimed"
    assert client.get(f"{SIM}/missions/next").status_code == 204
    for status in ("carton_ready", "nav2_arrived", "pickup_complete"):
        r = client.patch(f"{SIM}/missions/{mission['missionId']}", json={"status": status})
        assert r.status_code == 200 and r.json()["status"] == status
    assert client.patch(f"{SIM}/missions/{mission['missionId']}", json={"status": "pickup_complete"}).status_code == 200  # retry
    first = to_shipping(client, load)
    assert first.status_code == 200 and first.json()["state"] == "at_shipping"
    assert post(client, f"/slots/SHIPPING_IN/placement", {"loadId": load}).status_code == 200  # a retried step is accepted again
    assert post(client, f"/loads/{load}/receipt", {"location": "SHIPPING_IN"}).json() == first.json()
    assert [e["event"] for e in client.get(f"{SIM}/journeys/{load}").json()].count("load_at_shipping") == 1
    shipped = client.get(f"{API}/orders", headers=admin).json()[0]
    assert shipped["step"] == 3 and shipped["commitment"] == "committed"
    assert client.get(f"{SIM}/reconciliation").json()["ok"]


def test_cancel_before_the_warehouse_starts_puts_the_stock_back(client, admin, customer, other_customer):
    made = order(client, admin, customer)
    assert client.post(f"{API}/orders/{made['id']}/cancel", headers=other_customer).status_code == 404
    r = client.post(f"{API}/orders/{made['id']}/cancel", headers=customer)
    assert r.status_code == 200 and r.json()["commitment"] == "cancelled"
    assert client.post(f"{API}/orders/{made['id']}/cancel", headers=customer).json()["commitment"] == "cancelled"
    assert {p["sku"]: p["stock"] for p in client.get(f"{API}/products").json()}["R-1"] == 10
    assert client.get(f"{SIM}/missions/next").status_code == 204
    assert client.get(f"{SIM}/reconciliation").json()["ok"]


def test_cancel_after_a_claim_waits_for_the_discard_and_blocks_the_pickup(client, admin, customer):
    made = order(client, admin, customer)
    mission = client.get(f"{SIM}/missions/next").json()
    assert client.post(f"{API}/orders/{made['id']}/cancel", headers=customer).json()["commitment"] == "cancelling"
    assert client.patch(f"{SIM}/missions/{mission['missionId']}", json={"status": "pickup_complete"}).status_code == 409
    assert post(client, f"/loads/{made['loads'][0]['id']}/discard").json()["state"] == "cancelled"
    assert client.get(f"{API}/orders", headers=customer).json()[0]["commitment"] == "cancelled"
    assert client.get(f"{SIM}/stock").json()[0]["available"] == 10


def test_after_pickup_or_receipt_an_order_cannot_be_cancelled(client, admin, customer):
    made = order(client, admin, customer)
    mission = client.get(f"{SIM}/missions/next").json()
    client.patch(f"{SIM}/missions/{mission['missionId']}", json={"status": "pickup_complete"})
    assert client.post(f"{API}/orders/{made['id']}/cancel", headers=customer).status_code == 409
    bulk = order(client, admin, customer, "B-1", "bulk", 1000)
    assert post(client, f"/loads/{bulk['loads'][0]['id']}/receipt", {"location": "OUTBOUND_PALLET"}).status_code == 200
    assert client.post(f"{API}/orders/{bulk['id']}/cancel", headers=customer).status_code == 409


def test_trolley_is_all_or_none_and_abort_reopens(client, admin, customer):
    keep = order(client, admin, customer)
    gone = order(client, admin, customer, "R-2")
    client.post(f"{API}/orders/{gone['id']}/cancel", headers=customer)
    assert post(client, "/transports/trolley", {"orderIds": [keep["id"], gone["id"]]}).status_code == 409
    assert client.get(f"{API}/orders", headers=customer).json()[1]["commitment"] == "open"
    trolley = post(client, "/transports/trolley", {"orderIds": [keep["id"]]})
    assert trolley.status_code == 201
    assert client.post(f"{API}/orders/{keep['id']}/cancel", headers=customer).status_code == 409
    assert post(client, f"/transports/{trolley.json()['id']}/abort").json()["state"] == "aborted"
    assert post(client, f"/transports/{trolley.json()['id']}/accept", {"location": "X"}).status_code == 409


def test_replenishment_holds_stock_until_accepted_or_aborted(client, admin):
    product = add_product(client, admin, "R-1", 100, 0)
    from app.db.session import SessionLocal
    from app.models.product import Product, StockLocation
    with SessionLocal() as db:
        db.add(StockLocation(product_id=product["id"], system_id="ASRS", location_id="A1", quantity=8, uom="EA", status="AVAILABLE"))
        db.get(Product, product["id"]).stock = 8
        db.commit()
    tr = post(client, "/transports/replenishment", {"sku": "R-1", "qty": 3, "source": "ASRS_OUT", "systemId": "ASRS", "locationId": "A1"})
    assert tr.status_code == 201
    row = client.get(f"{SIM}/stock").json()[0]
    assert (row["available"], row["inTransit"], row["total"]) == (5, 3, 8)
    assert post(client, f"/transports/{tr.json()['id']}/accept", {"location": "STINGRAY_1"}).status_code == 200
    assert post(client, f"/transports/{tr.json()['id']}/abort").status_code == 409
    assert client.get(f"{SIM}/stock").json()[0]["available"] == 8
    assert client.get(f"{SIM}/reconciliation").json()["ok"]


def test_returns_are_capped_and_uncertain_goes_to_quarantine(client, admin, customer):
    made = order(client, admin, customer)
    assert post(client, "/returns", {"orderId": made["id"], "lines": [{"sku": "R-1", "qty": 1}]}).status_code == 409  # not shipped
    client.get(f"{SIM}/missions/next")
    to_shipping(client, made["loads"][0]["id"])
    assert post(client, "/returns", {"orderId": made["id"], "lines": [{"sku": "R-1", "qty": 2}]}).status_code == 409
    assert post(client, "/returns", {"orderId": made["id"], "lines": [{"sku": "NOPE", "qty": 1}]}).status_code == 409
    ret = post(client, "/returns", {"orderId": made["id"], "lines": [{"sku": "R-1", "qty": 1}]})
    assert ret.status_code == 201
    assert post(client, f"/returns/{ret.json()['id']}/decision", {"outcome": "uncertain"}).status_code == 200
    assert post(client, f"/returns/{ret.json()['id']}/decision", {"outcome": "accepted"}).status_code == 409
    row = client.get(f"{SIM}/stock").json()[0]
    assert (row["available"], row["quarantined"]) == (9, 1)


def test_one_port_holds_one_load(client, admin, customer):
    a, b = order(client, admin, customer), order(client, admin, customer, "R-2")
    client.post(f"{SIM}/slots/sync", json={"ports": PORTS})
    assert post(client, "/slots/SHIPPING_IN/reserve", {"loadId": a["loads"][0]["id"]}).status_code == 200
    assert post(client, "/slots/SHIPPING_IN/reserve", {"loadId": b["loads"][0]["id"]}).status_code == 409
    assert post(client, "/slots/SHIPPING_IN/reserve", {"loadId": "CARTON_9999"}).status_code == 404


def test_runs_fence_stale_epochs_and_gate_claims(client, admin, customer):
    order(client, admin, customer)
    assert client.get(f"{SIM}/runs/current").status_code == 204
    run = post(client, "/runs", {"manifestSha256": "m", "sceneSha256": "s"}).json()
    assert run["state"] == "ready" and post(client, "/runs", {"manifestSha256": "m", "sceneSha256": "s"}).status_code == 409
    assert client.get(f"{SIM}/missions/next").status_code == 204  # not running yet
    assert post(client, "/runs/current/start").json()["state"] == "running"
    mission = client.get(f"{SIM}/missions/next").json()
    assert mission["runId"] == run["runId"]
    stale = client.patch(f"{SIM}/missions/{mission['missionId']}", json={"status": "carton_ready", "epoch": run["epoch"] - 1})
    assert stale.status_code == 409
    effect = {"key": "spawn:1", "missionId": mission["missionId"], "kind": "spawn", "epoch": run["epoch"]}
    assert post(client, "/runs/current/effects", effect).json() == post(client, "/runs/current/effects", effect).json()
    assert post(client, "/runs/current/effects/spawn:1/verify", {"observed": True}).json()["observed"] is True
    assert post(client, "/runs/current/stop").json()["state"] == "stopped"
    assert post(client, "/runs", {"manifestSha256": "m", "sceneSha256": "s"}).json()["epoch"] == run["epoch"] + 1


def test_route_revisions_activate_only_when_validated_and_idle(client):
    network = {"nodes": [{"id": "a"}], "edges": []}
    rev = post(client, "/routes/revisions", {"network": network, "networkHash": "h1"}).json()
    assert rev["number"] == 1 and rev["status"] == "draft"
    idle = {"clearance": {"heldResources": [], "activeJobs": 0}}
    assert post(client, "/routes/revisions/1/activate", idle).status_code == 409  # not validated
    assert post(client, "/routes/revisions/1/validation", {"networkHash": "other", "passed": True}).status_code == 409
    post(client, "/routes/revisions/1/validation", {"networkHash": "h1", "passed": True})
    assert post(client, "/routes/revisions/1/activate", {"clearance": {"heldResources": ["E1"], "activeJobs": 0}}).status_code == 409
    assert post(client, "/routes/revisions/1/activate", idle).json()["status"] == "active"
    assert client.get(f"{SIM}/routes/active").json()["networkHash"] == "h1"
    listed = client.get(f"{SIM}/routes/revisions").json()[0]
    assert "network" not in listed and (listed["nodes"], listed["edges"]) == (1, 0)  # the FMS and Setup tabs show the counts


def test_demo_seed_places_orders(client, admin, customer):
    add_product(client, admin, "R-1", 100, 10)
    made = post(client, "/demo/seed", {"retail": 2, "bulk": 1, "replenishments": 1}).json()
    assert len(made["orders"]) == 2 and made["skipped"]  # no bulk product, no ASRS stock


def test_demo_seed_gives_the_forklifts_a_pallet_from_each_source_without_inventing_stock(client, admin, customer):
    row = {"sku": "B-1", "name": "Soap", "price": 100, "category": "Soap", "channel": "bulk", "stock": 50,
           "locations": [{"systemId": "AUTOSTORE", "locationId": "AS_BIN_B", "quantity": 50}]}
    assert client.post(f"{API}/products/import", headers=admin, json={"rows": [row]}).status_code < 300
    made = post(client, "/demo/seed", {"retail": 0, "bulk": 0, "replenishments": 2}).json()
    assert not made["skipped"]
    runs = client.get(f"{SIM}/transports").json()
    assert sorted(t["source"] for t in runs) == ["ASRS_OUT", "INBOUND_OUT"] and sorted(t["id"] for t in runs) == sorted(made["transports"])
    for t in runs:
        assert post(client, f"/transports/{t['id']}/abort").status_code == 200
    assert client.get(f"{API}/products").json()[0]["stock"] == 50 and client.get(f"{SIM}/reconciliation").json()["ok"]


def test_dispatch_after_the_receipt_frees_the_port_for_the_next_carton(client, admin, customer):
    first, second = order(client, admin, customer)["loads"][0]["id"], order(client, admin, customer, "R-2")["loads"][0]["id"]
    to_shipping(client, first)
    assert post(client, "/slots/SHIPPING_IN/reserve", {"loadId": second}).status_code == 409
    for _ in range(2):  # a retry is accepted
        assert post(client, "/slots/SHIPPING_IN/departure", {"loadId": first, "vehicle": "DISPATCH"}).json()["state"] == "empty"
    assert to_shipping(client, second).json()["state"] == "at_shipping"
    assert {l["id"]: l["state"] for l in client.get(f"{SIM}/loads").json()}[first] == "at_shipping"  # still delivered, never back in transit
    assert client.get(f"{SIM}/reconciliation").json()["ok"]


def test_simulation_needs_the_worker_token_and_is_off_without_one(client, monkeypatch):
    from app.core.config import get_settings
    assert client.get(f"{SIM}/slots", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get(f"{SIM}/slots").status_code == 200
    monkeypatch.setattr(get_settings(), "warehouse_mission_token", "")
    assert client.get(f"{SIM}/slots").status_code == 503
