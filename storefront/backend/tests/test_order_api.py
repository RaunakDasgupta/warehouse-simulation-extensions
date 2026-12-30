"""The thin order API (plan WS.1): the warehouse reads orders and reports back; the shop keeps orders, status, cancellation, returns
and sellable stock. Every call is safe to retry."""
import pytest

from tests.conftest import API
from tests.test_orders import ADDRESS, add_product, pay

SIM = f"{API}/simulation"


@pytest.fixture(autouse=True)
def worker_token(client, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "warehouse_mission_token", "test-token")
    monkeypatch.setitem(client.headers, "Authorization", "Bearer test-token")


def order(client, admin, customer, sku="R-1", channel="retail", price=100):
    add_product(client, admin, sku, price, 10, channel)
    ref = pay(client, customer, price).json()["ref"]
    groups = [{"channel": channel, "items": [{"id": sku.lower(), "qty": 1}]}]
    return client.post(f"{API}/orders", headers=customer, json={"shipping": ADDRESS, "paymentRef": ref, "groups": groups}).json()[0]


def post(client, path, body=None):
    return client.post(f"{SIM}{path}", json=body or {})


def dispatched(client, code):
    """What the warehouse reports for an order it took, picked up and brought to its handoff port."""
    for path, body in (("accept", None), ("commit", None), ("progress", {"step": 3})):
        assert post(client, f"/orders/{code}/{path}", body).status_code == 200


def feed(client, since=None):
    return client.get(f"{SIM}/orders", params={"since": since} if since else None).json()


def stock(client, sku="R-1"):
    return {p["sku"]: p["stock"] for p in client.get(f"{API}/products").json()}[sku]


def test_the_feed_lists_new_and_changed_orders_with_their_lines(client, admin, customer):
    made = order(client, admin, customer)
    page = feed(client)
    [row] = page["orders"]
    assert row["code"] == made["id"] and row["channel"] == "retail" and row["commitment"] == "open" and not row["accepted"]
    assert row["lines"] == [{"sku": "R-1", "name": "Item R-1", "qty": 1}] and row["returns"] == [] and row["version"] == 0
    assert feed(client, page["cursor"])["orders"] == [] or feed(client, page["cursor"])["orders"][0]["version"] == 0  # overlap re-reads
    post(client, f"/orders/{made['id']}/accept")
    changed = feed(client, page["cursor"])["orders"]
    assert [(r["code"], r["accepted"], r["version"]) for r in changed] == [(made["id"], True, 1)]


def test_accept_and_commit_are_retry_safe_and_commit_needs_accept(client, admin, customer):
    made = order(client, admin, customer)
    code = made["id"]
    assert post(client, f"/orders/{code}/commit").status_code == 409  # not accepted yet
    assert post(client, f"/orders/{code}/accept").status_code == 200
    assert post(client, f"/orders/{code}/accept").status_code == 200
    first = post(client, f"/orders/{code}/commit")
    assert first.status_code == 200 and first.json()["commitment"] == "committed"
    assert post(client, f"/orders/{code}/commit").json()["commitment"] == "committed"
    assert client.post(f"{API}/orders/{code}/cancel", headers=customer).status_code == 409  # the warehouse has it


def test_an_order_the_warehouse_has_not_accepted_is_cancelled_at_once(client, admin, customer):
    made = order(client, admin, customer)
    code = made["id"]
    assert stock(client) == 9
    assert client.post(f"{API}/orders/{code}/cancel", headers=customer).json()["commitment"] == "cancelled"
    assert stock(client) == 10
    assert post(client, f"/orders/{code}/accept").status_code == 409  # cancel won the race


def test_a_cancel_after_accept_waits_for_the_warehouse_then_restocks_once(client, admin, customer):
    made = order(client, admin, customer)
    code = made["id"]
    post(client, f"/orders/{code}/accept")
    assert client.post(f"{API}/orders/{code}/cancel", headers=customer).json()["commitment"] == "cancelling"
    assert stock(client) == 9
    assert post(client, f"/orders/{code}/commit").status_code == 409  # cancel won the race
    assert post(client, f"/orders/{code}/cancelled").json()["commitment"] == "cancelled"
    assert post(client, f"/orders/{code}/cancelled").json()["commitment"] == "cancelled"
    assert stock(client) == 10  # restocked once


def test_cancelled_confirmation_needs_a_cancelling_order(client, admin, customer):
    made = order(client, admin, customer)
    post(client, f"/orders/{made['id']}/accept")
    assert post(client, f"/orders/{made['id']}/cancelled").status_code == 409


def test_progress_only_goes_up(client, admin, customer):
    made = order(client, admin, customer)
    code = made["id"]
    assert post(client, f"/orders/{code}/progress", {"step": 1}).status_code == 409  # not accepted
    post(client, f"/orders/{code}/accept")
    assert post(client, f"/orders/{code}/progress", {"step": 2}).json()["step"] == 2
    assert post(client, f"/orders/{code}/progress", {"step": 1}).json()["step"] == 2  # a late retry does not go back
    assert post(client, f"/orders/{code}/progress", {"step": 4}).status_code == 422
    assert client.get(f"{API}/orders", headers=customer).json()[0]["step"] == 2


