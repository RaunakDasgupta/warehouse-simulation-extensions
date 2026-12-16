"""Gate 0. Run with the supplied backend venv's python -B; pass --evidence FILE."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode
import uuid

import httpx
import psycopg
from dotenv import dotenv_values
from psycopg import sql
from sqlalchemy.engine import make_url
import uvicorn


def require(condition):
    if not condition:
        raise RuntimeError("gate assertion failed")


@contextmanager
def scratch(backend, report):
    # libpq environment options (notably PGSERVICE / PGHOSTADDR) must not redirect connections.
    for key in list(os.environ):
        if key.upper().startswith("PG"):
            del os.environ[key]
    source = os.environ.get("DATABASE_URL") or dotenv_values(backend / ".env", interpolate=False).get("DATABASE_URL")
    url = make_url(source)
    require(url.drivername in {"postgres", "postgresql", "postgresql+psycopg"} and not url.query)
    require(url.host in {"localhost", "127.0.0.1", "::1"} and url.username and url.password)
    host = "::1" if url.host == "::1" else "127.0.0.1"
    local = dict(host=host, port=url.port or 5432, user=url.username, password=url.password, connect_timeout=5)
    name = "gate0_storefront_" + uuid.uuid4().hex
    ident = sql.Identifier(name)
    with psycopg.connect(**local, dbname="postgres", autocommit=True) as admin:
        version, address = admin.execute("SELECT version(), host(inet_server_addr())").fetchone()
        require(address == host)
        report.update(postgres_version=version, pg_host=host, pg_port=local["port"])
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(ident))
        report["scratch_database"] = name
        oid_query = "SELECT oid FROM pg_database WHERE datname=%s"
        oid = admin.execute(oid_query, (name,)).fetchone()
        try:
            with psycopg.connect(**local, dbname=name) as check:
                require(check.execute("SELECT current_database(), host(inet_server_addr())").fetchone() == (name, host))
                report["scratch_encoding"] = check.execute("SHOW server_encoding").fetchone()[0]
            yield url.set(drivername="postgresql+psycopg", host=host, database=name).render_as_string(hide_password=False)
        finally:
            require(oid and admin.execute(oid_query, (name,)).fetchone() == oid)
            admin.execute(sql.SQL("DROP DATABASE {}").format(ident))
            report["database_absent"] = admin.execute(oid_query, (name,)).fetchone() is None
            require(report["database_absent"])


def mission_tests(backend, work, report):
    args = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "--tb=no",
            "tests/test_missions.py::test_mission_insert_failure_rolls_back_order_stock_and_payment_use",
            "tests/test_missions.py::test_checkout_and_concurrent_claim",
            "tests/test_missions.py::test_full_simulator_failure_report"]
    report["pytest_command"] = subprocess.list2cmdline(args)
    env = dict(os.environ, TMP=str(work), TEMP=str(work), TMPDIR=str(work), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONOPTIMIZE", "PYTHONPATH"):
        env.pop(key, None)
    result = subprocess.run(args, cwd=backend, env=env, capture_output=True, timeout=120)
    report["pytest_exit"] = result.returncode
    report["pytest_counts"] = re.findall(r"\b\d+ (?:passed|failed|skipped|errors?)\b", result.stdout.decode(errors="replace"))
    require(result.returncode == 0 and "5 passed" in report["pytest_counts"])


def probe_http(client, worker, report):
    def request(method, path, status, token=None, body=None):
        start = time.monotonic()
        response = client.request(method, "/api/v1" + path, json=body,
                                  headers={"Authorization": "Bearer " + token} if token else {})
        report["http"].append(dict(method=method, path=path, status=response.status_code,
                                   auth=("none" if token is None else "worker" if token == worker
                                         else "invalid" if path == sim_path else "customer"),
                                   ms=round(1000 * (time.monotonic() - start), 1)))
        require(response.status_code == status)
        return response.json() if response.content else None

    sim_path = "/simulation/orders"  # the thin order API: the only /simulation routes the shop keeps (WS.5)
    report["health"] = request("GET", "/health", 200)
    require(report["health"] == {"status": "ok", "database": "up"})
    request("GET", sim_path, 401)
    request("GET", sim_path, 401, secrets.token_urlsafe(24))
    require(request("GET", sim_path, 200, worker)["orders"] == [])
    customer = request("POST", "/auth/register", 201, body={
        "name": "Gate Probe", "email": "gate@example.test", "password": secrets.token_urlsafe(24)})["token"]
    product = request("POST", "/products", 201, body={
        "sku": "GATE-0", "name": "Probe", "category": "Test", "price": 10, "stock": 1, "channel": "retail"})
    ref = request("POST", "/payments", 200, customer, {
        "amount": 10, "currency": "INR", "card": {"number": "4242424242424242", "name": "Probe",
                                                  "expiry": "12/39", "cvc": "123"}})["ref"]
    orders = request("POST", "/orders", 201, customer, {
        "paymentRef": ref, "shipping": {"fullName": "Gate Probe", "phone": "9876543210", "line1": "1 Test Road",
                                        "city": "Pune", "state": "Maharashtra", "pin": "411001"},
        "groups": [{"channel": "retail", "items": [{"id": product["id"], "qty": 1}]}]})
    feed = request("GET", sim_path, 200, worker)
    require(len(orders) == 1 and [o["code"] for o in feed["orders"]] == [orders[0]["id"]] and not feed["orders"][0]["accepted"])
    require(feed["orders"][0]["lines"] == [{"sku": "GATE-0", "name": "Probe", "qty": 1}])
    accepted = request("POST", f"/simulation/orders/{orders[0]['id']}/accept", 200, worker)
    require(accepted["accepted"] and accepted["commitment"] == "open")
    again = request("GET", sim_path + "?" + urlencode({"since": feed["cursor"]}), 200, worker)["orders"]
    require([o["code"] for o in again] == [orders[0]["id"]] and again[0]["accepted"] and again[0]["version"] > feed["orders"][0]["version"])
    report["readback"] = {key: again[0][key] for key in ("code", "accepted", "commitment", "version")}


def serve(backend, url, worker, report):
    sys.path.insert(0, str(backend))
    from app.main import app
    from app.db.session import engine

    require(engine.url == make_url(url))
    report.update(app_version=app.version, uvicorn_version=uvicorn.__version__)
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows only; elsewhere a bound port is exclusive already
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="critical", lifespan="on"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            start = time.monotonic()
            while not server.started and thread.is_alive() and time.monotonic() - start < 30:
                time.sleep(.05)
            require(server.started)
            report["loopback_url"] = f"http://127.0.0.1:{port}"
            with httpx.Client(base_url=report["loopback_url"], trust_env=False, timeout=10) as client:
                probe_http(client, worker, report)
        finally:
            server.should_exit = True
            thread.join(30)
            require(not thread.is_alive())
    with socket.socket() as check:
        report["listener_closed"] = check.connect_ex(("127.0.0.1", port)) != 0
        require(report["listener_closed"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", type=Path, default=Path(os.environ.get("STOREFRONT_BACKEND") or Path(__file__).resolve().parents[4] / "storefront" / "backend"))
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    backend = args.backend.resolve()
    report = dict(gate=0, passed=False, http=[], backend=str(backend), command=subprocess.list2cmdline(
        [sys.executable, "-B", *sys.argv]), utc=datetime.now(timezone.utc).isoformat())
    stage = "isolation"
    try:
        require(not sys.flags.optimize)
        sys.dont_write_bytecode = True
        work = Path(__file__).parent.resolve() / ("storefront_work_" + uuid.uuid4().hex)
        work.mkdir()
        try:
            with scratch(backend, report) as url:
                worker = secrets.token_urlsafe(32)
                os.environ.update(DATABASE_URL=url, TEST_DATABASE_URL=url, SEED_DEMO_DATA="false",
                                  AUTO_CREATE_SCHEMA="true", API_PREFIX="/api/v1", SECRET_KEY=secrets.token_urlsafe(32),
                                  WAREHOUSE_MISSION_TOKEN=worker, IMPORT_SQLITE_DIR=str(work))
                stage = "rollback/concurrent claim/identity tests"
                mission_tests(backend, work, report)
                stage = "HTTP readiness and checkout/claim/readback"
                serve(backend, url, worker, report)
                stage = "cleanup"
        finally:
            shutil.rmtree(work)
            report["workdir_absent"] = not work.exists()
        report["passed"] = True
    except Exception as exc:
        report.update(blocked_stage=stage, error_type=type(exc).__name__)
    args.evidence.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Gate 0:", "PASS" if report["passed"] else f"BLOCKED ({stage})")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
