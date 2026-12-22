"""API v1.0 (architecture slides 63, 64, 93 to 95, 104): session, checkouts, order status and cancellations. Every call is safe to retry."""
import pytest

from tests.conftest import API
from tests.test_orders import add_product

SIM = f"{API}/simulation"


@pytest.fixture
def warehouse(client, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "warehouse_mission_token", "test-token")
    headers = {"Authorization": "Bearer test-token"}

    def call(method, path, body=None):
        return client.request(method, f"{SIM}{path}", json=body, headers=headers)
    return call


@pytest.fixture
def shop(client, admin, customer):
    add_product(client, admin, "R-1", 100, 10, "retail")
    add_product(client, admin, "B-1", 900, 5, "bulk")

    def checkout(checkout_id="CHK-1", lines=(("R-1", 2),), **changed):
        session = client.get(f"{API}/session").json()
        body = {"schema_version": 1, "run_id": session["run_id"], "checkout_id": checkout_id, "catalog_revision": session["catalog_revision"],
                "order_type": "RETAIL", "lines": [{"sku_id": sku, "quantity": qty} for sku, qty in lines], **changed}
        return client.post(f"{API}/checkouts", json=body, headers=customer)
    return checkout


def stock(client, sku="R-1"):
    return {p["sku"]: p["stock"] for p in client.get(f"{API}/products").json()}[sku]


def orders(client, customer):
    return client.get(f"{API}/orders", headers=customer).json()


def cancel(client, customer, order_id, cancellation_id="CAN-1", revision=0, run_id=None):
    return client.post(f"{API}/orders/{order_id}/cancel", headers=customer, json={
        "schema_version": 1, "run_id": run_id, "cancellation_id": cancellation_id, "expected_order_revision": revision})


def test_a_checkout_makes_one_order_and_a_retry_returns_the_same_answer(client, customer, shop, warehouse):
    first = shop()
    assert first.status_code == 201
    made = first.json()
    assert made["checkout_id"] == "CHK-1" and made["state"] == "ALLOCATED" and made["revision"] == 0
    assert made["lines"] == [{"sku_id": "R-1", "quantity": 2}] and stock(client) == 8
    again = shop()
    assert again.status_code == 201 and again.json() == made
    assert len(orders(client, customer)) == 1 and stock(client) == 8
    looked_up = client.get(f"{API}/checkouts/CHK-1", headers=customer)
    assert looked_up.status_code == 200 and looked_up.json()["order_id"] == made["order_id"]
    assert [o["code"] for o in warehouse("GET", "/orders").json()["orders"]] == [made["order_id"]]  # the warehouse gets it like any other


def test_the_same_checkout_id_with_another_cart_is_refused(client, shop):
    shop()
    other = shop(lines=(("R-1", 3),))
    assert other.status_code == 409 and other.json()["reason_code"] == "IDEMPOTENCY_CONFLICT" and stock(client) == 8


def test_a_shortage_reserves_nothing_and_stays_the_answer_for_that_checkout(client, admin, customer, shop):
    add_product(client, admin, "R-2", 50, 1, "retail")
    short = shop(lines=(("R-1", 2), ("R-2", 2)))
    assert short.status_code == 409 and short.json()["reason_code"] == "STOCK_SHORT"
    assert short.json()["shortages"] == [{"sku_id": "R-2", "requested": 2, "available": 1}]
    assert stock(client) == 10 and orders(client, customer) == []
    assert shop(lines=(("R-1", 2), ("R-2", 2))).json() == short.json()
    assert client.get(f"{API}/checkouts/CHK-1", headers=customer).json()["reason_code"] == "STOCK_SHORT"
    assert shop("CHK-2").status_code == 201  # a changed cart is a new checkout


@pytest.mark.parametrize("lines", [(), (("R-1", 0),), (("R-1", 1), ("R-1", 2)), (("NOPE", 1),), (("B-1", 1),), (("R-1", 10_001),)])
def test_an_invalid_cart_is_refused(client, customer, shop, lines):
    assert shop(lines=lines).status_code == 422 and orders(client, customer) == []


