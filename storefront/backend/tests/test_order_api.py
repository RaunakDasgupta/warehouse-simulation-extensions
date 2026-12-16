"""The thin order API (plan WS.1): the warehouse reads orders and reports back; the shop keeps orders, status, cancellation, returns
and sellable stock. Every call is safe to retry."""
from tests.conftest import API
from tests.test_simulation import SIM, order, post, to_shipping, worker_token  # noqa: F401 (autouse: the warehouse token)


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


def test_a_return_outcome_restocks_once_and_shows_in_the_feed(client, admin, customer):
    made = order(client, admin, customer)
    to_shipping(client, made["loads"][0]["id"])
    ret = post(client, "/returns", {"orderId": made["id"], "lines": [{"sku": "R-1", "qty": 1}]}).json()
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


def test_the_order_api_needs_the_warehouse_token(client, admin, customer, monkeypatch):
    made = order(client, admin, customer)
    monkeypatch.delitem(client.headers, "Authorization")
    assert client.post(f"{SIM}/orders/{made['id']}/accept").status_code == 401
