"""The warehouse ledger, run by the extensions themselves (plan WS): runs and epochs, missions, port slots, loads, route revisions,
transports, returns handling, bay stock, journeys and side effects. It lives in the store's PostgreSQL database (owner, 2026-12-17:
one database), in its own schema `warehouse`, so its tables never meet the shop's (both have an `orders`). WAREHOUSE_LEDGER_URL is
the store's database, as in the backend's .env (DATABASE_URL; postgresql+psycopg:// is accepted as it is).
Kit-free, so pytest covers it (against an embedded Postgres).

It has `WmsClient`'s method names and answers, so callers barely change, and refuses with the same `ConflictError` (HTTP 409 before).
The shop still owns orders, their status, cancellation, returns and sellable stock: orders arrive through `sync_order` (the shop's
order feed, or a local scenario) and what the shop must hear goes into an outbox (`pending`/`sent`) that the order sync delivers.
Every call is one transaction that first takes one advisory lock, so two callers (threads or processes) never interleave and a claim
is taken once. A dropped connection (Postgres restarted) is opened again on the next call.
"""
from __future__ import annotations

import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from .client import ConflictError

LIVE = ("planned", "placed", "in_transit")
FAILED = frozenset({"mission_failed", "nav2_failed", "timed_out", "cancelled"})
TERMINAL = FAILED | {"pickup_complete"}
HANDOFF = {"carton": ("SHIPPING_IN",), "pallet": ("OUTBOUND_PALLET", "OUTBOUND_PALLET_2")}  # where a load is received (2 forklift lanes)
STATUS = re.compile(r"[a-z][a-z0-9_]{1,39}")
RUN_MOVES = {"start": ({"ready", "paused"}, "running"), "pause": ({"running"}, "paused"), "stop": ({"ready", "running", "paused"}, "stopped")}
PALLET_SOURCES = (("ASRS_OUT", "ASRS", "ASRS_BIN_1"), ("INBOUND_OUT", "INBOUND", "INBOUND_LANE_1"))

