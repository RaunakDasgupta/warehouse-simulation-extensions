"""Orders between the shop and the warehouse ledger (plan WS.3). One order source, chosen by /exts/warehouse.wms/orderSource:

- `storefront`: the shop's thin order API (storefront/backend, plan WS.1), for real use and the live run;
- `scenario`: a local JSON file of timed orders, cancellations and returns that applies the shop's rules itself, for the dry run.

`OrderSync.step(now)` reads what changed into the ledger and delivers the ledger's outbox. `OrderSync.commit(code)` asks the shop first,
so a cancel and a pickup cannot both win. Kit-free; the caller runs it on a worker thread, never the Kit thread.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from .client import ConflictError

CURSOR = "order_cursor"


class StorefrontOrders:
    """The shop's thin order API through a WmsClient-style `request(method, path, body)`."""

    PATHS = {"accept": "/simulation/orders/{}/accept", "commit": "/simulation/orders/{}/commit", "progress": "/simulation/orders/{}/progress",
             "cancelled": "/simulation/orders/{}/cancelled", "return_outcome": "/simulation/returns/{}/outcome"}

    def __init__(self, request: Callable[..., Any]):
        self._request = request

    def changes(self, cursor: str | None, now: float) -> tuple[list[dict], str | None]:
        page = self._request("GET", "/simulation/orders" + (f"?since={quote(cursor)}" if cursor else ""))
        if page is None:
            raise RuntimeError("Storefront API URL is not configured")
        return page["orders"], page["cursor"]

    def demo_order(self, channel: str) -> dict:
        """An order the shop places itself, so a run has a carton (retail) or a pallet (bulk) to move."""
        try:
            return self._request("POST", "/simulation/demo-orders", {"channel": channel})
        except RuntimeError as error:
            if "HTTP 404" in str(error):
                raise RuntimeError("the running shop does not know demo orders yet: restart the shop's backend after a pull") from error
            raise

    def report_run(self, run: str, state: str) -> None:
        self._request("PUT", "/simulation/run", {"runId": run, "state": state})

    @property
    def inventory(self) -> list[dict]:
        """The catalog's stock locations, read when a new ledger needs its bays (Warehouse.step seeds them once)."""
        rows = self._request("GET", "/simulation/stock/locations")
        if rows is None:
            raise RuntimeError("Storefront API URL is not configured")
        return rows

    def tell(self, kind: str, code: str, **body) -> Any:
        if kind == "stock_receipt":
            return self._request("POST", "/simulation/stock/receipts", {"receiptId": code, **body})
        return self._request("POST", self.PATHS[kind].format(quote(code, safe="")), body or None)