def test_a_customer_returns_only_what_was_dispatched_and_ordered(client, admin, customer, other_customer):
    made = order(client, admin, customer)
    returns = f"{API}/orders/{made['id']}/returns"
    assert client.post(returns, headers=customer, json={"lines": [{"sku": "R-1", "qty": 1}]}).status_code == 409  # not dispatched
    dispatched(client, made["id"])
    assert client.post(returns, headers=other_customer, json={"lines": [{"sku": "R-1", "qty": 1}]}).status_code == 404
    assert client.post(returns, headers=customer, json={"lines": [{"sku": "R-1", "qty": 2}]}).status_code == 409
    assert client.post(returns, headers=customer, json={"lines": [{"sku": "NOPE", "qty": 1}]}).status_code == 409
    ret = client.post(returns, headers=customer, json={"lines": [{"sku": "R-1", "qty": 1}]})
    assert ret.status_code == 201 and ret.json()["state"] == "requested"
    assert client.post(returns, headers=customer, json={"lines": [{"sku": "R-1", "qty": 1}]}).status_code == 409  # all returned


def test_an_uncertain_return_goes_to_quarantine(client, admin, customer):
    made = order(client, admin, customer)
    dispatched(client, made["id"])
    ret = client.post(f"{API}/orders/{made['id']}/returns", headers=customer, json={"lines": [{"sku": "R-1", "qty": 1}]}).json()
    assert post(client, f"/returns/{ret['id']}/outcome", {"outcome": "uncertain"}).json()["state"] == "uncertain"
    assert stock(client) == 9  # not sellable: quarantined


def test_a_return_outcome_restocks_once_and_shows_in_the_feed(client, admin, customer):
    made = order(client, admin, customer)
    dispatched(client, made["id"])
    ret = client.post(f"{API}/orders/{made['id']}/returns", headers=customer, json={"lines": [{"sku": "R-1", "qty": 1}]}).json()
    assert feed(client)["orders"][0]["returns"] == [{"id": ret["id"], "state": "requested", "lines": [{"sku": "r-1", "qty": 1}]}]
    before = stock(client)
    assert post(client, f"/returns/{ret['id']}/outcome", {"outcome": "accepted"}).json()["state"] == "accepted"
    assert post(client, f"/returns/{ret['id']}/outcome", {"outcome": "accepted"}).json()["state"] == "accepted"
    assert stock(client) == before + 1
    assert post(client, f"/returns/{ret['id']}/outcome", {"outcome": "rejected"}).status_code == 409


def test_a_stock_receipt_adds_sellable_units_once(client, admin, customer):
    order(client, admin, customer)
    body = {"receiptId": "TR_0001", "sku": "R-1", "qty": 5}
    assert post(client, "/stock/receipts", body).status_code == 200
    assert post(client, "/stock/receipts", body).status_code == 200
    assert stock(client) == 9 + 5
    assert post(client, "/stock/receipts", {"receiptId": "TR_0002", "sku": "NOPE", "qty": 1}).status_code == 404


def test_stock_locations_give_a_new_warehouse_ledger_its_bays(client, admin):
    row = {"sku": "B-9", "name": "Pallet item", "category": "Bulk", "price": 50, "stock": 0, "channel": "bulk",
           "locations": [{"systemId": "ASRS", "locationId": "ASRS_A1", "quantity": 30},
                         {"systemId": "INBOUND", "locationId": "IN_1", "quantity": 4, "status": "HOLD"}]}
    assert client.post(f"{API}/products/import", headers=admin, json={"rows": [row]}).status_code == 200
    add_product(client, admin, "R-9", 10, 7)
    rows = client.get(f"{SIM}/stock/locations").json()
    assert {(r["sku"], r["channel"], r["systemId"], r["locationId"], r["quantity"], r["status"]) for r in rows} >= {
        ("B-9", "bulk", "ASRS", "ASRS_A1", 30, "AVAILABLE"), ("B-9", "bulk", "INBOUND", "IN_1", 4, "HOLD")}
    assert [r["quantity"] for r in rows if r["sku"] == "R-9"] == [7] and all(r["name"] for r in rows)


def test_the_order_api_needs_the_warehouse_token(client, admin, customer, monkeypatch):
    made = order(client, admin, customer)
    monkeypatch.delitem(client.headers, "Authorization")
    assert client.post(f"{SIM}/orders/{made['id']}/accept").status_code == 401
    assert client.get(f"{SIM}/stock/locations").status_code == 401


def test_the_warehouse_can_ask_for_a_demo_order_of_each_kind(client, admin):
    # owner, 2026-12-30: when a run starts, one AMR and one AGV have a task each, without anybody placing orders
    add_product(client, admin, "R-1", 100, 3, "retail")
    add_product(client, admin, "R-2", 100, 9, "retail")
    add_product(client, admin, "B-1", 900, 5, "bulk")
    carton, pallet = (post(client, "/demo-orders", {"channel": c}).json() for c in ("retail", "bulk"))
    assert (carton["channel"], carton["lines"][0]["sku"], carton["lines"][0]["qty"]) == ("retail", "R-2", 1)  # the best stocked
    assert (pallet["channel"], pallet["lines"][0]["sku"]) == ("bulk", "B-1") and stock(client, "R-2") == 8 and stock(client, "B-1") == 4
    assert {o["code"] for o in feed(client)["orders"]} == {carton["code"], pallet["code"]}
    assert post(client, "/demo-orders", {"channel": "retail"}).json()["code"] == carton["code"]  # a retry: the warehouse has not taken it yet
    post(client, f"/orders/{carton['code']}/accept")
    assert post(client, "/demo-orders", {"channel": "retail"}).json()["code"] != carton["code"]
    dispatched(client, pallet["code"])  # and it goes its way like any other order


def test_a_demo_order_needs_stock_a_known_kind_and_the_token(client, admin):
    assert post(client, "/demo-orders", {"channel": "bulk"}).status_code == 409
    assert post(client, "/demo-orders", {"channel": "gold"}).status_code == 422
    client.headers["Authorization"] = "Bearer wrong"
    assert post(client, "/demo-orders", {"channel": "retail"}).status_code == 401
