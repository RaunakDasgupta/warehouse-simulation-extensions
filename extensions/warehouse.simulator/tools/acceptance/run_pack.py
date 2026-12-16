"""Acceptance pack runner. Run with the backend venv's python:

    C:\\warehouse-simulation-extensions\\storefront\\backend\\venv\\Scripts\\python.exe -B run_pack.py --output DIR [--baseline FILE]

Builds two disposable UTF-8 PostgreSQL databases: one for the shop, served over loopback HTTP by the real storefront API, and one for
the extensions' warehouse ledger (warehouse.wms ledger.py), with the order sync between them over the shop's thin order API, as in Isaac.
It executes what can honestly be executed without live vehicles: race/retry/cancellation cases with real concurrent calls, 100
ledger-level transport legs, and the latency thresholds. Every case records its order/load/transport ids, and the inventory reconciliation plus a slot-ownership check run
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
BACKEND = Path(os.environ.get("STOREFRONT_BACKEND") or HERE.parents[3] / "storefront" / "backend")  # the shop's backend in this repo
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


def warehouse_modules():
    """warehouse.wms's ledger, order sync and service, outside Kit (its package start imports Kit modules: stand-ins suffice)."""
    from types import ModuleType, SimpleNamespace
    omni = ModuleType("omni")
    omni.ext = SimpleNamespace(IExt=object)
    sys.modules.setdefault("carb", SimpleNamespace(log_info=print, log_warn=print))
    sys.modules.setdefault("omni", omni)
    sys.modules.setdefault("omni.ext", omni.ext)
    sys.path.insert(0, str(EXTS / "warehouse.wms"))
    from warehouse_wms import client, ledger, order_sync, service
    return client, ledger, order_sync, service


class World:
    """The shop over HTTP and the warehouse service on its own ledger database, joined by the order sync as in Isaac."""

    def __init__(self, base, worker, ledger_url, timings):
        self.base, self.timings = base, timings
        self.admin = Client(base, timings=timings)
        self.customer = Client(base, timings=timings)
        self.other = Client(base, timings=timings)
        self.worker = Client(base, {"Authorization": f"Bearer {worker}"}, timings)
        self.skus = {}
        client, ledger, order_sync, service = warehouse_modules()
        self.Conflict = client.ConflictError

        def request(method, path, body=None):
            r = self.worker.call("order_api", method, path, json=body)
            if r.status_code == 204:
                return None
            if r.status_code == 409:
                raise client.ConflictError(r.json().get("message", "HTTP 409"))
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            return r.json()
        book = ledger.Ledger(ledger_url)
        self.wh = service.Warehouse(book, order_sync.OrderSync(book, order_sync.StorefrontOrders(request)), client.WmsClient(lambda: base + API))

    def timed(self, label, fn, *args, **kwargs):
        start = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            self.timings.setdefault(label, []).append((time.perf_counter() - start) * 1000)

    def sync(self):
        """One order-sync pass: new and changed orders into the ledger, the ledger's messages to the shop."""
        return self.timed("sync", self.wh.step, 0.0)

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
        made = response.json()[0]
        self.sync()  # the warehouse reads it and accepts it
        return made

    @staticmethod
    def load(order):
        return f"{'CARTON' if order['channel'] == 'retail' else 'PALLET'}_{order['id'][4:]}"

    def cancel(self, order, expect=200, client=None, label="cancel"):
        return (client or self.customer).call(label, "POST", f"/orders/{order['id']}/cancel", expect)

    def claim(self, order):
        mission = self.timed("claim", self.wh.claim_order, order["id"])
        assert mission is not None, f"no pending mission for {order['id']}"
        return mission

    def pick_up(self, mission, last="pickup_complete"):
        """The mission's steps; at the pickup the shop commits the order first (as a load's departure from its source does)."""
        for status in ("carton_ready", "nav2_arrived", "pickup_complete"):
            if status == "pickup_complete":
                self.wh.sync.commit(mission["orderId"])
            self.timed("mission", self.wh.update_mission, mission["missionId"], {"status": status})
            if status == last:
                break

    def pick_up_final(self, mission):
        """The pickup alone: the shop commits the order first (refused while a cancel waits), then the mission records it."""
        self.wh.sync.commit(mission["orderId"])
        self.timed("mission", self.wh.update_mission, mission["missionId"], {"status": "pickup_complete"})

    def to_shipping(self, load, vehicle="AMR_01"):
        for port, action, extra in (("AUTOSTORE_OUT", "reserve", ()), ("AUTOSTORE_OUT", "spawn", ()), ("SHIPPING_IN", "reserve", (vehicle,)),
                                    ("AUTOSTORE_OUT", "departure", (vehicle,)), ("SHIPPING_IN", "placement", (vehicle,))):
            self.timed("leg", getattr(self.wh, f"slot_{action}"), port, load, *extra)

    def free_shipping(self, load):
        self.timed("leg", self.wh.slot_departure, "SHIPPING_IN", load, "DISPATCH")

    def ship(self, order):
        mission = self.claim(order)
        self.pick_up(mission)
        load = self.load(order)
        self.to_shipping(load)
        self.timed("receipt", self.wh.load_receipt, load, "SHIPPING_IN")
        self.free_shipping(load)
        self.sync()  # the shop hears: committed, ready for dispatch
        return mission

    def ret(self, order, lines, expect=201):
        return self.customer.call("return", "POST", f"/orders/{order['id']}/returns", expect, json={"lines": lines})

    def sellable(self, sku):
        return next(p for p in self.admin.call("stock", "GET", "/products", 200).json() if p["sku"] == sku)["stock"]

    def bay_stock(self, sku):
        return next(r for r in self.wh.stock() if r["sku"] == sku.lower())

    def orders(self):
        return {o["id"]: o for o in self.admin.call("orders", "GET", "/orders", 200).json()}


