"""Dry run launcher: a full order-to-dispatch run in the real Isaac Sim app, with Nav2 and ROS 2, against a disposable database.

    C:\\storefront\\backend\\venv\\Scripts\\python.exe -B tools\\dryrun\\run.py --out DIR [--source scenario] [--retail 1 --bulk 1 --replenish 1] [--minutes 30] [--speed 2.0] [--render off]

Needs: PostgreSQL running, the Zenoh router running (pixi run zenoh), Isaac Sim closed. Makes a scratch UTF-8 database on the local
PostgreSQL (credentials from the storefront backend's .env). --source scenario (default): the extensions run the warehouse ledger in it
(WAREHOUSE_LEDGER_URL) and take orders from DIR/scenario.json, written from --retail and --bulk; no storefront. --source storefront: the
storefront API runs on it on a private port with its own mission token and keeps the ledger, as before WS.4. Then Isaac Sim through the
pixi workspace (the same ROS environment `pixi run sim` uses) with the warehouse extensions and tools/dryrun/driver.py. A heartbeat watchdog stops the whole process tree if Isaac stalls. Writes DIR/dryrun.jsonl and
DIR/dryrun-summary.json, removes the database and leaves no process behind.
"""
import argparse
import importlib.util
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path


HERE = Path(__file__).resolve().parent
EXTS = HERE.parents[2]
PIXI = Path(os.environ.get("FORKLIFT_NAV2_PIXI_WORKSPACE", r"C:\IsaacSim-ros_workspaces\jazzy_ws")) / "pixi.toml"


def load_pack():
    spec = importlib.util.spec_from_file_location("run_pack", EXTS / "warehouse.simulator" / "tools" / "acceptance" / "run_pack.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_pack"] = module
    spec.loader.exec_module(module)
    return module


def on_battery():
    """True when Windows runs on battery: it then throttles CPU and GPU, and dry run 16 ran at half speed (RTF 0.13). None if unknown."""
    try:
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("percent", ctypes.c_byte), ("system", ctypes.c_byte),
                        ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
        status = Status()
        return status.ac == 0 if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)) else None
    except (AttributeError, OSError):
        return None  # not Windows


def power(args, when):
    if on_battery():
        text = f"ON BATTERY {when}: Windows throttles CPU and GPU, so expect about half the real-time factor. Plug the PC in."
        print(text)
        with (args.out / "power.txt").open("a", encoding="utf-8") as out:
            out.write(text + "\n")


def kill_tree(pid):
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source", choices=("scenario", "storefront"), default="scenario",
                        help="scenario: the extensions' own ledger (scratch database) and a scenario file, no storefront; "
                             "storefront: the storefront API and its ledger, as before WS.4")
    parser.add_argument("--retail", type=int, default=1)
    parser.add_argument("--bulk", type=int, default=1)
    parser.add_argument("--replenish", type=int, default=1)
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--render", choices=("on", "off", "headless"), default="off",
                        help="on: normal viewport; off: window and panels, viewport not drawn; headless: no window at all")
    parser.add_argument("--speed", type=float, default=2.0, help="fleet cruise speed, m/s (scene default 1.5, gate limit 2.25)")
    parser.add_argument("--startup", type=int, default=480, help="seconds Isaac may take before the driver reports in")
    # 300: commissioning three Carters blocks Isaac's main thread (no heartbeat) for 90-115 s on the workstation (dry run 15)
    parser.add_argument("--idle", type=int, default=300, help="seconds without a heartbeat before Isaac is stopped")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    log, heartbeat = args.out / "dryrun.jsonl", args.out / "heartbeat"
    for stale in (log, heartbeat, args.out / "dryrun-summary.json", args.out / "isaac.log", args.out / "brief.txt", args.out / "stopped.txt"):
        stale.unlink(missing_ok=True)
    (args.out / "power.txt").unlink(missing_ok=True)
    power(args, "at the start")
    pack, report = load_pack(), {}
    try:
        run(args, pack, report, log, heartbeat)
    except pack.psycopg.OperationalError as error:
        print(f"POSTGRES: cannot reach PostgreSQL on 127.0.0.1 ({type(error).__name__}: {error}). Start it, then run again:")
        print(r'  & "$HOME\pgsql\bin\pg_ctl.exe" -D "$HOME\pgdata" -l "$HOME\pg.log" start')
        sys.exit(1)
    power(args, "at the end")
    print("database removed:", report.get("database_removed"))
    print("summary:", (args.out / "dryrun-summary.json").read_text() if (args.out / "dryrun-summary.json").exists() else "none written")
    if log.exists():
        try:
            from brief import brief  # the key evidence on one screen: send this instead of dryrun.jsonl
            text = brief(args.out)
        except Exception as error:
            text = f"brief failed: {error!r}; run python tools\\dryrun\\brief.py {args.out}"
        (args.out / "brief.txt").write_text(text, encoding="utf-8")
        print("\n" + text + f"\n\nbrief written to {args.out / 'brief.txt'}")


def scenario_file(args):
    """The orders a scenario run works on (warehouse.wms order_sync.ScenarioOrders): --retail cartons and --bulk pallets at the start,
    with the stock they need; replenishments come from the FMS demo seeding (--replenish)."""
    orders = [{"at": 0, "code": f"ORD_{9001 + k}", "channel": "retail", "lines": [{"sku": "R-1", "qty": 1}]} for k in range(args.retail)]
    orders += [{"at": 0, "code": f"ORD_{9101 + k}", "channel": "bulk", "lines": [{"sku": "B-1", "qty": 1}]} for k in range(args.bulk)]
    inventory = [{"sku": "R-1", "name": "Retail carton", "channel": "retail", "systemId": "AUTOSTORE", "locationId": "AS_1", "quantity": 50},
                 {"sku": "B-1", "name": "Bulk pallet", "channel": "bulk", "systemId": "ASRS", "locationId": "ASRS_BIN_1", "quantity": 20},
                 {"sku": "B-1", "name": "Bulk pallet", "channel": "bulk", "systemId": "INBOUND", "locationId": "INBOUND_LANE_1", "quantity": 20}]
    path = args.out / "scenario.json"
    path.write_text(json.dumps({"inventory": inventory, "orders": orders}, indent=1), encoding="utf-8")
    return path


