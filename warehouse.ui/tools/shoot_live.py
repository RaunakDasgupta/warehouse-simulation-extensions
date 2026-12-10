"""Screenshot the real Warehouse Management extension against the real storefront API with seeded orders. Run with the backend
venv's python (the same one the acceptance pack uses):

    C:\\storefront\\backend\\venv\\Scripts\\python.exe -B shoot_live.py OUT.png [--tab Orders]

Starts a disposable UTF-8 PostgreSQL database and the API on loopback, seeds three orders in different states, runs one Kit with the WMS
extension pointed at it, then stops everything and removes the database.
"""
import argparse
import importlib.util
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import uvicorn

HERE = Path(__file__).resolve().parent
EXTS = HERE.parents[1]


def load_pack():
    spec = importlib.util.spec_from_file_location("run_pack", EXTS / "warehouse.simulator" / "tools" / "acceptance" / "run_pack.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_pack"] = module
    spec.loader.exec_module(module)
    return module


def seed(pack, world):
    world.product("SKU_101", 190, 60, name="Detergent 1 kg")
    world.product("SKU_102", 120, 40, name="Shampoo 500 ml")
    world.product("SKU_B1", 4000, 5, "bulk", name="Pallet of soap")
    world.sim("slots", "POST", "/slots/sync", 200, json={"ports": pack.PORTS})
    first = world.order((("SKU_101", 3), ("SKU_102", 2)))  # in transit to packing
    bulk = world.order((("SKU_B1", 1),), "bulk")  # queued
    done = world.order((("SKU_102", 1),))  # ready for dispatch
    mission = world.claim(first)  # missions are served in order, so the first order is claimed before the shipped one
    world.ship(done)
    load = first["loads"][0]["id"]
    for port, action, body in (("AUTOSTORE_OUT", "reserve", {}), ("AUTOSTORE_OUT", "spawn", {}), ("PACKING_IN", "reserve", {"vehicle": "AMR_01"}),
                               ("AUTOSTORE_OUT", "departure", {"vehicle": "AMR_01"})):
        world.sim("seed", "POST", f"/slots/{port}/{action}", 200, json={"loadId": load, **body})
    for status in ("carton_ready", "nav2_arrived"):
        world.sim("seed", "PATCH", f"/missions/{mission['missionId']}", 200, json={"status": status})
    return bulk


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--timeout", type=int, default=150)
    parser.add_argument("--enable", action="append", default=["warehouse.wms"])
    parser.add_argument("--page", default="WMS")
    args = parser.parse_args()
    pack = load_pack()
    report = {}
    with pack.scratch_database(report) as url:
        worker = secrets.token_urlsafe(24)
        work = Path(os.environ["TEMP"]) / ("live_" + secrets.token_hex(4))
        work.mkdir()
        os.environ.update(DATABASE_URL=url, TEST_DATABASE_URL=url, SEED_DEMO_DATA="false", AUTO_CREATE_SCHEMA="true", API_PREFIX="/api/v1",
                          SECRET_KEY=secrets.token_urlsafe(32), WAREHOUSE_MISSION_TOKEN=worker, IMPORT_SQLITE_DIR=str(work))
        sys.path.insert(0, str(pack.BACKEND))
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
                world = pack.World(f"http://127.0.0.1:{port}", worker, {})
                world.login(SessionLocal)
                seed(pack, world)
                command = [sys.executable if False else "python", "-B", str(HERE / "shoot.py"), str(HERE / "page_window.py"), str(args.out),
                           "--width", "1300", "--height", "940", "--timeout", str(args.timeout),
                           "--kit-arg=--/exts/warehouse.wms/apiUrl=http://127.0.0.1:" + str(port) + "/api/v1"]
                for name in args.enable:
                    command += ["--enable", name]
                env = dict(os.environ, SHOT_PAGE=args.page, WAREHOUSE_MISSION_TOKEN=worker, SHOT_FRAMES="240")
                subprocess.run(command, env=env, check=False)
            finally:
                server.should_exit = True
                thread.join(30)
    print("database removed:", report.get("database_removed"))


if __name__ == "__main__":
    main()