def race(*jobs):
    """Run the calls at the same moment on separate threads (separate connections); returns their results in order."""
    barrier = threading.Barrier(len(jobs))

    def go(job):
        barrier.wait()
        return job()

    with ThreadPoolExecutor(len(jobs)) as pool:
        return [f.result() for f in [pool.submit(go, job) for job in jobs]]


def outcome(w, call, *args):
    """A warehouse call as a status: 200 when it went through, 409 when it was refused."""
    try:
        call(*args)
        return 200
    except w.Conflict:
        return 409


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
        w.checkout([("R-1", 2)], ref=ref, expect=409)
    else:
        w.checkout([("R-1", 1)], ref=ref, shipping={**ADDRESS, "city": "Mumbai"}, expect=409)
    return {"orders": [o["id"] for o in first.json()]}


def case_concurrent_checkout_one_order(w):
    ref = w.pay(10)
    results = race(*[lambda: w.checkout([("R-1", 1)], ref=ref, expect=(200, 201, 409))[0] for _ in range(4)])
    made = {o["id"] for r in results if r.status_code in (200, 201) for o in r.json()}
    assert len(made) == 1, made
    return {"orders": sorted(made), "statuses": [r.status_code for r in results]}


def case_cancel_immediate(w):
    response, _ = w.checkout([("R-1", 1)])  # cancelled before the warehouse took it: no warehouse step at all
    order = response.json()[0]
    assert w.cancel(order).json()["commitment"] == "cancelled"
    assert w.cancel(order).json()["commitment"] == "cancelled"
    w.sync()
    assert w.wh.order(order["id"])["commitment"] == "cancelled" and w.wh.claim_order(order["id"]) is None
    return {"orders": [order["id"]]}


def case_cancel_foreign(w):
    order = w.order()
    w.cancel(order, 404, w.other)
    w.cancel(order)
    w.sync()
    return {"orders": [order["id"]]}


def case_cancel_after_claim_then_discard(w):
    order = w.order()
    mission = w.claim(order)
    assert w.cancel(order).json()["commitment"] == "cancelling"
    w.sync()
    load = w.load(order)
    w.timed("discard", w.wh.discard_load, load)
    w.sync()
    assert w.orders()[order["id"]]["commitment"] == "cancelled"
    return {"orders": [order["id"]], "loads": [load], "missions": [mission["missionId"]]}


def case_cancel_after_pickup_refused(w):
    order = w.order()
    w.pick_up(w.claim(order))
    w.cancel(order, 409)
    return {"orders": [order["id"]]}


