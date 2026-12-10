"""Acceptance pack runner (Step 8). Run with the backend venv's python:

    C:\\storefront\\backend\\venv\\Scripts\\python.exe -B run_pack.py --output DIR [--baseline FILE]

Builds a disposable UTF-8 PostgreSQL database, serves the real storefront API over loopback HTTP, and executes what can honestly be
executed without live vehicles: race/retry/cancellation cases with real concurrent requests, 100 ledger-level transport legs, and the
latency thresholds. Every case records its order/load/transport ids, and the inventory reconciliation plus a slot-ownership check run
after each one. The report states per criterion whether it is evidenced, measured only at API level, or not run. It never marks a
criterion met without attached evidence and never claims owner sign-off.
"""
import argparse
import hashlib
import json
import os
import platform
import secrets
import socket
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
import uvicorn
from dotenv import dotenv_values
from psycopg import sql
from sqlalchemy.engine import make_url

HERE = Path(__file__).resolve().parent
EXTS = HERE.parents[2]
BACKEND = Path(r"C:\storefront\backend")
API = "/api/v1"
ADDRESS = {"fullName": "Pat Lee", "phone": "98765 43210", "line1": "12 MG Road", "line2": "", "city": "Pune", "state": "Maharashtra", "pin": "411001"}
CARD = {"number": "4242 4242 4242 4242", "name": "Pat", "expiry": "12/39", "cvc": "123"}
PORTS = [{"port": "AUTOSTORE_OUT", "role": "source_release", "system": "AutoStore"}, {"port": "PACKING_IN", "role": "delivery", "system": "Packing"},
         {"port": "SHIPPING_IN", "role": "delivery", "system": "Shipping"}]
LEGS_TARGET = 100