def test_an_outdated_catalog_or_run_is_refused_and_a_recovering_warehouse_takes_no_new_order(client, admin, customer, shop, warehouse):
    assert shop("CHK-1", catalog_revision="old").json()["reason_code"] == "STALE_CATALOG"
    before = client.get(f"{API}/session").json()
    shop("CHK-2")
    assert client.get(f"{API}/session").json() == before  # selling changes the stock, not the catalog
    assert warehouse("PUT", "/run", {"runId": "RUN-1", "state": "running"}).status_code == 200
    assert client.get(f"{API}/session").json()["run_id"] == "RUN-1"
    assert shop("CHK-3", run_id="RUN-0").json()["reason_code"] == "STALE_RUN"
    warehouse("PUT", "/run", {"runId": "RUN-1", "state": "paused"})
    made = shop("CHK-4")
    assert made.status_code == 201  # paused: accepted, prepared later
    warehouse("PUT", "/run", {"runId": "RUN-1", "state": "recovery_hold"})
    held = shop("CHK-5")
    assert held.status_code == 503 and held.json()["reason_code"] == "RECOVERY_HOLD"
    assert shop("CHK-4").json() == made.json()  # a retry is answered before any check
    warehouse("PUT", "/run", {"runId": "RUN-1", "state": "running"})
    assert shop("CHK-5").status_code == 201  # nothing was decided while the warehouse recovered


def test_the_run_is_only_told_by_the_warehouse(client, warehouse):
    assert client.put(f"{SIM}/run", json={"runId": "X", "state": "running"}).status_code == 401


def test_a_cancellation_is_accepted_then_completed_by_the_warehouse(client, customer, shop, warehouse):
    order_id = shop().json()["order_id"]
    warehouse("POST", f"/orders/{order_id}/accept")
    revision = client.get(f"{API}/orders/{order_id}", headers=customer).json()["revision"]
    stale = cancel(client, customer, order_id, "CAN-0", revision - 1)
    assert stale.status_code == 409 and stale.json()["reason_code"] == "ORDER_REVISION_CONFLICT"
    asked = cancel(client, customer, order_id, revision=revision)
    assert asked.status_code == 202 and asked.json()["state"] == "ACCEPTED" and asked.json()["order_state"] == "CANCEL_PENDING_RETURN"
    assert cancel(client, customer, order_id, revision=revision).json() == asked.json()  # the same request again
    progress = client.get(f"{API}/cancellations/CAN-1", headers=customer).json()
    assert progress["state"] == "RETURNING" and stock(client) == 8
    warehouse("POST", f"/orders/{order_id}/cancelled")
    assert client.get(f"{API}/cancellations/CAN-1", headers=customer).json()["state"] == "COMPLETED" and stock(client) == 10


def test_a_cancellation_after_the_cutoff_is_rejected_with_the_reason(client, customer, shop, warehouse):
    order_id = shop().json()["order_id"]
    for step in ("accept", "commit"):
        warehouse("POST", f"/orders/{order_id}/{step}")
    revision = client.get(f"{API}/orders/{order_id}", headers=customer).json()["revision"]
    late = cancel(client, customer, order_id, revision=revision)
    assert late.status_code == 409 and late.json()["reason_code"] == "CANCELLATION_CUTOFF"
    told = client.get(f"{API}/cancellations/CAN-1", headers=customer).json()
    assert told["state"] == "REJECTED" and told["reason_code"] == "CANCELLATION_CUTOFF"
    assert client.get(f"{API}/orders/{order_id}", headers=customer).json()["state"] == "ALLOCATED"


def test_another_customer_sees_none_of_it(client, customer, other_customer, shop):
    order_id = shop().json()["order_id"]
    for path in ("/checkouts/CHK-1", f"/orders/{order_id}"):
        assert client.get(f"{API}{path}", headers=other_customer).status_code == 404
    assert cancel(client, other_customer, order_id).status_code == 404