def case_bulk_pallet_cancel_refused_after_receipt(w):
    order = w.order((("B-1", 1),), "bulk")
    pallet = w.load(order)
    w.timed("receipt", w.wh.load_receipt, pallet, "OUTBOUND_PALLET")
    w.sync()
    w.cancel(order, 409)
    return {"orders": [order["id"]], "loads": [pallet]}


def case_race_cancel_vs_pickup(w):
    order = w.order()
    mission = w.claim(order)
    w.pick_up(mission, last="nav2_arrived")
    cancel, pickup = race(lambda: w.cancel(order, (200, 409), label="race").status_code,
                          lambda: outcome(w, w.pick_up_final, mission))
    exactly_one([cancel, pickup])
    load = w.load(order)
    w.sync()
    if cancel == 200:
        w.timed("discard", w.wh.discard_load, load)
        w.sync()
        assert w.orders()[order["id"]]["commitment"] == "cancelled"
    else:
        w.to_shipping(load)
        w.timed("receipt", w.wh.load_receipt, load, "SHIPPING_IN")
        w.free_shipping(load)
        assert w.orders()[order["id"]]["commitment"] == "committed"
    return {"orders": [order["id"]], "loads": [load], "winner": "cancel" if cancel == 200 else "pickup"}


def case_race_cancel_vs_trolley(w):
    order = w.order()
    trolley = w.wh.request_trolley([order["id"]])["id"]
    cancel, leave = race(lambda: w.cancel(order, (200, 409), label="race").status_code,
                         lambda: outcome(w, w.wh.accept_transport, trolley, "TROLLEY_STAGING"))
    exactly_one([cancel, leave])
    final = w.orders()[order["id"]]["commitment"]
    assert final in ("cancelling", "committed"), final
    if cancel == 200:
        w.wh.abort_transport(trolley)
    w.sync()
    return {"orders": [order["id"]], "transports": [trolley], "winner": "cancel" if cancel == 200 else "trolley", "final": final}


def case_trolley_all_or_nothing(w):
    keep, gone = w.order(), w.order()
    w.cancel(gone)
    w.sync()
    try:
        w.wh.request_trolley([keep["id"], gone["id"]])
        raise AssertionError("a trolley took a cancelled order")
    except w.Conflict:
        pass
    assert w.wh.order(keep["id"])["commitment"] == "open"
    w.cancel(keep)
    w.sync()
    return {"orders": [keep["id"], gone["id"]]}


def case_replenishment_accept_vs_abort(w):
    before = w.bay_stock("R-1")["available"]
    code = w.wh.request_replenishment("R-1", 3, "ASRS_OUT", "ASRS", "ASRS_BIN_1")["id"]
    accept, abort = race(lambda: outcome(w, w.wh.accept_transport, code, "STINGRAY_IN"),
                         lambda: outcome(w, w.wh.abort_transport, code))
    exactly_one([accept, abort], winner=(200,))
    assert w.bay_stock("R-1")["available"] == before, (w.bay_stock("R-1"), before)  # in a bay either way: Stingray, or back at the source
    return {"transports": [code], "winner": "accept" if accept == 200 else "abort"}


def case_duplicate_receipt_concurrent(w):
    order = w.order()
    w.pick_up(w.claim(order))
    load = w.load(order)
    w.to_shipping(load)
    results = race(*[lambda: w.timed("receipt", w.wh.load_receipt, load, "SHIPPING_IN") for _ in range(3)])
    w.free_shipping(load)
    assert len({json.dumps(r, sort_keys=True) for r in results}) == 1
    events = [e["event"] for e in w.wh.journey(load)]
    assert events.count("load_at_shipping") == 1, events
    w.sync()
    return {"orders": [order["id"]], "loads": [load]}


def case_return_decision_race(w):
    order = w.order((("R-1", 2),))
    w.ship(order)
    ret = w.ret(order, [{"sku": "R-1", "qty": 1}]).json()["id"]
    w.sync()  # the warehouse reads the return request
    first, second = race(lambda: outcome(w, w.wh.decide_return, ret, "accepted"), lambda: outcome(w, w.wh.decide_return, ret, "rejected"))
    exactly_one([first, second], winner=(200,))
    w.sync()
    return {"orders": [order["id"]], "returns": [ret], "winner": "accepted" if first == 200 else "rejected"}