SCHEMA_NAME = "warehouse"  # the ledger's tables, inside the store's database
LOCK = 0x57415245  # one advisory lock key for every ledger transaction
SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (code TEXT PRIMARY KEY, channel TEXT NOT NULL, lines JSONB NOT NULL, commitment TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 0, accepted BOOLEAN NOT NULL DEFAULT false, version INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS loads (id TEXT PRIMARY KEY, order_code TEXT NOT NULL REFERENCES orders(code), kind TEXT NOT NULL,
    state TEXT NOT NULL, location TEXT, vehicle TEXT, received_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS missions (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, order_code TEXT NOT NULL REFERENCES orders(code),
    load_id TEXT NOT NULL REFERENCES loads(id), status TEXT NOT NULL, run_code TEXT, epoch INTEGER, error TEXT, report JSONB,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS slots (port TEXT PRIMARY KEY, role TEXT NOT NULL DEFAULT '', system TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'empty', load_id TEXT, vehicle TEXT, blocked BOOLEAN NOT NULL DEFAULT false, note TEXT);
CREATE TABLE IF NOT EXISTS transports (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
    source TEXT, destination TEXT, sku TEXT, qty INTEGER NOT NULL DEFAULT 0, system_id TEXT, location_id TEXT, order_ids JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS returns (code TEXT PRIMARY KEY, order_code TEXT NOT NULL REFERENCES orders(code), lines JSONB NOT NULL,
    state TEXT NOT NULL, reason TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS runs (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, state TEXT NOT NULL, epoch INTEGER NOT NULL,
    manifest TEXT, scene TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS effects (key TEXT PRIMARY KEY, run_id INTEGER REFERENCES runs(id), mission_id INTEGER, kind TEXT,
    epoch INTEGER, observed BOOLEAN);
CREATE TABLE IF NOT EXISTS routes (number INTEGER PRIMARY KEY, status TEXT NOT NULL, network JSONB NOT NULL, network_hash TEXT NOT NULL,
    note TEXT, validation JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS configurations (number INTEGER PRIMARY KEY, route_number INTEGER, profile JSONB, note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS journey (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, code TEXT NOT NULL, event TEXT NOT NULL,
    detail JSONB, at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS bays (sku TEXT NOT NULL, system_id TEXT NOT NULL, location_id TEXT NOT NULL, quantity INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'AVAILABLE', PRIMARY KEY (sku, system_id, location_id));
CREATE TABLE IF NOT EXISTS items (sku TEXT PRIMARY KEY, name TEXT, channel TEXT, quarantined INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS outbox (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, kind TEXT NOT NULL, code TEXT NOT NULL,
    body JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS journey_code ON journey (code);
CREATE INDEX IF NOT EXISTS missions_load ON missions (load_id);
CREATE INDEX IF NOT EXISTS loads_order ON loads (order_code);
"""


class LedgerError(RuntimeError):
    """Not found or not valid (HTTP 404/422 before): callers already treat it as a RuntimeError."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _json(value):
    from psycopg.types.json import Jsonb

    return None if value is None else Jsonb(value)


def _load_json(value):
    return value  # JSONB comes back as Python objects


def _number(code: str, prefix: str, what: str) -> int:
    match = re.fullmatch(rf"{prefix}_(\d+)", str(code).strip().upper())
    if not match:
        raise LedgerError(f"No {what} {code}.")
    return int(match.group(1))


class Ledger:
    def __init__(self, url: str | None = None):
        url = url or os.environ.get("WAREHOUSE_LEDGER_URL", "")
        if not url:
            raise LedgerError("Set WAREHOUSE_LEDGER_URL to the store's PostgreSQL database (DATABASE_URL in storefront/backend/.env), "
                              "e.g. postgresql://user:password@127.0.0.1:5432/storefront")
        self._url = re.sub(r"^postgresql\+psycopg://", "postgresql://", url)  # the backend's SQLAlchemy form
        self._lock = threading.Lock()
        self._db = None  # connected on the first call, on the caller's worker thread (never the Kit thread at startup)
        self._ready = False

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        if self._db is None or self._db.closed or self._db.broken:
            self._db = psycopg.connect(self._url, autocommit=True, row_factory=dict_row, connect_timeout=5,
                                       options=f"-c search_path={SCHEMA_NAME}")  # every unqualified table is the warehouse's
        return self._db

    @contextmanager
    def _tx(self):
        with self._lock:
            db = self._connect()
            with db.transaction():
                db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
                if not self._ready:
                    db.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA_NAME}")
                    db.execute(SCHEMA)
                    self._ready = True
                yield db

    def close(self):
        if self._db is not None:
            self._db.close()

    # ---- small helpers (inside a transaction) -------------------------------------------------------------------------------

    def _one(self, sql, *args):
        return self._db.execute(sql, args).fetchone()

    def _all(self, sql, *args):
        return self._db.execute(sql, args).fetchall()

    def _log(self, code, event, **detail):
        detail = {k: v for k, v in detail.items() if v is not None} or None
        self._db.execute("INSERT INTO journey (code, event, detail, at) VALUES (%s, %s, %s, %s)", (code, event, _json(detail), _now()))

    def _tell(self, kind, code, **body):
        """Something the shop must hear (accept, commit, progress, cancelled, return_outcome); the order sync delivers it."""
        self._db.execute("INSERT INTO outbox (kind, code, body, created_at) VALUES (%s, %s, %s, %s)", (kind, code, _json(body or None), _now()))

    def _order(self, code):
        order = self._one("SELECT * FROM orders WHERE code = %s", str(code).strip().upper())
        if order is None:
            raise LedgerError(f"No order {code}.")
        return order

    def _set(self, table, key, value, **fields):
        names = ", ".join(f"{name} = %s" for name in fields)
        self._db.execute(f"UPDATE {table} SET {names} WHERE {key} = %s", (*fields.values(), value))

    def _progress(self, order, step):
        if step > order["step"]:
            self._set("orders", "code", order["code"], step=step)
            self._tell("progress", order["code"], step=step)

    def _put(self, sku, qty, system=None, location=None):
        """Units into a bay: the named one, else the fullest available one, else a DEFAULT bay."""
        if system:
            self._db.execute("INSERT INTO bays VALUES (%s, %s, %s, 0, 'AVAILABLE') ON CONFLICT DO NOTHING", (sku, system, location or "DEFAULT"))
            self._db.execute("UPDATE bays SET quantity = quantity + %s WHERE sku = %s AND system_id = %s AND location_id = %s",
                             (qty, sku, system, location or "DEFAULT"))
            return
        bay = self._one("SELECT * FROM bays WHERE sku = %s AND upper(status) = 'AVAILABLE' ORDER BY quantity DESC LIMIT 1", sku)
        self._put(sku, qty, bay["system_id"] if bay else "DEFAULT", bay["location_id"] if bay else "DEFAULT")

    def _take(self, sku, qty):
        """Units out of the available bays, largest first (what checkout did to the shop's stock locations). Returns the shortfall."""
        for bay in self._all("SELECT * FROM bays WHERE sku = %s AND upper(status) = 'AVAILABLE' AND quantity > 0 ORDER BY quantity DESC", sku):
            used = min(bay["quantity"], qty)
            self._set_bay(bay, bay["quantity"] - used)
            qty -= used
            if not qty:
                break
        return qty

    def _set_bay(self, bay, quantity):
        self._db.execute("UPDATE bays SET quantity = %s WHERE sku = %s AND system_id = %s AND location_id = %s",
                         (quantity, bay["sku"], bay["system_id"], bay["location_id"]))

    def _drop(self, load):
        for slot in self._all("SELECT * FROM slots WHERE load_id = %s ORDER BY port", load["id"]):
            self._set("slots", "port", slot["port"], state="empty", load_id=None, vehicle=None)
        self._db.execute(f"UPDATE missions SET status = 'cancelled', updated_at = %s WHERE load_id = %s AND NOT (status = ANY(%s))",
                         (_now(), load["id"], list(TERMINAL)))
        self._set("loads", "id", load["id"], state="cancelled", location=None, vehicle=None)
        self._log(load["id"], "cancelled")

    def _restock(self, order):
        for line in order["lines"]:
            self._put(line["sku"].lower(), line["qty"])

    def _cancel_now(self, order, tell):
        for load in self._all("SELECT * FROM loads WHERE order_code = %s AND state != 'cancelled'", order["code"]):
            self._drop(load)
        self._set("orders", "code", order["code"], commitment="cancelled")
        self._restock(order)
        self._log(order["code"], "cancelled")
        if tell:
            self._tell("cancelled", order["code"])

    # ---- orders from the shop -----------------------------------------------------------------------------------------------

    def sync_order(self, row: dict) -> dict:
        """One order from the shop's feed (or a scenario): a new open order gets its load (and a mission for a carton) and is accepted;
        a cancel is applied; return requests are noted. An older version than the one held changes nothing."""
        code = str(row["code"]).strip().upper()
        with self._tx():
            order = self._one("SELECT * FROM orders WHERE code = %s", code)
            if order is None:
                lines = [{"sku": str(l["sku"]).strip().lower(), "name": l.get("name"), "qty": int(l["qty"])} for l in row.get("lines") or []]
                commitment = "cancelled" if row.get("deleted") else row.get("commitment", "open")
                self._db.execute("INSERT INTO orders VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                                 (code, row.get("channel", "retail"), _json(lines), commitment, int(row.get("step") or 0),
                                  bool(row.get("accepted")), int(row.get("version") or 0), _now()))
                for line in lines:
                    self._db.execute("INSERT INTO items (sku, name, channel) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                                     (line["sku"], line["name"], row.get("channel", "retail")))
                if commitment == "open" and not int(row.get("step") or 0):  # an order already under way before the ledger knew it
                    self._plan(self._order(code))                            # (history from the shop) gets no new work
            else:
                if int(row.get("version") or 0) < order["version"]:
                    return self._order_out(order)
                self._set("orders", "code", code, version=int(row.get("version") or 0), accepted=bool(row.get("accepted")) or order["accepted"])
                shop = "cancelled" if row.get("deleted") else row.get("commitment")
                if shop in ("cancelling", "cancelled") and order["commitment"] not in ("cancelling", "cancelled"):
                    self._shop_cancel(self._order(code), shop)
            for ret in row.get("returns") or []:
                self._db.execute("INSERT INTO returns VALUES (%s, %s, %s, %s, NULL, %s) ON CONFLICT DO NOTHING",
                                 (ret["id"], code, _json(ret["lines"]), ret.get("state", "requested"), _now()))
            return self._order_out(self._order(code))

    def _plan(self, order):
        kind = "carton" if order["channel"] == "retail" else "pallet"
        load = f"{kind.upper()}_{_number(order['code'], 'ORD', 'order'):04d}"
        self._db.execute("INSERT INTO loads (id, order_code, kind, state) VALUES (%s, %s, %s, 'planned')", (load, order["code"], kind))
        if kind == "carton":  # bulk pallets need no picking mission
            self._db.execute("INSERT INTO missions (order_code, load_id, status, updated_at) VALUES (%s, %s, 'pending', %s)",
                             (order["code"], load, _now()))
        short = {l["sku"]: s for l in order["lines"] if (s := self._take(l["sku"], l["qty"]))}
        self._log(load, "load_planned", order=order["code"], short=short or None)
        self._tell("accept", order["code"])

    def _shop_cancel(self, order, shop):
        """The customer cancelled. Before any work started the order is dropped at once; otherwise it waits for the discard."""
        if order["commitment"] == "committed":
            return  # the warehouse already has it: the shop's commit call is refused and says so
        started = (self._one(f"SELECT 1 FROM missions WHERE order_code = %s AND status != 'pending' AND NOT (status = ANY(%s))",
                             order["code"], list(FAILED))
                   or self._one("SELECT 1 FROM loads WHERE order_code = %s AND state IN ('placed', 'in_transit')", order["code"]))
        if started:
            self._set("orders", "code", order["code"], commitment="cancelling")
            self._log(order["code"], "cancelling")
        else:
            self._cancel_now(order, tell=shop == "cancelling")

    def _order_out(self, o) -> dict:
        return {"code": o["code"], "channel": o["channel"], "commitment": o["commitment"], "step": o["step"], "accepted": bool(o["accepted"]),
                "version": o["version"], "lines": o["lines"]}

    def order(self, code: str) -> dict:
        with self._tx():
            return self._order_out(self._order(code))

    def pending(self) -> list[dict]:
        """What the shop has not been told yet, oldest first."""
        with self._tx():
            return [{"id": r["id"], "kind": r["kind"], "code": r["code"], **(_load_json(r["body"]) or {})}
                    for r in self._all("SELECT * FROM outbox WHERE sent_at IS NULL ORDER BY id")]

    def sent(self, outbox_id: int) -> None:
        with self._tx():
            self._set("outbox", "id", outbox_id, sent_at=_now())

    def mark_committed(self, code: str) -> dict:
        """The shop accepted the commit (the order sync asked it first): no longer cancellable, nothing left to tell."""
        with self._tx():
            order = self._order(code)
            if order["commitment"] in ("cancelling", "cancelled"):
                raise ConflictError(f"{order['code']} is {order['commitment']}: do not pick it up.")
            self._set("orders", "code", order["code"], commitment="committed")
            self._db.execute("UPDATE outbox SET sent_at = %s WHERE kind = 'commit' AND code = %s AND sent_at IS NULL", (_now(), order["code"]))
            return self._order_out(self._order(code))

    def order_of(self, load_id: str) -> dict | None:
        """The order a load belongs to, or None for a load the ledger does not know (a transport, a step-aside)."""
        with self._tx():
            load = self._one("SELECT order_code FROM loads WHERE id = %s", load_id)
            return self._order_out(self._order(load["order_code"])) if load else None

    def seed_inventory(self, rows: list[dict]) -> int:
        """Bay stock for a new ledger; a ledger that already holds stock keeps it (a restart must not reset the warehouse)."""
        with self._tx():
            if self._one("SELECT 1 FROM bays LIMIT 1"):
                return 0
        return self.load_inventory(rows)

    def note(self, code: str, event: str, **detail) -> None:
        """A line in the journey (for example the shop refusing a message)."""
        with self._tx():
            self._log(code, event, **detail)

    def get_meta(self, key: str) -> str | None:
        with self._tx():
            row = self._one("SELECT value FROM meta WHERE key = %s", key)
            return row["value"] if row else None

    def set_meta(self, key: str, value: str | None) -> None:
        with self._tx():
            self._db.execute("INSERT INTO meta VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))

    def load_inventory(self, rows: list[dict]) -> int:
        """Bay stock from the inventory file: sku, name, systemId, locationId, quantity, status. Replaces what was there."""
        with self._tx():
            self._db.execute("DELETE FROM bays")
            for r in rows:
                sku = str(r["sku"]).strip().lower()
                self._db.execute("INSERT INTO bays VALUES (%s, %s, %s, %s, %s) ON CONFLICT (sku, system_id, location_id) DO UPDATE SET quantity = bays.quantity + excluded.quantity",
                                 (sku, r.get("systemId") or "DEFAULT", r.get("locationId") or "DEFAULT", int(r.get("quantity") or 0),
                                  r.get("status") or "AVAILABLE"))
                self._db.execute("INSERT INTO items (sku, name, channel) VALUES (%s, %s, %s) ON CONFLICT (sku) DO UPDATE SET "
                                 "name = coalesce(excluded.name, items.name), channel = coalesce(excluded.channel, items.channel)",
                                 (sku, r.get("name"), r.get("channel")))
            return len(rows)

    # ---- runs and fencing ---------------------------------------------------------------------------------------------------

    def _open_run(self):
        return self._one("SELECT * FROM runs WHERE state != 'stopped' ORDER BY id DESC LIMIT 1")

    def _check_epoch(self, epoch):
        if epoch is None:
            return
        latest = self._one("SELECT max(epoch) AS e FROM runs")["e"]
        if latest is not None and epoch != latest:
            raise ConflictError(f"Epoch {epoch} is stale: the current run is at epoch {latest}.")

    def _run_out(self, run) -> dict:
        code = f"RUN_{run['id']:04d}"
        in_flight = [r["id"] for r in self._all(f"SELECT id FROM missions WHERE run_code = %s AND NOT (status = ANY(%s))",
                                                code, list(TERMINAL | {"pending"}))]
        return {"runId": code, "state": run["state"], "epoch": run["epoch"], "manifestSha256": run["manifest"], "sceneSha256": run["scene"],
                "createdAt": _iso(run["created_at"]), "inFlightMissions": in_flight}

    def current_run(self) -> dict | None:
        with self._tx():
            run = self._open_run()
            return self._run_out(run) if run else None

    def create_run(self, manifest_sha256: str, scene_sha256: str) -> dict:
        with self._tx():
            if self._open_run() is not None:
                raise ConflictError("A run is already open. Stop it before initializing another.")
            epoch = (self._one("SELECT max(epoch) AS e FROM runs")["e"] or 0) + 1
            self._db.execute("INSERT INTO runs (state, epoch, manifest, scene, created_at) VALUES ('ready', %s, %s, %s, %s)",
                             (epoch, manifest_sha256, scene_sha256, _now()))
            return self._run_out(self._open_run())

    def run_action(self, action: str) -> dict:
        with self._tx():
            if action not in RUN_MOVES:
                raise LedgerError(f"Unknown run action {action}.")
            run = self._open_run()
            if run is None:
                raise LedgerError("No open run. Initialize one first.")
            allowed, target = RUN_MOVES[action]
            if run["state"] not in allowed:
                raise ConflictError(f"Cannot {action} a run that is {run['state']}.")
            self._set("runs", "id", run["id"], state=target)
            return self._run_out(self._one("SELECT * FROM runs WHERE id = %s", run["id"]))

    def record_effect(self, key: str, mission_id: int | None, kind: str, epoch: int) -> dict:
        with self._tx():
            run = self._open_run()
            if run is None:
                raise ConflictError("No open run to record the effect in.")
            self._check_epoch(epoch)
            self._db.execute("INSERT INTO effects VALUES (%s, %s, %s, %s, %s, NULL) ON CONFLICT DO NOTHING", (key, run["id"], mission_id, kind, epoch))
            return _effect_out(self._one("SELECT * FROM effects WHERE key = %s", key))

    def verify_effect(self, key: str, observed: bool) -> dict:
        with self._tx():
            if self._one("SELECT 1 FROM effects WHERE key = %s", key) is None:
                raise LedgerError(f"No effect {key}.")
            self._set("effects", "key", key, observed=bool(observed))
            return _effect_out(self._one("SELECT * FROM effects WHERE key = %s", key))

    # ---- missions -----------------------------------------------------------------------------------------------------------

    def _mission(self, mission_id):
        try:
            found = self._one("SELECT * FROM missions WHERE id = %s", int(mission_id))
        except (TypeError, ValueError):
            found = None
        if found is None:
            raise LedgerError(f"No mission {mission_id}.")
        return found

    def mission(self, mission_id: str) -> dict:
        with self._tx():
            return _mission_out(self._mission(mission_id))

    def status(self) -> dict | None:
        """The most recently updated mission."""
        with self._tx():
            found = self._one("SELECT * FROM missions ORDER BY updated_at DESC, id DESC LIMIT 1")
            return _mission_out(found) if found else None

    def next_mission(self) -> dict | None:
        return self._claim(None)

    def claim_order(self, order_id: str) -> dict | None:
        return self._claim(str(order_id).strip().upper())

    def _claim(self, order_code):
        """The oldest pending mission (of one order, if given) of an order still open or committed. None when there is none or an
        open run is not running."""
        with self._tx():
            run = self._open_run()
            if run is not None and run["state"] != "running":
                return None
            where = " AND m.order_code = %s" if order_code else ""
            found = self._one("SELECT m.* FROM missions m JOIN orders o ON o.code = m.order_code WHERE m.status = 'pending' AND "
                              f"o.commitment IN ('open', 'committed'){where} ORDER BY m.id LIMIT 1", *([order_code] if order_code else []))
            if found is None:
                return None
            fields = {"status": "mission_claimed", "updated_at": _now()}
            if run is not None:
                fields |= {"run_code": f"RUN_{run['id']:04d}", "epoch": run["epoch"]}
            self._set("missions", "id", found["id"], **fields)
            self._progress(self._order(found["order_code"]), 1)  # Preparing
            self._log(found["load_id"], "mission_claimed", mission=found["id"], run=fields.get("run_code"))
            return _mission_out(self._mission(found["id"]))

    def update_mission(self, mission_id: str, payload: dict) -> dict:
        status = str(payload.get("status") or "")
        with self._tx():
            if not STATUS.fullmatch(status):
                raise LedgerError("Check the request: status must be a lower_case word such as carton_ready.")
            mission = self._mission(mission_id)
            order = self._order(mission["order_code"])
            self._check_epoch(payload.get("epoch"))
            report = {k: v for k, v in payload.items() if k not in ("status", "error")} or None
            if mission["status"] == status:  # a retry of a report that was already accepted
                self._set("missions", "id", mission["id"], report=_json(report or mission["report"]))
                return _mission_out(self._mission(mission["id"]))
            if mission["status"] in TERMINAL:
                raise ConflictError(f"Mission {mission['id']} is already {mission['status']}.")
            if status == "pending":
                raise ConflictError("A claimed mission cannot go back to pending.")
            if status == "pickup_complete":
                if order["commitment"] in ("cancelling", "cancelled"):
                    raise ConflictError(f"{order['code']} is being cancelled: do not pick it up.")
                self._commit(order)
            fields = {"status": status, "error": payload.get("error"), "report": _json(report), "updated_at": _now()}
            if payload.get("runId"):
                fields["run_code"] = str(payload["runId"])[:20]
            if payload.get("epoch") is not None:
                fields["epoch"] = payload["epoch"]
            self._set("missions", "id", mission["id"], **fields)
            self._log(mission["load_id"], status, mission=mission["id"])
            return _mission_out(self._mission(mission["id"]))

    def _commit(self, order):
        # shortcut: committed here and told to the shop afterwards; WS.3 makes the shop's commit answer first, so a cancel cannot slip in
        if order["commitment"] != "committed":
            self._set("orders", "code", order["code"], commitment="committed")
            self._tell("commit", order["code"])

    # ---- slots and loads ----------------------------------------------------------------------------------------------------

    def _load(self, code):
        load = self._one("SELECT l.*, o.lines FROM loads l JOIN orders o ON o.code = l.order_code WHERE l.id = %s", code)
        if load is None:
            raise LedgerError(f"No load {code}.")
        return load

    def _slot(self, port):
        slot = self._one("SELECT * FROM slots WHERE port = %s", port)
        if slot is None:
            raise LedgerError(f"No slot {port}. Sync the scene's ports first.")
        return slot

    def _mission_status(self, load_id):
        row = self._one("SELECT status FROM missions WHERE load_id = %s ORDER BY id DESC LIMIT 1", load_id)
        return row["status"] if row else None

    def slots(self) -> list[dict]:
        with self._tx():
            return [_slot_out(s) for s in self._all("SELECT * FROM slots ORDER BY port")]

    def loads(self) -> list[dict]:
        with self._tx():
            return [_load_out(l, self._mission_status(l["id"])) for l in self._all(
                "SELECT l.*, o.lines FROM loads l JOIN orders o ON o.code = l.order_code ORDER BY l.id")]

    def sync_slots(self, ports: list[dict]) -> list[dict]:
        """Register the scene's ports. A port already known keeps its state: only its role and system are updated."""
        with self._tx():
            for item in ports:
                port = str(item.get("port") or "").strip()
                if not port or len(port) > 40:
                    raise LedgerError("Check the request: every port needs a name of up to 40 characters.")
                slot = self._one("SELECT * FROM slots WHERE port = %s", port)
                if slot is None:
                    self._db.execute("INSERT INTO slots VALUES (%s, %s, %s, 'empty', NULL, NULL, false, NULL)",
                                     (port, str(item.get("role") or ""), str(item.get("system") or "")))
                else:
                    self._set("slots", "port", port, role=str(item.get("role") or slot["role"]), system=str(item.get("system") or slot["system"]))
            return [_slot_out(s) for s in self._all("SELECT * FROM slots ORDER BY port")]

    def slot_reserve(self, port: str, load_id: str, vehicle: str | None = None, epoch: int | None = None) -> dict:
        return self._slot_action(port, "reserve", load_id, vehicle, epoch)

    def slot_spawn(self, port: str, load_id: str, epoch: int | None = None) -> dict:
        return self._slot_action(port, "spawn", load_id, None, epoch)

    def slot_departure(self, port: str, load_id: str, vehicle: str, epoch: int | None = None) -> dict:
        return self._slot_action(port, "departure", load_id, vehicle, epoch)

    def slot_placement(self, port: str, load_id: str, vehicle: str, epoch: int | None = None) -> dict:
        return self._slot_action(port, "placement", load_id, vehicle, epoch)

    def _slot_action(self, port, action, code, vehicle, epoch):
        """reserve, spawn, departure, placement: one leg of a load through the port ledger. Each is safe to retry."""
        with self._tx():
            self._check_epoch(epoch)
            if not code:
                raise LedgerError("Check the request: loadId is required.")
            load = self._load(code)
            order = self._order(load["order_code"])
            slot = self._slot(port)
            held = slot["load_id"] == code
            if action == "reserve":
                if held and slot["state"] in ("reserved", "occupied"):
                    return _slot_out(slot)
                if load["state"] not in LIVE or order["commitment"] in ("cancelling", "cancelled"):
                    raise ConflictError(f"{code} is {load['state']} and its order is {order['commitment']}: nothing to reserve for.")
                if slot["state"] != "empty" or slot["blocked"]:
                    raise ConflictError(_busy(slot))
                self._set("slots", "port", port, state="reserved", load_id=code, vehicle=vehicle)
            elif action == "spawn":
                if held and slot["state"] == "occupied":
                    return _slot_out(slot)
                if not (held and slot["state"] == "reserved") or load["state"] != "planned":
                    raise ConflictError(f"{code} can only be created at {port} while it is planned and the slot is reserved for it ({_busy(slot)}).")
                self._set("slots", "port", port, state="occupied")
                self._set("loads", "id", code, state="placed", location=port)
            elif action == "departure":
                if not (held and slot["state"] == "occupied"):
                    if load["state"] in ("in_transit", "at_shipping", "cancelled") and not held:
                        return _slot_out(slot)  # already left
                    raise ConflictError(f"{code} is not at {port} ({_busy(slot)}).")
                self._set("slots", "port", port, state="empty", load_id=None, vehicle=None)
                if load["state"] == "placed":
                    self._set("loads", "id", code, state="in_transit", location=None, vehicle=vehicle)
            elif action == "placement":
                if held and slot["state"] == "occupied":
                    return _slot_out(slot)
                if not (held and slot["state"] == "reserved"):
                    raise ConflictError(f"{port} is not reserved for {code} ({_busy(slot)}).")
                if load["state"] != "in_transit":
                    raise ConflictError(f"{code} is {load['state']}" + (f" at {load['location']}" if load["location"] else "")
                                        + ": it has not left its source.")
                self._set("slots", "port", port, state="occupied", vehicle=vehicle)
                self._set("loads", "id", code, state="placed", location=port, vehicle=None)
                if port == "PACKING_OUT":
                    self._progress(order, 2)  # Packed
            else:
                raise LedgerError(f"Unknown slot action {action}.")
            self._log(code, f"slot_{action}", port=port, vehicle=vehicle)
            return _slot_out(self._slot(port))

    def mark_unknown(self, port: str, reason: str) -> dict:
        with self._tx():
            self._slot(port)
            self._set("slots", "port", port, state="unknown", note=(reason or "")[:200])
            return _slot_out(self._slot(port))

    def slot_block(self, port: str, on: bool, reason: str = "") -> dict:
        """A station out of service takes no new reservation and starts nothing (V8 slide 18); what stands there stays there. It comes
        back only when it is known what stands there."""
        with self._tx():
            slot = self._slot(port)
            if not on and slot["state"] == "unknown":
                raise ConflictError(f"{port} is not reconciled: say first what stands there.")
            self._set("slots", "port", port, blocked=bool(on), note=(reason or "")[:200] or None)
            self._log(port, "slot_blocked" if on else "slot_unblocked", reason=reason)
            return _slot_out(self._slot(port))

    def reconcile_slot(self, port: str, observed: str, load_id: str | None = None) -> dict:
        """An operator looked at the port: it is empty, or holds the named load."""
        with self._tx():
            self._slot(port)
            if observed == "empty":
                self._set("slots", "port", port, state="empty", load_id=None, vehicle=None, note=None)
            elif observed == "occupied" and load_id:
                load = self._one("SELECT * FROM loads WHERE id = %s", load_id)
                if load is None or load["state"] not in LIVE:
                    raise ConflictError(f"{load_id} is not a live load.")
                self._set("slots", "port", port, state="occupied", load_id=load_id, vehicle=None, note=None)
                self._set("loads", "id", load_id, state="placed", location=port)
            else:
                raise LedgerError("Check the request: observed must be empty, or occupied with a loadId.")
            return _slot_out(self._slot(port))

    def load_receipt(self, code: str, location: str, run_id: str | None = None, epoch: int | None = None) -> dict:
        """The load reached its handoff port (cartons SHIPPING_IN, pallets OUTBOUND_PALLET or OUTBOUND_PALLET_2): the order is ready for dispatch."""
        with self._tx():
            self._check_epoch(epoch)
            load = self._load(code)
            order = self._order(load["order_code"])
            if load["state"] == "at_shipping":
                if load["location"] != location:
                    raise ConflictError(f"{code} was already received at {load['location']}.")
                return _load_out(load, self._mission_status(code))
            if location not in HANDOFF[load["kind"]]:
                raise ConflictError(f"A {load['kind']} is received at {' or '.join(HANDOFF[load['kind']])}, not {location}.")
            if order["commitment"] in ("cancelling", "cancelled"):
                raise ConflictError(f"{order['code']} is {order['commitment']}.")
            slot = self._one("SELECT * FROM slots WHERE port = %s", location)
            if slot is not None and not (slot["state"] == "occupied" and slot["load_id"] == code):
                raise ConflictError(f"{code} is not placed at {location} ({_busy(slot)}).")
            self._set("loads", "id", code, state="at_shipping", location=location, vehicle=None, received_at=_now())
            self._commit(order)
            self._progress(self._order(order["code"]), 3)  # Ready for dispatch
            self._log(code, "load_at_shipping" if load["kind"] == "carton" else "load_at_outbound", port=location, run=run_id)
            return _load_out(self._load(code), self._mission_status(code))

    def discard_load(self, load_id: str, epoch: int | None = None) -> dict:
        """The warehouse removed the scene object of a load whose order is being cancelled; the cancel completes when no load is left."""
        with self._tx():
            self._check_epoch(epoch)
            load = self._load(load_id)
            order = self._order(load["order_code"])
            if load["state"] == "cancelled":
                return _load_out(load, self._mission_status(load_id))
            if order["commitment"] != "cancelling":
                raise ConflictError(f"{order['code']} is {order['commitment']}, not being cancelled: its load is kept.")
            self._drop(load)
            if not self._one(f"SELECT 1 FROM loads WHERE order_code = %s AND state = ANY(%s)", order["code"], list(LIVE)):
                self._cancel_now(order, tell=True)
            return _load_out(self._load(load_id), self._mission_status(load_id))

    def journey(self, code: str) -> list[dict]:
        with self._tx():
            events = self._all("SELECT * FROM journey WHERE code = %s ORDER BY id", code)
            if not events:
                raise LedgerError(f"Nothing has happened to {code}.")
            return [{"event": e["event"], "at": _iso(e["at"]), "detail": _load_json(e["detail"])} for e in events]

    # ---- transports ---------------------------------------------------------------------------------------------------------

    def _transport(self, code):
        found = self._one("SELECT * FROM transports WHERE id = %s", _number(code, "TR", "transport"))
        if found is None:
            raise LedgerError(f"No transport {code}.")
        return found

    def transports(self) -> list[dict]:
        with self._tx():
            return [_transport_out(t) for t in self._all("SELECT * FROM transports ORDER BY id")]

    def request_replenishment(self, sku: str, qty: int, source: str, system_id: str, location_id: str) -> dict:
        """Move stock from a storage bay towards the Stingray buffer; the units are in transit until accepted or aborted. Sellable stock
        is the shop's and does not change: the units stay in the warehouse."""
        with self._tx():
            return self._replenish(sku.strip().lower(), qty, source, system_id, location_id)

    def _replenish(self, sku, qty, source, system_id, location_id):
        bay = self._one("SELECT * FROM bays WHERE sku = %s AND system_id = %s AND location_id = %s", sku, system_id, location_id)
        if bay is None:
            raise LedgerError(f"{sku} has no stock at {system_id}/{location_id}.")
        if bay["quantity"] < qty:
            raise ConflictError(f"Only {bay['quantity']} of {sku} can leave {system_id}/{location_id}.")
        self._set_bay(bay, bay["quantity"] - qty)
        cursor = self._db.execute("INSERT INTO transports (kind, state, source, sku, qty, system_id, location_id, created_at) "
                                  "VALUES ('replenishment', 'requested', %s, %s, %s, %s, %s, %s) RETURNING id", (source, sku, qty, system_id, location_id, _now()))
        code = f"TR_{cursor.fetchone()['id']:04d}"
        self._log(code, "requested", sku=sku, qty=qty, source=source)
        return _transport_out(self._transport(code))

    def request_trolley(self, order_ids: list[str]) -> dict:
        """Put open retail orders on one trolley, all or none. They are held here; the shop hears commit when the trolley is accepted."""
        with self._tx():
            codes = sorted({str(c).strip().upper() for c in order_ids})
            if not codes:
                raise LedgerError("Check the request: orderIds must name at least one order.")
            orders = [self._order(c) for c in codes]
            refused = [o["code"] for o in orders if o["channel"] != "retail" or o["commitment"] != "open"]
            if refused:
                raise ConflictError(f"{', '.join(refused)} cannot go on a trolley: only open retail orders can.")
            for order in orders:
                self._set("orders", "code", order["code"], commitment="committed")
                self._log(order["code"], "on_trolley")
            cursor = self._db.execute("INSERT INTO transports (kind, state, source, qty, order_ids, created_at) "
                                      "VALUES ('trolley', 'requested', 'SORTING_OUT', %s, %s, %s) RETURNING id", (len(codes), _json(codes), _now()))
            code = f"TR_{cursor.fetchone()['id']:04d}"
            self._log(code, "requested", orders=codes)
            return _transport_out(self._transport(code))

    def accept_transport(self, code: str, location: str) -> dict:
        with self._tx():
            t = self._transport(code)
            if t["state"] == "accepted" and t["destination"] == location:
                return _transport_out(t)
            if t["state"] != "requested":
                raise ConflictError(f"{code} is already {t['state']}.")
            if t["kind"] == "replenishment":
                self._put(t["sku"], t["qty"], "STINGRAY", location)
            elif t["source"] == "SORTING_OUT":  # the buffer -> dock trip carries orders the shop already committed
                for order_code in (t["order_ids"] or []):
                    self._tell("commit", order_code)
            self._set("transports", "id", t["id"], state="accepted", destination=location)
            self._log(code, "accepted", port=location)
            return _transport_out(self._transport(code))

    def release_trolley(self, code: str) -> dict:
        """A full trolley waiting in the buffer goes on to the truck dock (V8 slide 09), under the same ID."""
        with self._tx():
            t = self._transport(code)
            if t["kind"] != "trolley" or (t["state"], t["source"]) != ("requested", "TROLLEY_STAGING"):  # else: asked before
                if t["kind"] != "trolley" or (t["state"], t["destination"]) != ("accepted", "TROLLEY_STAGING"):
                    raise ConflictError(f"{code} is not a trolley waiting at TROLLEY_STAGING.")
                self._set("transports", "id", t["id"], state="requested", source="TROLLEY_STAGING", destination=None)
                self._log(code, "released", port="TROLLEY_STAGING")
            return _transport_out(self._transport(code))

    def dispatch_trolley(self, code: str) -> dict:
        """The truck took the full trolley and left an empty one, which goes back to the sorter. Returns the empty trolley's transport."""
        with self._tx():
            t = self._transport(code)
            if t["state"] != "dispatched":
                if t["kind"] != "trolley" or (t["state"], t["destination"]) != ("accepted", "TROLLEY_DISPATCH"):
                    raise ConflictError(f"{code} is not a trolley waiting at TROLLEY_DISPATCH.")
                self._set("transports", "id", t["id"], state="dispatched")
                self._log(code, "dispatched", port="TROLLEY_DISPATCH")
                self._db.execute("INSERT INTO transports (kind, state, source, location_id, created_at) VALUES "
                                 "('empty_trolley', 'requested', 'TROLLEY_DISPATCH', %s, %s)", (code, _now()))
            # location_id names the full trolley it was exchanged for, so asking twice finds the same empty one
            return _transport_out(self._one("SELECT * FROM transports WHERE kind = 'empty_trolley' AND location_id = %s", code))

    def abort_transport(self, code: str) -> dict:
        """The move is called off: replenished units go back where they came from, trolley orders become cancellable again."""
        with self._tx():
            t = self._transport(code)
            if t["state"] == "aborted":
                return _transport_out(t)
            if t["state"] != "requested":
                raise ConflictError(f"{code} is already {t['state']}.")
            if t["kind"] == "trolley" and t["source"] != "SORTING_OUT":
                raise ConflictError(f"{code} has left the sorter: its orders are committed.")
            if t["kind"] == "replenishment":
                self._put(t["sku"], t["qty"], t["system_id"], t["location_id"])
            else:
                for order_code in (t["order_ids"] or []):
                    order = self._order(order_code)
                    loads = self._all("SELECT state FROM loads WHERE order_code = %s", order_code)
                    if order["commitment"] == "committed" and all(l["state"] in LIVE for l in loads):
                        self._set("orders", "code", order_code, commitment="open")
            self._set("transports", "id", t["id"], state="aborted")
            self._log(code, "aborted")
            return _transport_out(self._transport(code))

    # ---- returns ------------------------------------------------------------------------------------------------------------

    def returns(self) -> list[dict]:
        with self._tx():
            return [_return_out(r) for r in self._all("SELECT * FROM returns ORDER BY code")]

    def decide_return(self, code: str, outcome: str, reason: str | None = None) -> dict:
        """After inspection. accepted: the units go back into a bay; uncertain: quarantine; rejected: nothing comes back. Decided
        once; the same outcome again is a retry. The shop hears the outcome (it restocks and refunds)."""
        with self._tx():
            found = self._one("SELECT * FROM returns WHERE code = %s", str(code).strip().upper())
            if found is None:
                raise LedgerError(f"No return {code}.")
            if found["state"] == outcome:
                return _return_out(found)
            if found["state"] != "requested":
                raise ConflictError(f"{found['code']} was already {found['state']}.")
            if outcome not in ("accepted", "rejected", "uncertain"):
                raise LedgerError("Check the request: outcome is accepted, rejected or uncertain.")
            for line in found["lines"]:
                sku = str(line["sku"]).strip().lower()
                if outcome == "accepted":
                    self._put(sku, line["qty"])
                elif outcome == "uncertain":
                    self._db.execute("INSERT INTO items (sku) VALUES (%s) ON CONFLICT DO NOTHING", (sku,))
                    self._db.execute("UPDATE items SET quarantined = quarantined + %s WHERE sku = %s", (line["qty"], sku))
            self._set("returns", "code", found["code"], state=outcome, reason=reason)
            self._log(found["code"], outcome, reason=reason)
            self._tell("return_outcome", found["code"], outcome=outcome, reason=reason)
            return _return_out(self._one("SELECT * FROM returns WHERE code = %s", found["code"]))

    # ---- stock and reconciliation -------------------------------------------------------------------------------------------

    def stock(self) -> list[dict]:
        """Per SKU: available in bays, reserved (ordered, not yet shipped), in transit (replenishment), quarantined, and their total."""
        with self._tx():
            reserved: dict[str, int] = {}
            for o in self._all(f"SELECT o.lines FROM orders o JOIN loads l ON l.order_code = o.code WHERE o.commitment != 'cancelled' "
                               "AND l.state = ANY(%s)", list(LIVE)):
                for line in o["lines"]:
                    reserved[line["sku"]] = reserved.get(line["sku"], 0) + line["qty"]
            moving = {r["sku"]: r["q"] for r in self._all("SELECT sku, sum(qty) AS q FROM transports WHERE kind = 'replenishment' AND "
                                                          "state = 'requested' GROUP BY sku")}
            available = {r["sku"]: r["q"] for r in self._all("SELECT sku, sum(quantity) AS q FROM bays WHERE upper(status) = 'AVAILABLE' "
                                                             "GROUP BY sku")}
            rows = []
            for item in self._all("SELECT * FROM items ORDER BY sku"):
                sku = item["sku"]
                a, r, m, q = available.get(sku, 0), reserved.get(sku, 0), moving.get(sku, 0), item["quarantined"] or 0
                rows.append({"sku": sku, "name": item["name"], "available": a, "reserved": r, "inTransit": m, "quarantined": q,
                             "total": a + r + m + q})
            return rows

    def reconciliation(self) -> dict:
        """Cross-checks of the ledger. `ok` is true when no issue is found."""
        with self._tx():
            issues: list[str] = []
            for bay in self._all("SELECT * FROM bays WHERE quantity < 0"):
                issues.append(f"{bay['sku']}: negative stock ({bay['quantity']}) at {bay['system_id']}/{bay['location_id']}")
            for item in self._all("SELECT * FROM items WHERE quarantined < 0"):
                issues.append(f"{item['sku']}: negative quarantine ({item['quarantined']})")
            loads = {l["id"]: l for l in self._all("SELECT * FROM loads")}
            slots = {s["port"]: s for s in self._all("SELECT * FROM slots")}
            for s in slots.values():
                load = loads.get(s["load_id"]) if s["load_id"] else None
                if s["state"] == "occupied" and (load is None or load["location"] != s["port"] or load["state"] not in ("placed", "at_shipping")):
                    issues.append(f"{s['port']} is occupied by {s['load_id']}, but that load is not there")
                if s["state"] == "reserved" and (load is None or load["state"] not in LIVE):
                    issues.append(f"{s['port']} is reserved for {s['load_id']}, which is not a live load")
            for l in loads.values():
                if l["state"] == "placed" and l["location"] in slots and slots[l["location"]]["load_id"] != l["id"]:
                    issues.append(f"{l['id']} is placed at {l['location']}, but the slot does not hold it")
            for l in self._all(f"SELECT l.* FROM loads l JOIN orders o ON o.code = l.order_code WHERE o.commitment = 'cancelled' "
                               "AND l.state = ANY(%s)", list(LIVE)):
                issues.append(f"{l['id']} is still {l['state']}, but its order is cancelled")
            for m in self._all(f"SELECT m.* FROM missions m JOIN orders o ON o.code = m.order_code WHERE o.commitment = 'cancelled' "
                               "AND NOT (m.status = ANY(%s))", list(TERMINAL)):
                issues.append(f"mission {m['id']} is {m['status']}, but its order is cancelled")
            return {"ok": not issues, "issues": issues, "checkedAt": _now()}

    # ---- route revisions ----------------------------------------------------------------------------------------------------

    def route_history(self) -> list[dict]:
        with self._tx():
            return [_revision_out(r, network=False) for r in self._all("SELECT * FROM routes ORDER BY number DESC")]

    def active_route(self) -> dict | None:
        with self._tx():
            found = self._one("SELECT * FROM routes WHERE status = 'active'")
            return _revision_out(found) if found else None

    def route_revision(self, number: int) -> dict:
        with self._tx():
            return _revision_out(self._revision(number))

    def save_route(self, network: dict, network_hash: str, note: str | None = None) -> dict:
        with self._tx():
            if not isinstance(network.get("nodes"), list) or not isinstance(network.get("edges"), list):
                raise LedgerError("Check the request: network needs nodes and edges lists.")
            same = self._one("SELECT * FROM routes WHERE network_hash = %s AND status != 'retired'", network_hash)
            if same is not None:
                return _revision_out(same)
            number = (self._one("SELECT max(number) AS n FROM routes")["n"] or 0) + 1
            self._db.execute("INSERT INTO routes VALUES (%s, 'draft', %s, %s, %s, NULL, %s)", (number, _json(network), network_hash, note, _now()))
            return _revision_out(self._revision(number))

    def _revision(self, number):
        found = self._one("SELECT * FROM routes WHERE number = %s", int(number))
        if found is None:
            raise LedgerError(f"No route revision {number}.")
        return found

    def validate_route(self, number: int, network_hash: str, passed: bool, issues: list) -> dict:
        with self._tx():
            revision = self._revision(number)
            if revision["network_hash"] != network_hash:
                raise ConflictError(f"Revision {number} has a different network than the one validated.")
            if revision["status"] != "draft":
                raise ConflictError(f"Revision {number} is {revision['status']}; only a draft is validated.")
            self._set("routes", "number", revision["number"], validation=_json({"passed": passed, "issues": issues, "at": _iso(_now())}))
            return _revision_out(self._revision(number))

    GATES = ("Full footprint clear", "Reservation released", "State reconciled")

    def activate_route(self, number: int, gates: list[dict], areas: list[str] | None = None) -> dict:
        """Switch the active graph (wireframe R08) on the FMS's evidence that the affected areas are clear: every one of the three gates
        passed (a timeout or a pause proves nothing). Recorded as an event, and the current saved setup now restores this revision."""
        with self._tx():
            revision = self._revision(number)
            if revision["status"] == "active":
                return _revision_out(revision)
            if revision["status"] != "draft" or not (_load_json(revision["validation"]) or {}).get("passed"):
                raise ConflictError(f"Revision {number} must be a draft that passed validation.")
            passed = {g.get("name") for g in gates if g.get("ok") is True}
            missing = [name for name in self.GATES if name not in passed]
            if missing:
                why = "; ".join(g.get("detail") or g["name"] for g in gates if g.get("name") in missing and g.get("detail"))
                raise ConflictError(f"Activation gate not passed: {', '.join(missing)}" + (f" ({why})" if why else "") + ".")
            previous = self._one("SELECT number FROM routes WHERE status = 'active'")
            self._db.execute("UPDATE routes SET status = 'retired' WHERE status = 'active'")
            self._set("routes", "number", revision["number"], status="active")
            setup = self._one("SELECT number FROM configurations ORDER BY number DESC LIMIT 1")
            if setup is not None:
                self._db.execute("UPDATE configurations SET route_number = %s WHERE number = %s", (revision["number"], setup["number"]))
            self._log(f"route r{number}", "activated", previous=previous and previous["number"], areas=list(areas or []), gates=gates,
                      configuration=setup and setup["number"])
            return _revision_out(self._revision(number))

    def route_event(self, number: int, event: str, **detail) -> None:
        """Keep a revision's activation request, cancellation and guided test results with it (R07, R08)."""
        with self._tx():
            self._revision(number)
            self._log(f"route r{number}", event, **detail)

    def route_events(self, number: int) -> list[dict]:
        with self._tx():
            return [{"event": e["event"], "at": _iso(e["at"]), "detail": _load_json(e["detail"])}
                    for e in self._all("SELECT * FROM journey WHERE code = %s ORDER BY id", f"route r{int(number)}")]

    # ---- saved setups (configurations) --------------------------------------------------------------------------------------

    def save_configuration(self, profile: dict | None = None, note: str | None = None) -> dict:
        """A new saved setup: the active route revision and the traffic profile. Reload restores the newest one."""
        with self._tx():
            active = self._one("SELECT number FROM routes WHERE status = 'active'")
            number = (self._one("SELECT max(number) AS n FROM configurations")["n"] or 0) + 1
            self._db.execute("INSERT INTO configurations VALUES (%s, %s, %s, %s, %s)",
                             (number, active and active["number"], _json(profile or {}), note, _now()))
            return _configuration_out(self._one("SELECT * FROM configurations WHERE number = %s", number))

    def configurations(self) -> list[dict]:
        with self._tx():
            return [_configuration_out(c) for c in self._all("SELECT * FROM configurations ORDER BY number DESC")]

    def current_configuration(self) -> dict | None:
        with self._tx():
            found = self._one("SELECT * FROM configurations ORDER BY number DESC LIMIT 1")
            return _configuration_out(found) if found else None

    # ---- demo work ----------------------------------------------------------------------------------------------------------

    def seed_demo(self, retail: int = 2, bulk: int = 1, replenishments: int = 2) -> dict:
        """Replenishment requests so a run has forklift work. Orders come from the order source (the shop or a scenario), not here."""
        made: dict[str, list] = {"orders": [], "transports": [], "skipped": []}
        if retail > 0 or bulk > 0:
            made["skipped"].append("orders come from the order source, not from demo seeding")
        with self._tx():
            for i in range(max(replenishments, 0)):  # one from each source in turn, or from the other one when only that has stock
                found = next(((source, bay) for source, system, location in (PALLET_SOURCES[i % 2], PALLET_SOURCES[i % 2 - 1])
                              if (bay := self._pallet_stock(system, location)) is not None), None)
                if found is None:
                    made["skipped"].append("no ASRS, inbound or bulk stock to replenish from")
                    break
                source, bay = found
                made["transports"].append(self._replenish(bay["sku"], min(5, bay["quantity"]), source, bay["system_id"], bay["location_id"])["id"])
        return made

    def _pallet_stock(self, system, location):
        """The fullest bay of `system`. If it has none, up to 20 units of the best-stocked bulk item move there: the total stays the same."""
        stocked = "SELECT b.* FROM bays b JOIN items i ON i.sku = b.sku WHERE b.quantity > 0 AND upper(b.status) = 'AVAILABLE' {} ORDER BY b.quantity DESC LIMIT 1"
        here = self._one(stocked.format("AND upper(b.system_id) LIKE %s"), f"%{system}%")
        if here is not None:
            return here
        spare = self._one(stocked.format("AND i.channel = 'bulk'"))
        if spare is None:
            return None
        units = min(20, spare["quantity"])
        self._set_bay(spare, spare["quantity"] - units)
        self._put(spare["sku"], units, system, location)
        return self._one(stocked.format("AND upper(b.system_id) LIKE %s"), f"%{system}%")


def _busy(slot) -> str:
    return f"{slot['port']} is {slot['state']}" + (f" by {slot['load_id']}" if slot["load_id"] else "") + (" and blocked" if slot["blocked"] else "")


def _effect_out(e) -> dict:
    return {"key": e["key"], "missionId": e["mission_id"], "kind": e["kind"], "epoch": e["epoch"],
            "observed": None if e["observed"] is None else bool(e["observed"])}


def _mission_out(m) -> dict:
    """The simulator's last report (vehicle, origin, destination, progress, poses...) with the ledger's own fields on top."""
    return {**(_load_json(m["report"]) or {}), "missionId": m["id"], "orderId": m["order_code"], "cartonId": m["load_id"],
            "status": m["status"], "runId": m["run_code"], "epoch": m["epoch"], "error": m["error"]}


def _slot_out(s) -> dict:
    return {"port": s["port"], "role": s["role"], "system": s["system"], "state": s["state"], "loadId": s["load_id"], "vehicle": s["vehicle"],
            "blocked": bool(s["blocked"]), "note": s["note"]}


CARTONS_PER_BATCH = 4  # one retail order travels as one batch of four cartons (owner, 2026-12-22; V8 slides 08 and 16)


def _contents(load) -> list[dict]:
    """What a load holds, from its order's lines (they never change, so the carton IDs are stable): a pallet the lines themselves, a retail
    load its units dealt over four cartons in line order. An order of fewer than four units fills that many cartons, none is empty."""
    lines = load["lines"]
    if load["kind"] != "carton":
        return [dict(line) for line in lines]
    total = sum(line["qty"] for line in lines)
    count, rows = min(CARTONS_PER_BATCH, total), []
    for k in range(count):
        first, last = k * total // count, (k + 1) * total // count
        start = 0
        for line in lines:
            qty = min(last, start + line["qty"]) - max(first, start)
            if qty > 0:
                rows.append({"carton": f"{load['id']}_{k + 1}", **line, "qty": qty})
            start += line["qty"]
    return rows


def _load_out(l, mission_status=None) -> dict:
    return {"id": l["id"], "orderId": l["order_code"], "kind": l["kind"], "state": l["state"], "location": l["location"],
            "vehicle": l["vehicle"], "receivedAt": _iso(l["received_at"]), "missionStatus": mission_status, "contents": _contents(l)}


def _transport_out(t) -> dict:
    return {"id": f"TR_{t['id']:04d}", "kind": t["kind"], "state": t["state"], "source": t["source"], "destination": t["destination"],
            "sku": t["sku"], "qty": t["qty"], "systemId": t["system_id"], "locationId": t["location_id"],
            "orderIds": (t["order_ids"] or []), "createdAt": _iso(t["created_at"])}


def _return_out(r) -> dict:
    return {"id": r["code"], "orderId": r["order_code"], "lines": r["lines"], "state": r["state"], "reason": r["reason"],
            "createdAt": _iso(r["created_at"])}


def _configuration_out(c) -> dict:
    return {"number": c["number"], "routeNumber": c["route_number"], "profile": _load_json(c["profile"]) or {}, "note": c["note"],
            "createdAt": _iso(c["created_at"])}


def _revision_out(r, network: bool = True) -> dict:
    data = r["network"]
    out = {"number": r["number"], "status": r["status"], "networkHash": r["network_hash"], "note": r["note"],
           "validation": _load_json(r["validation"]), "nodes": len(data["nodes"]), "edges": len(data["edges"]), "createdAt": _iso(r["created_at"])}
    if network:
        out["network"] = data
    return out