@contextmanager
def scratch_database(report):
    for key in list(os.environ):
        if key.upper().startswith("PG"):
            del os.environ[key]
    url = make_url(os.environ.get("DATABASE_URL") or dotenv_values(BACKEND / ".env", interpolate=False)["DATABASE_URL"])
    assert url.host in {"localhost", "127.0.0.1"} and url.username and url.password
    local = dict(host="127.0.0.1", port=url.port or 5432, user=url.username, password=url.password, connect_timeout=5)
    name = "acceptance_" + uuid.uuid4().hex[:12]
    with psycopg.connect(**local, dbname="postgres", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0").format(sql.Identifier(name)))
        try:
            with psycopg.connect(**local, dbname=name) as check:
                report["postgres_version"] = check.execute("SELECT version()").fetchone()[0]
                report["scratch_encoding"] = check.execute("SHOW server_encoding").fetchone()[0]
            yield url.set(drivername="postgresql+psycopg", host="127.0.0.1", database=name).render_as_string(hide_password=False)
        finally:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
            report["database_removed"] = not admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone()


class Client:
    def __init__(self, base, headers=None, timings=None):
        self.http = httpx.Client(base_url=base, trust_env=False, timeout=30, headers=headers or {})
        self.timings = timings if timings is not None else {}

    def call(self, label, method, path, expect=None, **kwargs):
        start = time.perf_counter()
        response = self.http.request(method, API + path, **kwargs)
        self.timings.setdefault(label, []).append((time.perf_counter() - start) * 1000)
        if expect is not None and response.status_code not in ([expect] if isinstance(expect, int) else expect):
            raise AssertionError(f"{method} {path} -> {response.status_code} {response.text[:200]}")
        return response


class World:
    def __init__(self, base, worker, timings):
        self.base, self.timings = base, timings
        self.admin = Client(base, timings=timings)
        self.customer = Client(base, timings=timings)
        self.other = Client(base, timings=timings)
        self.worker = Client(base, {"Authorization": f"Bearer {worker}"}, timings)
        self.skus = {}

    def login(self, db):
        from app.core.security import hash_password
        from app.models import Employee, User
        with db() as session:
            session.add(Employee(name="Admin", email="admin@acceptance.test", employee_id="EMP-1", password_hash=hash_password("admin-password")))
            session.add(User(name="Pat Lee", email="pat@acceptance.test", password_hash=hash_password("pat-password")))
            session.add(User(name="Sam Roy", email="sam@acceptance.test", password_hash=hash_password("sam-password")))
            session.commit()
        token = self.admin.call("login", "POST", "/admin/auth/login", 200, json={"identity": "EMP-1", "password": "admin-password"}).json()["token"]
        self.admin.http.headers["Authorization"] = f"Bearer {token}"
        for who, email, password in ((self.customer, "pat@acceptance.test", "pat-password"), (self.other, "sam@acceptance.test", "sam-password")):
            token = who.call("login", "POST", "/auth/login", 200, json={"email": email, "password": password}).json()["token"]
            who.http.headers["Authorization"] = f"Bearer {token}"

    def product(self, sku, price, stock, channel="retail", name=None):
        body = {"sku": sku, "name": name or f"Item {sku}", "category": "Snacks", "price": price, "stock": stock, "channel": channel}
        made = self.admin.call("product", "POST", "/products", 201, json=body).json()
        self.skus[sku] = (made["id"], price)
        return made

    def pay(self, amount, client=None):
        return (client or self.customer).call("payment", "POST", "/payments", (200, 201), json={"amount": amount, "currency": "INR", "card": CARD}).json()["ref"]

    def checkout(self, items, channel="retail", ref=None, shipping=None, client=None, expect=(200, 201)):
        total = sum(self.skus[s][1] * q for s, q in items)
        ref = ref or self.pay(total, client)
        groups = [{"channel": channel, "items": [{"id": self.skus[s][0], "qty": q} for s, q in items]}]
        return (client or self.customer).call("checkout", "POST", "/orders", expect, json={
            "shipping": shipping or ADDRESS, "paymentRef": ref, "groups": groups, "customer": {"name": "x", "email": "x@x.com"}}), ref

    def order(self, items=(("R-1", 1),), channel="retail"):
        response, _ = self.checkout(list(items), channel)
        return response.json()[0]

    def sim(self, label, method, path, expect=None, **kw):
        return self.worker.call(label, method, "/simulation" + path, expect, **kw)

    def claim(self, order):
        """Claim missions until this order's comes up; any earlier leftover is failed so it cannot block the queue."""
        for _ in range(20):
            got = self.sim("claim", "GET", "/missions/next", (200, 204))
            if got.status_code == 204:
                raise AssertionError(f"no mission for {order['id']}")
            mission = got.json()
            if mission["orderId"] == order["id"]:
                return mission
            self.sim("claim", "PATCH", f"/missions/{mission['missionId']}", 200, json={"status": "mission_failed"})
        raise AssertionError("mission queue did not reach the order")

    def pick_up(self, mission, last="pickup_complete"):
        for status in ("carton_ready", "nav2_arrived", "pickup_complete"):
            self.sim("mission", "PATCH", f"/missions/{mission['missionId']}", 200, json={"status": status})
            if status == last:
                break

    def to_shipping(self, load, vehicle="AMR_01"):
        """Move the load through the slot ledger so it is placed at SHIPPING_IN (the receipt requires it once slots exist)."""
        for port, action, body in (("AUTOSTORE_OUT", "reserve", {}), ("AUTOSTORE_OUT", "spawn", {}), ("SHIPPING_IN", "reserve", {"vehicle": vehicle}),
                                   ("AUTOSTORE_OUT", "departure", {"vehicle": vehicle}), ("SHIPPING_IN", "placement", {"vehicle": vehicle})):
            self.sim("leg", "POST", f"/slots/{port}/{action}", 200, json={"loadId": load, **body})

    def free_shipping(self, load):
        self.sim("leg", "POST", "/slots/SHIPPING_IN/departure", 200, json={"loadId": load, "vehicle": "DISPATCH"})

    def ship(self, order):
        mission = self.claim(order)
        self.pick_up(mission)
        load = order["loads"][0]["id"]
        self.to_shipping(load)
        self.sim("receipt", "POST", f"/loads/{load}/receipt", 200, json={"location": "SHIPPING_IN"})
        self.free_shipping(load)
        return mission

    def stock(self, sku):
        return next(r for r in self.sim("stock", "GET", "/stock", 200).json() if r["sku"] == sku)

    def orders(self):
        return {o["id"]: o for o in self.admin.call("orders", "GET", "/orders", 200).json()}


def race(*jobs):
    """Run the calls at the same moment on separate connections; returns their responses in order."""
    barrier = threading.Barrier(len(jobs))

    def go(job):
        barrier.wait()
        return job()

    with ThreadPoolExecutor(len(jobs)) as pool:
        return [f.result() for f in [pool.submit(go, job) for job in jobs]]


def seed_locations(db, sku, *places):
    from sqlalchemy import select
    from app.models.product import Product, StockLocation
    with db() as session:
        product = session.scalar(select(Product).where(Product.sku == sku))
        product.locations = [StockLocation(system_id=s, location_id=l, quantity=q) for s, l, q in places]
        product.stock = sum(q for _, _, q in places)
        session.commit()


def exactly_one(statuses, winner=(200, 201)):
    wins = [s for s in statuses if s in winner]
    assert len(wins) == 1 and all(s == 409 for s in statuses if s not in winner), f"expected one winner and 409s, got {statuses}"


# ---- cases: each returns a dict of the ids it touched; any failure raises -------------------------------------------------

def case_replay_identical(w):
    first, ref = w.checkout([("R-1", 2)])
    again, _ = w.checkout([("R-1", 2)], ref=ref, expect=200)
    assert first.status_code == 201 and again.json() == first.json()
    return {"orders": [o["id"] for o in first.json()]}


def case_replay_changed(w, what):
    first, ref = w.checkout([("R-1", 1)])
    if what == "qty":
        changed, _ = w.checkout([("R-1", 2)], ref=ref, expect=409)
    else:
        changed, _ = w.checkout([("R-1", 1)], ref=ref, shipping={**ADDRESS, "city": "Mumbai"}, expect=409)
    return {"orders": [o["id"] for o in first.json()]}


def case_concurrent_checkout_one_order(w):
    ref = w.pay(10)
    results = race(*[lambda: w.checkout([("R-1", 1)], ref=ref, expect=(200, 201, 409))[0] for _ in range(4)])
    made = {o["id"] for r in results if r.status_code in (200, 201) for o in r.json()}
    assert len(made) == 1, made
    return {"orders": sorted(made), "statuses": [r.status_code for r in results]}


def case_cancel_immediate(w):
    order = w.order()
    done = w.customer.call("cancel", "POST", f"/orders/{order['id']}/cancel", 200).json()
    assert done["commitment"] == "cancelled"
    assert w.customer.call("cancel", "POST", f"/orders/{order['id']}/cancel", 200).json()["commitment"] == "cancelled"
    return {"orders": [order["id"]], "loads": [order["loads"][0]["id"]]}


def case_cancel_foreign(w):
    order = w.order()
    w.other.call("cancel", "POST", f"/orders/{order['id']}/cancel", 404)
    w.customer.call("cancel", "POST", f"/orders/{order['id']}/cancel", 200)
    return {"orders": [order["id"]]}


def case_cancel_after_claim_then_discard(w):
    order = w.order()
    mission = w.claim(order)
    assert w.customer.call("cancel", "POST", f"/orders/{order['id']}/cancel", 200).json()["commitment"] == "cancelling"
    load = order["loads"][0]["id"]
    w.sim("discard", "POST", f"/loads/{load}/discard", 200, json={})
    assert w.orders()[order["id"]]["commitment"] == "cancelled"
    return {"orders": [order["id"]], "loads": [load], "missions": [mission["missionId"]]}


def case_cancel_after_pickup_refused(w):
    order = w.order()
    w.pick_up(w.claim(order))
    w.customer.call("cancel", "POST", f"/orders/{order['id']}/cancel", 409)
    return {"orders": [order["id"]]}


def case_bulk_pallet_cancel_refused_after_receipt(w):
    order = w.order((("B-1", 1),), "bulk")
    pallet = order["loads"][0]["id"]
    w.sim("receipt", "POST", f"/loads/{pallet}/receipt", 200, json={"location": "OUTBOUND_PALLET"})
    w.customer.call("cancel", "POST", f"/orders/{order['id']}/cancel", 409)
    return {"orders": [order["id"]], "loads": [pallet]}


def case_race_cancel_vs_pickup(w):
    order = w.order()
    mission = w.claim(order)
    w.pick_up(mission, last="nav2_arrived")
    cancel, pickup = race(
        lambda: w.customer.call("race", "POST", f"/orders/{order['id']}/cancel", (200, 409)),
        lambda: w.sim("race", "PATCH", f"/missions/{mission['missionId']}", (200, 409), json={"status": "pickup_complete"}))
    exactly_one([cancel.status_code, pickup.status_code])
    load = order["loads"][0]["id"]
    if cancel.status_code == 200:
        w.sim("discard", "POST", f"/loads/{load}/discard", 200, json={})
        assert w.orders()[order["id"]]["commitment"] == "cancelled"
    else:
        w.to_shipping(load)
        w.sim("receipt", "POST", f"/loads/{load}/receipt", 200, json={"location": "SHIPPING_IN"})
        w.free_shipping(load)
        assert w.orders()[order["id"]]["commitment"] == "committed"
    return {"orders": [order["id"]], "loads": [load], "winner": "cancel" if cancel.status_code == 200 else "pickup"}


def case_race_cancel_vs_trolley(w):
    order = w.order()
    cancel, trolley = race(
        lambda: w.customer.call("race", "POST", f"/orders/{order['id']}/cancel", (200, 409)),
        lambda: w.sim("race", "POST", "/transports/trolley", (201, 409), json={"orderIds": [order["id"]]}))
    exactly_one([cancel.status_code, trolley.status_code], winner=(200, 201))
    final = w.orders()[order["id"]]["commitment"]
    assert final in ("cancelled", "committed"), final
    return {"orders": [order["id"]], "winner": "cancel" if cancel.status_code == 200 else "trolley", "final": final}


def case_trolley_all_or_nothing(w):
    keep, gone = w.order(), w.order()
    w.customer.call("cancel", "POST", f"/orders/{gone['id']}/cancel", 200)
    w.sim("trolley", "POST", "/transports/trolley", 409, json={"orderIds": [keep["id"], gone["id"]]})
    assert w.orders()[keep["id"]]["commitment"] == "open"
    w.customer.call("cancel", "POST", f"/orders/{keep['id']}/cancel", 200)
    return {"orders": [keep["id"], gone["id"]]}


def case_replenishment_accept_vs_abort(w, db):
    seed_locations(db, "R-1", ("ASRS", f"BIN_{uuid.uuid4().hex[:6]}", 500))
    from sqlalchemy import select
    from app.models.product import StockLocation
    with db() as session:
        loc = session.scalars(select(StockLocation).where(StockLocation.system_id == "ASRS")).first().location_id
    before = w.stock("R-1")["available"]
    made = w.sim("replenish", "POST", "/transports/replenishment", 201, json={"sku": "R-1", "qty": 3, "source": "ASRS_OUT", "systemId": "ASRS", "locationId": loc}).json()
    code = made["id"]
    accept, abort = race(
        lambda: w.sim("race", "POST", f"/transports/{code}/accept", (200, 409), json={"location": "STINGRAY_IN"}),
        lambda: w.sim("race", "POST", f"/transports/{code}/abort", (200, 409), json={}))
    exactly_one([accept.status_code, abort.status_code], winner=(200,))
    assert w.stock("R-1")["available"] == before, (w.stock("R-1"), before)  # held out of stock, then back: accepted at Stingray or returned to source
    return {"transports": [code], "winner": "accept" if accept.status_code == 200 else "abort"}


def case_duplicate_receipt_concurrent(w):
    order = w.order()
    w.pick_up(w.claim(order))
    load = order["loads"][0]["id"]
    w.to_shipping(load)
    results = race(*[lambda: w.sim("race", "POST", f"/loads/{load}/receipt", 200, json={"location": "SHIPPING_IN"}) for _ in range(3)])
    w.free_shipping(load)
    assert len({json.dumps(r.json(), sort_keys=True) for r in results}) == 1
    events = [e["event"] for e in w.sim("trace", "GET", f"/journeys/{load}", 200).json()]
    assert events.count("load_at_shipping") == 1, events
    return {"orders": [order["id"]], "loads": [load]}


def case_return_decision_race(w):
    order = w.order((("R-1", 2),))
    w.ship(order)
    ret = w.sim("return", "POST", "/returns", 201, json={"orderId": order["id"], "lines": [{"sku": "R-1", "qty": 1}]}).json()["id"]
    first, second = race(
        lambda: w.sim("race", "POST", f"/returns/{ret}/decision", (200, 409), json={"outcome": "accepted"}),
        lambda: w.sim("race", "POST", f"/returns/{ret}/decision", (200, 409), json={"outcome": "rejected"}))
    exactly_one([first.status_code, second.status_code], winner=(200,))
    return {"orders": [order["id"]], "returns": [ret], "winner": "accepted" if first.status_code == 200 else "rejected"}


def case_over_return_refused(w):
    order = w.order((("R-1", 2),))
    w.ship(order)
    w.sim("return", "POST", "/returns", 409, json={"orderId": order["id"], "lines": [{"sku": "R-1", "qty": 3}]})
    w.sim("return", "POST", "/returns", 409, json={"orderId": order["id"], "lines": [{"sku": "NOPE", "qty": 1}]})
    return {"orders": [order["id"]]}


def case_return_uncertain_is_quarantined(w):
    order = w.order((("R-1", 1),))
    w.ship(order)
    before = w.stock("R-1")
    ret = w.sim("return", "POST", "/returns", 201, json={"orderId": order["id"], "lines": [{"sku": "R-1", "qty": 1}]}).json()["id"]
    w.sim("return", "POST", f"/returns/{ret}/decision", 200, json={"outcome": "uncertain", "reason": "seal broken"})
    after = w.stock("R-1")
    assert after["available"] == before["available"] and after["quarantined"] == before["quarantined"] + 1
    return {"orders": [order["id"]], "returns": [ret]}


def case_unicode_catalog_and_checkout(w):
    name = "Café ₹ 日本語 ✓"
    w.product("UNI-1", 10, 5, name=name)
    order = w.order((("UNI-1", 1),))
    assert order["items"][0]["name"] == name
    w.customer.call("cancel", "POST", f"/orders/{order['id']}/cancel", 200)
    return {"orders": [order["id"]]}


def case_slot_single_owner(w):
    orders = [w.order() for _ in range(2)]
    w.sim("slots", "POST", "/slots/sync", 200, json={"ports": PORTS})
    a, b = (o["loads"][0]["id"] for o in orders)
    first, second = race(
        lambda: w.sim("race", "POST", "/slots/PACKING_IN/reserve", (200, 409), json={"loadId": a, "vehicle": "AMR_01"}),
        lambda: w.sim("race", "POST", "/slots/PACKING_IN/reserve", (200, 409), json={"loadId": b, "vehicle": "AMR_02"}))
    exactly_one([first.status_code, second.status_code], winner=(200,))
    for o in orders:
        w.customer.call("cancel", "POST", f"/orders/{o['id']}/cancel", 200)
    for slot in w.sim("slots", "GET", "/slots", 200).json():  # release what the case held
        if slot["state"] == "reserved":
            w.sim("slots", "POST", f"/slots/{slot['port']}/mark-unknown", 200, json={"reason": "case cleanup"})
            w.sim("slots", "POST", f"/slots/{slot['port']}/reconcile", 200, json={"observed": "empty"})
    return {"orders": [o["id"] for o in orders], "loads": [a, b]}


def check_invariants(w):
    result = w.sim("reconcile", "GET", "/reconciliation", 200).json()
    assert result["ok"], result["issues"]
    owners = [s["loadId"] for s in w.sim("slots", "GET", "/slots", 200).json() if s.get("loadId") and s["state"] in ("occupied", "reserved")]
    assert len(owners) == len(set(owners)), f"a load owns two slots: {owners}"


# ---- ledger-level transport legs ------------------------------------------------------------------------------------------

def ledger_legs(w, report):
    """Two legs per carton (source -> packing, packing -> shipping), confirmed through the slot ledger. No vehicle moves."""
    w.sim("slots", "POST", "/slots/sync", 200, json={"ports": PORTS})
    legs, ids = 0, []
    while legs < LEGS_TARGET:
        order = w.order()
        load = order["loads"][0]["id"]
        mission = w.claim(order)
        vehicle = f"AMR_0{1 + (legs // 2) % 2}"
        w.sim("leg", "POST", "/slots/AUTOSTORE_OUT/reserve", 200, json={"loadId": load})
        w.sim("leg", "POST", "/slots/AUTOSTORE_OUT/spawn", 200, json={"loadId": load})
        w.sim("leg", "POST", "/slots/PACKING_IN/reserve", 200, json={"loadId": load, "vehicle": vehicle})
        w.sim("leg", "POST", "/slots/AUTOSTORE_OUT/departure", 200, json={"loadId": load, "vehicle": vehicle})
        w.sim("leg", "POST", "/slots/PACKING_IN/placement", 200, json={"loadId": load, "vehicle": vehicle})
        legs += 1
        w.sim("leg", "POST", "/slots/SHIPPING_IN/reserve", 200, json={"loadId": load, "vehicle": vehicle})
        w.sim("leg", "POST", "/slots/PACKING_IN/departure", 200, json={"loadId": load, "vehicle": vehicle})
        w.sim("leg", "POST", "/slots/SHIPPING_IN/placement", 200, json={"loadId": load, "vehicle": vehicle})
        w.pick_up(mission)
        w.sim("receipt", "POST", f"/loads/{load}/receipt", 200, json={"location": "SHIPPING_IN"})
        w.sim("leg", "POST", "/slots/SHIPPING_IN/departure", 200, json={"loadId": load, "vehicle": "DISPATCH"})
        legs += 1
        ids.append({"order": order["id"], "load": load, "mission": mission["missionId"]})
        if legs % 20 == 0:
            check_invariants(w)
    report["ledger_legs"] = {"legs": legs, "cartons": len(ids), "first": ids[0], "last": ids[-1]}


def p95(values):
    ordered = sorted(values)
    return round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 2) if ordered else None