def case_over_return_refused(w):
    order = w.order((("R-1", 2),))
    w.ship(order)
    w.ret(order, [{"sku": "R-1", "qty": 3}], 409)
    w.ret(order, [{"sku": "NOPE", "qty": 1}], 409)
    return {"orders": [order["id"]]}


def case_return_uncertain_is_quarantined(w):
    order = w.order((("R-1", 1),))
    w.ship(order)
    sellable, quarantined = w.sellable("R-1"), w.bay_stock("R-1")["quarantined"]
    ret = w.ret(order, [{"sku": "R-1", "qty": 1}]).json()["id"]
    w.sync()
    w.wh.decide_return(ret, "uncertain", "seal broken")
    w.sync()  # the shop hears the outcome
    assert w.sellable("R-1") == sellable and w.bay_stock("R-1")["quarantined"] == quarantined + 1
    return {"orders": [order["id"]], "returns": [ret]}


def case_unicode_catalog_and_checkout(w):
    name = "Café ₹ 日本語 ✓"
    w.product("UNI-1", 10, 5, name=name)
    order = w.order((("UNI-1", 1),))
    assert order["items"][0]["name"] == name
    w.cancel(order)
    w.sync()
    return {"orders": [order["id"]]}


def case_slot_single_owner(w):
    orders = [w.order() for _ in range(2)]
    a, b = (w.load(o) for o in orders)
    first, second = race(lambda: outcome(w, w.wh.slot_reserve, "PACKING_IN", a, "AMR_01"),
                         lambda: outcome(w, w.wh.slot_reserve, "PACKING_IN", b, "AMR_02"))
    exactly_one([first, second], winner=(200,))
    for o in orders:
        w.cancel(o)
    w.sync()
    for slot in w.wh.slots():  # release what the case held
        if slot["state"] == "reserved":
            w.wh.mark_unknown(slot["port"], "case cleanup")
            w.wh.reconcile_slot(slot["port"], "empty")
    return {"orders": [o["id"] for o in orders], "loads": [a, b]}


def check_invariants(w):
    result = w.wh.reconciliation()
    assert result["ok"], result["issues"]
    owners = [s["loadId"] for s in w.wh.slots() if s.get("loadId") and s["state"] in ("occupied", "reserved")]
    assert len(owners) == len(set(owners)), f"a load owns two slots: {owners}"


# ---- ledger-level transport legs ------------------------------------------------------------------------------------------