class ScenarioOrders:
    """A stand-in shop for runs without the storefront: orders, cancellations and returns from a file, each at a simulation time.
    {"inventory": [{sku, name, channel, systemId, locationId, quantity}], "orders": [{at, code, channel, lines: [{sku, qty}]}],
     "cancellations": [{at, code}], "returns": [{at, order, id, lines}]}. It answers like the shop: accept is refused once cancelled,
    commit while a cancel waits, a cancel once committed; a return waits until its order is ready for dispatch."""

    def __init__(self, scenario: dict | str | Path):
        data = json.loads(Path(scenario).read_text(encoding="utf-8")) if isinstance(scenario, (str, Path)) else scenario
        self.inventory = data.get("inventory", [])
        self._events = sorted([("order", e) for e in data.get("orders", [])] + [("cancel", e) for e in data.get("cancellations", [])]
                              + [("return", e) for e in data.get("returns", [])], key=lambda item: float(item[1].get("at", 0)))
        self.orders: dict[str, dict] = {}
        self.told: list[tuple] = []
        self._changed: set[str] = set()

    def demo_order(self, channel: str) -> dict:
        """One unit of the first item of `channel`, as the shop does it."""
        sku = next((row["sku"] for row in self.inventory if row.get("channel", "retail") == channel), None)
        if sku is None:
            raise ConflictError(f"No {channel} product is in stock.")
        taken = [int(code[4:]) for code in [*self.orders, *(e["code"] for kind, e in self._events if kind == "order")]]
        code = f"ORD_{max(taken, default=1000) + 1}"
        self._events.append(("order", {"at": 0, "code": code, "channel": channel, "lines": [{"sku": sku, "qty": 1}]}))
        return {"code": code}

    def _touch(self, order, **fields):
        order.update(fields, version=order["version"] + 1)
        self._changed.add(order["code"])

    def changes(self, cursor: str | None, now: float) -> tuple[list[dict], str | None]:
        waiting = []
        for kind, event in self._events:
            if float(event.get("at", 0)) > now:
                waiting.append((kind, event))
            elif kind == "order":
                code = event["code"].upper()
                self.orders[code] = {"code": code, "channel": event.get("channel", "retail"), "step": 0, "commitment": "open", "accepted": False,
                                     "deleted": False, "version": 0, "returns": [],
                                     "lines": [{"sku": l["sku"], "name": l.get("name"), "qty": int(l.get("qty", 1))} for l in event["lines"]]}
                self._changed.add(code)
            elif kind == "cancel":
                order = self.orders.get(event["code"].upper())
                if order is None:
                    waiting.append((kind, event))  # not placed yet
                elif order["commitment"] == "open":
                    self._touch(order, commitment="cancelling" if order["accepted"] else "cancelled")
            elif kind == "return":
                order = self.orders.get(event["order"].upper())
                if order is None or order["step"] < 3:
                    waiting.append((kind, event))  # nothing to return before it is ready for dispatch
                else:
                    order["returns"].append({"id": event["id"], "state": "requested", "lines": event["lines"]})
                    self._touch(order)
        self._events = waiting
        rows = [dict(self.orders[c], returns=[dict(r) for r in self.orders[c]["returns"]]) for c in sorted(self._changed)]
        self._changed.clear()
        return rows, str(now)

    def tell(self, kind: str, code: str, **body) -> dict:
        self.told.append((kind, code, body.get("step") or body.get("outcome")))
        if kind == "stock_receipt":
            return {"receiptId": code}
        if kind == "return_outcome":
            for order in self.orders.values():
                for ret in order["returns"]:
                    if ret["id"] == code:
                        if ret["state"] not in ("requested", body["outcome"]):
                            raise ConflictError(f"{code} was already {ret['state']}.")
                        ret["state"] = body["outcome"]
                        self._touch(order)
                        return dict(ret)
            raise RuntimeError(f"No return {code}.")
        order = self.orders.get(code)
        if order is None:
            raise RuntimeError(f"No order {code}.")
        c = order["commitment"]
        if kind == "accept":
            if c in ("cancelling", "cancelled"):
                raise ConflictError(f"{code} is {c}: do not start it.")
            if not order["accepted"]:
                self._touch(order, accepted=True)
        elif kind == "commit":
            if c in ("cancelling", "cancelled") or not order["accepted"]:
                raise ConflictError(f"{code} is {c if order['accepted'] else 'not accepted'}: do not pick it up.")
            if c != "committed":
                self._touch(order, commitment="committed")
        elif kind == "progress":
            if not order["accepted"] or c in ("cancelling", "cancelled"):
                raise ConflictError(f"{code} is not being fulfilled.")
            if body["step"] > order["step"]:
                self._touch(order, step=body["step"])
        elif kind == "cancelled":
            if c not in ("cancelling", "cancelled"):
                raise ConflictError(f"{code} is {c}, not waiting for a cancel.")
            if c != "cancelled":
                self._touch(order, commitment="cancelled")
        return dict(order)


class OrderSync:
    def __init__(self, ledger, source):
        self.ledger, self.source = ledger, source
        self.problems: list[str] = []

    def step(self, now: float = 0.0) -> dict:
        """Read what changed into the ledger, then deliver what the shop must hear. A message the shop refuses is noted in the journey
        and not sent again; one that fails to arrive (network, server) stays queued for the next step."""
        rows, cursor = self.source.changes(self.ledger.get_meta(CURSOR), now)
        for row in rows:
            self.ledger.sync_order(row)
        self.ledger.set_meta(CURSOR, cursor)
        told = 0
        for message in self.ledger.pending():
            body = {k: v for k, v in message.items() if k not in ("id", "kind", "code")}
            try:
                self.source.tell(message["kind"], message["code"], **body)
                told += 1
            except ConflictError as refused:
                self.problems.append(f"{message['kind']} {message['code']}: {refused}")
                self.ledger.note(message["code"], f"shop_refused_{message['kind']}", reason=str(refused)[:200])
            except RuntimeError:
                break  # not delivered: keep it and everything after it in order
            self.ledger.sent(message["id"])
        return {"orders": len(rows), "told": told, "problems": list(self.problems)}

    def commit(self, code: str, now: float = 0.0) -> dict:
        """Before a pickup becomes final: the shop commits the order first. If it refuses (a cancel is waiting), the ledger learns the
        cancel at once and ConflictError tells the caller not to pick it up."""
        try:
            self.source.tell("commit", code)
        except ConflictError:
            self.step(now)
            raise
        return self.ledger.mark_committed(code)


def source_from(kind: str, request: Callable[..., Any] | None = None, scenario: dict | str | Path | None = None):
    """/exts/warehouse.wms/orderSource: storefront (needs the WMS client's request) or scenario (needs /exts/warehouse.wms/scenarioFile)."""
    if kind == "storefront":
        if request is None:
            raise ValueError("The storefront order source needs the storefront API client")
        return StorefrontOrders(request)
    if kind == "scenario":
        if not scenario:
            raise ValueError("Set /exts/warehouse.wms/scenarioFile to the scenario's JSON file")
        return ScenarioOrders(scenario)
    raise ValueError(f"Unknown order source {kind!r}: storefront or scenario")