def scheduler_latency(w, report):
    sys.path.insert(0, str(EXTS / "warehouse.fms" / "warehouse_fms"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("acc_scheduler", EXTS / "warehouse.fms" / "warehouse_fms" / "fleet_scheduler.py")
    sch = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = sch
    spec.loader.exec_module(sch)
    roles = ["pallet", "pallet", "carton", "carton", "trolley"]
    vehicles = [sch.VehicleState(f"V{i}", r, "idle", 80.0, (float(i), 0.0), True, True) for i, r in enumerate(roles)]
    requests = [sch.Request(str(i), "RetailToPacking", ("carton", "pallet", "trolley")[i % 3], float(i % 5), float(i), "A", "B", f"L{i}", (float(i), 1.0))
                for i in range(20)]
    policy, dist = sch.Policy(), lambda a, b: abs(a[0] - b[0]) + abs(a[1] - b[1])
    compute, durable = [], []
    for i in range(500):
        start = time.perf_counter()
        sch.plan_assignments(requests, vehicles, float(i), policy, dist)
        compute.append((time.perf_counter() - start) * 1000)
    for i in range(100):
        start = time.perf_counter()
        w.sim("durable_input", "GET", "/loads", 200)
        w.sim("durable_input", "GET", "/slots", 200)
        sch.plan_assignments(requests, vehicles, float(i), policy, dist)
        durable.append((time.perf_counter() - start) * 1000)
    report["fms_decision_ms"] = {"compute_only_p95": p95(compute), "read_durable_input_and_decide_p95": p95(durable),
                                 "vehicles": len(vehicles), "queued_requests": len(requests)}


def run(args):
    started = time.monotonic()
    report = {"utc": datetime.now(timezone.utc).isoformat(), "command": " ".join([sys.executable, *sys.argv]),
              "host": {"machine": platform.node(), "processor": platform.processor(), "python": platform.python_version(), "os": platform.platform()},
              "cases": [], "owner_signoff": "unassigned"}
    if args.baseline and args.baseline.exists():
        report["baseline"] = {"file": str(args.baseline), "sha256": hashlib.sha256(args.baseline.read_bytes()).hexdigest()}
    with scratch_database(report) as url:
        worker = secrets.token_urlsafe(24)
        work = Path(os.environ.get("TEMP", ".")) / ("acceptance_" + uuid.uuid4().hex[:8])
        work.mkdir()
        os.environ.update(DATABASE_URL=url, TEST_DATABASE_URL=url, SEED_DEMO_DATA="false", AUTO_CREATE_SCHEMA="true", API_PREFIX="/api/v1",
                          SECRET_KEY=secrets.token_urlsafe(32), WAREHOUSE_MISSION_TOKEN=worker, IMPORT_SQLITE_DIR=str(work))
        sys.path.insert(0, str(BACKEND))
        from app.db.session import SessionLocal
        from app.main import app
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="critical", lifespan="on"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
            thread.start()
            try:
                while not server.started and thread.is_alive():
                    time.sleep(.05)
                timings = {}
                w = World(f"http://127.0.0.1:{port}", worker, timings)
                w.login(SessionLocal)
                w.product("R-1", 10, 100000)
                w.product("B-1", 100, 1000, "bulk")
                w.sim("slots", "POST", "/slots/sync", 200, json={"ports": PORTS})
                cases = [("replay identical checkout", case_replay_identical), ("replay changed quantity", lambda w: case_replay_changed(w, "qty")),
                         ("replay changed address", lambda w: case_replay_changed(w, "address")),
                         ("concurrent identical checkout", case_concurrent_checkout_one_order),
                         ("cancel immediately", case_cancel_immediate), ("cancel another customer's order", case_cancel_foreign),
                         ("cancel after claim then discard", case_cancel_after_claim_then_discard),
                         ("cancel after pickup refused", case_cancel_after_pickup_refused),
                         ("bulk cancel refused after receipt", case_bulk_pallet_cancel_refused_after_receipt),
                         ("trolley all or nothing", case_trolley_all_or_nothing),
                         ("over-return refused", case_over_return_refused), ("uncertain return quarantined", case_return_uncertain_is_quarantined),
                         ("unicode catalog and checkout", case_unicode_catalog_and_checkout)]
                races = [("race cancel vs pickup", case_race_cancel_vs_pickup), ("race cancel vs trolley commit", case_race_cancel_vs_trolley),
                         ("race replenishment accept vs abort", lambda w: case_replenishment_accept_vs_abort(w, SessionLocal)),
                         ("race duplicate receipt", case_duplicate_receipt_concurrent), ("race return decision", case_return_decision_race),
                         ("race slot reservation single owner", case_slot_single_owner)]
                for name, fn in cases + [(f"{n} #{i + 1}", f) for n, f in races for i in range(3)]:
                    entry = {"case": name}
                    try:
                        entry["ids"] = fn(w)
                        check_invariants(w)
                        entry["passed"] = True
                    except Exception as error:
                        entry.update(passed=False, error=f"{type(error).__name__}: {str(error)[:300]}")
                    report["cases"].append(entry)
                ledger_legs(w, report)
                check_invariants(w)
                for _ in range(30):  # a steady checkout sample for the latency figure
                    w.checkout([("R-1", 1)])
                scheduler_latency(w, report)
                report["latency_ms"] = {label: {"n": len(v), "p50": round(statistics.median(v), 2), "p95": p95(v), "max": round(max(v), 2)}
                                        for label, v in timings.items() if label in ("checkout", "leg", "claim", "receipt", "durable_input")}
                report["final_reconciliation"] = w.sim("reconcile", "GET", "/reconciliation", 200).json()
            finally:
                server.should_exit = True
                thread.join(30)
    report["duration_s"] = round(time.monotonic() - started, 1)
    return report


def criteria(report):
    cases = report["cases"]
    passed = sum(c["passed"] for c in cases)
    legs = report.get("ledger_legs", {}).get("legs", 0)
    checkout = report.get("latency_ms", {}).get("checkout", {}).get("p95")
    fms = report.get("fms_decision_ms", {})
    return [
        {"criterion": "100 transport legs, zero invariant violations", "status": "not met",
         "evidence": f"{legs} ledger-level legs confirmed through the slot API with reconciliation every 20 legs; 0 physical vehicle legs. Workbook: unit/subtest counts are not transport counts."},
        {"criterion": "20 cancellation/race/retry cases", "status": "measured at API level" if passed == len(cases) and len(cases) >= 20 else "not met",
         "evidence": f"{passed}/{len(cases)} cases passed on real concurrent HTTP requests against PostgreSQL; invariants checked after each. Not run with live vehicles."},
        {"criterion": "60 minutes with all five vehicles", "status": "not run", "evidence": "Needs the commissioned five-vehicle live scene."},
        {"criterion": "RTF >= 0.9 and VRAM headroom >= 15%", "status": "not run", "evidence": "Needs a live five-vehicle Isaac run on the agreed hardware."},
        {"criterion": "local checkout p95 < 1 s", "status": "measured (met)" if checkout is not None and checkout < 1000 else "not met",
         "evidence": f"p95 {checkout} ms over {report.get('latency_ms', {}).get('checkout', {}).get('n')} loopback checkouts on UTF-8 PostgreSQL (includes the Unicode case)."},
        {"criterion": "FMS decision p95 < 100 ms from durable input",
         "status": "measured (met)" if fms and (fms["read_durable_input_and_decide_p95"] or 1e9) < 100 else "not met",
         "evidence": f"decision compute p95 {fms.get('compute_only_p95')} ms; reading loads+slots over loopback then deciding p95 {fms.get('read_durable_input_and_decide_p95')} ms, "
                     f"{fms.get('vehicles')} vehicles and {fms.get('queued_requests')} queued requests. The FMS queue itself is held in Kit memory, not a durable table."},
        {"criterion": "docking XY<=0.03 m, yaw<=2 deg, speed<=0.01 m/s, yaw rate<=1 deg/s, 0.5 s dwell per vehicle/load/port", "status": "not run",
         "evidence": "The gate and ledger exist (commissioning.py); no live docking measurement has been recorded."},
        {"criterion": "owner sign-off", "status": "pending", "evidence": "No accountable owner has been named."},
    ]


def markdown(report, rows):
    lines = ["# Acceptance pack report", "", f"Run: {report['utc']}  |  duration {report['duration_s']} s  |  host {report['host']['machine']}",
             f"PostgreSQL: {report.get('postgres_version', '?').split(',')[0]} ({report.get('scratch_encoding')}), scratch database removed: {report.get('database_removed')}",
             f"Baseline: {report.get('baseline', {}).get('sha256', 'not supplied')}", "", "| Criterion | Status | Evidence |", "|---|---|---|"]
    lines += [f"| {r['criterion']} | **{r['status']}** | {r['evidence']} |" for r in rows]
    lines += ["", "## Cases", "", "| Case | Result | Ids |", "|---|---|---|"]
    lines += [f"| {c['case']} | {'pass' if c['passed'] else 'FAIL: ' + c.get('error', '')} | {json.dumps(c.get('ids', {}))} |" for c in report["cases"]]
    lines += ["", "## Latency (ms)", "", "```", json.dumps(report.get("latency_ms", {}), indent=1), "```"]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    report = run(args)
    rows = criteria(report)
    report["criteria"] = rows
    (args.output / "acceptance.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (args.output / "acceptance.md").write_text(markdown(report, rows), encoding="utf-8")
    failed = [c["case"] for c in report["cases"] if not c["passed"]]
    print(f"cases {len(report['cases']) - len(failed)}/{len(report['cases'])} passed; legs {report.get('ledger_legs', {}).get('legs')}; failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