def ledger_legs(w, report):
    """Two legs per carton (source -> packing, packing -> shipping), confirmed through the warehouse ledger. No vehicle moves."""
    legs, ids = 0, []
    while legs < LEGS_TARGET:
        order = w.order()
        load = w.load(order)
        mission = w.claim(order)
        vehicle = f"AMR_0{1 + (legs // 2) % 2}"
        for step in (("AUTOSTORE_OUT", "reserve"), ("AUTOSTORE_OUT", "spawn"), ("PACKING_IN", "reserve", vehicle),
                     ("AUTOSTORE_OUT", "departure", vehicle), ("PACKING_IN", "placement", vehicle)):
            w.timed("leg", getattr(w.wh, f"slot_{step[1]}"), step[0], load, *step[2:])
        legs += 1
        for step in (("SHIPPING_IN", "reserve", vehicle), ("PACKING_IN", "departure", vehicle), ("SHIPPING_IN", "placement", vehicle)):
            w.timed("leg", getattr(w.wh, f"slot_{step[1]}"), step[0], load, *step[2:])
        w.pick_up(mission)
        w.timed("receipt", w.wh.load_receipt, load, "SHIPPING_IN")
        w.free_shipping(load)
        legs += 1
        ids.append({"order": order["id"], "load": load, "mission": mission["missionId"]})
        if legs % 20 == 0:
            w.sync()
            check_invariants(w)
    w.sync()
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
        w.timed("durable_input", w.wh.loads)
        w.timed("durable_input", w.wh.slots)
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
    ledger_report = {}
    with scratch_database(report) as url, scratch_database(ledger_report) as ledger_url:
        report["ledger_database_removed"] = None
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
                w = World(f"http://127.0.0.1:{port}", worker, ledger_url.replace("postgresql+psycopg://", "postgresql://", 1), timings)
                w.login(SessionLocal)
                w.product("R-1", 10, 100000)
                w.product("B-1", 100, 1000, "bulk")
                w.wh.load_inventory([{"sku": "R-1", "channel": "retail", "systemId": "AUTOSTORE", "locationId": "AS_1", "quantity": 100000},
                                     {"sku": "R-1", "channel": "retail", "systemId": "ASRS", "locationId": "ASRS_BIN_1", "quantity": 500},
                                     {"sku": "B-1", "channel": "bulk", "systemId": "ASRS", "locationId": "ASRS_BIN_2", "quantity": 1000}])
                w.wh.sync_slots(PORTS)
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
                races = [("race cancel vs pickup", case_race_cancel_vs_pickup), ("race cancel vs trolley departure", case_race_cancel_vs_trolley),
                         ("race replenishment accept vs abort", case_replenishment_accept_vs_abort),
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
                                        for label, v in timings.items() if label in ("checkout", "leg", "claim", "receipt", "sync", "durable_input")}
                report["final_reconciliation"] = w.wh.reconciliation()
                w.wh.ledger.close()
            finally:
                server.should_exit = True
                thread.join(30)
    report["ledger_database_removed"] = ledger_report.get("database_removed")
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
         "evidence": f"{legs} ledger-level legs confirmed through the warehouse ledger (PostgreSQL) with reconciliation every 20 legs; 0 physical vehicle legs. Workbook: unit/subtest counts are not transport counts."},
        {"criterion": "20 cancellation/race/retry cases", "status": "measured at API level" if passed == len(cases) and len(cases) >= 20 else "not met",
         "evidence": f"{passed}/{len(cases)} cases passed on real concurrent calls: the shop over HTTP, the warehouse ledger and the order sync, each on PostgreSQL; invariants checked after each. Not run with live vehicles."},
        {"criterion": "60 minutes with all five vehicles", "status": "not run", "evidence": "Needs the commissioned five-vehicle live scene."},
        {"criterion": "RTF >= 0.9 and VRAM headroom >= 15%", "status": "not run", "evidence": "Needs a live five-vehicle Isaac run on the agreed hardware."},
        {"criterion": "local checkout p95 < 1 s", "status": "measured (met)" if checkout is not None and checkout < 1000 else "not met",
         "evidence": f"p95 {checkout} ms over {report.get('latency_ms', {}).get('checkout', {}).get('n')} loopback checkouts on UTF-8 PostgreSQL (includes the Unicode case)."},
        {"criterion": "FMS decision p95 < 100 ms from durable input",
         "status": "measured (met)" if fms and (fms["read_durable_input_and_decide_p95"] or 1e9) < 100 else "not met",
         "evidence": f"decision compute p95 {fms.get('compute_only_p95')} ms; reading loads+slots from the ledger then deciding p95 {fms.get('read_durable_input_and_decide_p95')} ms, "
                     f"{fms.get('vehicles')} vehicles and {fms.get('queued_requests')} queued requests; the durable input is the warehouse ledger's loads and slots. The FMS queue itself is held in Kit memory."},
        {"criterion": "docking XY<=0.03 m, yaw<=2 deg, speed<=0.01 m/s, yaw rate<=1 deg/s, 0.5 s dwell per vehicle/load/port", "status": "not run",
         "evidence": "The gate and ledger exist (commissioning.py); no live docking measurement has been recorded."},
        {"criterion": "owner sign-off", "status": "pending", "evidence": "No accountable owner has been named."},
    ]


def markdown(report, rows):
    lines = ["# Acceptance pack report", "", f"Run: {report['utc']}  |  duration {report['duration_s']} s  |  host {report['host']['machine']}",
             f"PostgreSQL: {report.get('postgres_version', '?').split(',')[0]} ({report.get('scratch_encoding')}), scratch databases removed: shop {report.get('database_removed')}, ledger {report.get('ledger_database_removed')}",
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