def run(args, pack, report, log, heartbeat):
    with pack.scratch_database(report) as url:
        if args.source == "scenario":
            # the extensions run the warehouse ledger in this scratch database and take orders from the scenario file; no storefront
            ledger = url.replace("postgresql+psycopg://", "postgresql://", 1)
            settings = ["--/exts/warehouse.wms/orderSource=scenario", f"--/exts/warehouse.wms/scenarioFile={scenario_file(args)}",
                        # the FMS and Simulator only call their warehouse API when a URL is set: in ledger mode every call goes to the
                        # ledger, and the storefront-only reads (the shop's order and product lists) fail at once on this closed port
                        "--/exts/warehouse.wms/apiUrl=http://127.0.0.1:9/no-storefront-in-a-scenario-run"]
            launch(args, settings, {"WAREHOUSE_LEDGER_URL": ledger, "WAREHOUSE_MISSION_TOKEN": "scenario-run"}, log, heartbeat)
            return
        token = secrets.token_urlsafe(24)
        work = Path(os.environ["TEMP"]) / ("dry_" + secrets.token_hex(4))
        work.mkdir()
        os.environ.update(DATABASE_URL=url, TEST_DATABASE_URL=url, SEED_DEMO_DATA="true", AUTO_CREATE_SCHEMA="true", API_PREFIX="/api/v1",
                          SECRET_KEY=secrets.token_urlsafe(32), WAREHOUSE_MISSION_TOKEN=token, IMPORT_SQLITE_DIR=str(work))
        os.environ.pop("WAREHOUSE_LEDGER_URL", None)  # the storefront keeps the ledger in this mode
        sys.path.insert(0, str(pack.BACKEND))
        import uvicorn
        from app.main import app
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", lifespan="on"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
            thread.start()
            try:
                while not server.started and thread.is_alive():
                    time.sleep(.05)
                launch(args, [f"--/exts/warehouse.wms/apiUrl=http://127.0.0.1:{port}/api/v1",
                              f"--/exts/warehouse.fms/demoRetail={args.retail}", f"--/exts/warehouse.fms/demoBulk={args.bulk}"],
                       {"WAREHOUSE_MISSION_TOKEN": token}, log, heartbeat)
            finally:
                server.should_exit = True
                thread.join(30)


def launch(args, settings, extra_env, log, heartbeat):
    """Isaac Sim with the warehouse extensions and driver.py, watched by the heartbeat watchdog; every process stopped at the end."""
    command = ["pixi", "run", "--manifest-path", str(PIXI), "sim",
               # Kit restarts an extension mid-run when anything re-stamps one of its files (sync or indexing tools do)
               "--/app/extensions/fsWatcherEnabled=false",
               "--ext-folder", str(EXTS), "--enable", "omni.pip.compute", "--enable", "warehouse.simulator", *settings,
               f"--/exts/warehouse.fms/demoReplenish={args.replenish}",
               f"--/exts/warehouse.vehicles/cruiseSpeed={args.speed}",
               "--exec", str(HERE / "driver.py")] + (["--no-window"] if args.render == "headless" else [])
    env = dict(os.environ, DRYRUN_OUT=str(log), DRYRUN_SECONDS=str(args.minutes * 60), SHOT_HEARTBEAT=str(heartbeat),
               DRYRUN_PIXI=str(PIXI), DRYRUN_RENDER=args.render, **extra_env)
    # Isaac's ROS bridge too, like every process Isaac starts: all through the router (process.py ZENOH_CLIENT)
    env.setdefault("ZENOH_CONFIG_OVERRIDE", 'mode="client";connect/endpoints=["tcp/localhost:7447"]')

    def stopped(text):  # printed, and kept for the brief: why run.py stopped Isaac or saw it exit
        print(text)
        (args.out / "stopped.txt").write_text(text, encoding="utf-8")
    process, started = None, time.monotonic()
    try:
        with (args.out / "isaac.log").open("w", encoding="utf-8", errors="replace") as out:
            process = subprocess.Popen(command, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=0x00000200)  # new process group
            while process.poll() is None:
                time.sleep(2)
                age = time.time() - heartbeat.stat().st_mtime if heartbeat.exists() else None
                if age is None and time.monotonic() - started > args.startup:
                    stopped(f"STARTUP: no heartbeat {args.startup} s after launch, stopping Isaac")
                    break
                if age is not None and age > args.idle:
                    stopped(f"IDLE: no heartbeat for {args.idle} s, stopping Isaac")
                    break
                if time.monotonic() - started > args.minutes * 60 + 300:
                    stopped("TIMEOUT: hard limit reached, stopping Isaac")
                    break
    finally:
        if process is not None:
            if process.poll() is None:
                kill_tree(process.pid)
            elif not (args.out / "dryrun-summary.json").exists():
                tail = (args.out / "isaac.log").read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
                stopped(f"ISAAC EXITED: `pixi run sim` ended by itself with code {process.returncode} after "
                        f"{time.monotonic() - started:.0f} s and wrote no summary. Last lines of isaac.log:")
                print("\n".join("  " + line for line in tail) or "  (empty)")
            process.wait(timeout=30)


if __name__ == "__main__":
    main()
