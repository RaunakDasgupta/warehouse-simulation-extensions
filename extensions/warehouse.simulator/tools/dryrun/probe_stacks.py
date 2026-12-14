"""Isaac-free check of the fleet Nav2 stacks: starts the five stacks like the Vehicles extension does, then times how long each costmap
parameter service takes to appear and answer (the call the FMS worker makes before planning). Run inside the pixi ROS environment:

    pixi run --as-is --manifest-path <jazzy_ws>\\pixi.toml python -u probe_stacks.py [--stagger SECONDS] [--seconds N]
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EXTS = Path(__file__).resolve().parents[3]
LAUNCH = EXTS / "warehouse.vehicles" / "config" / "fleet_nav2_launch.py"
VEHICLES = {"agv_01": ("1.94", "2.0"), "agv_02": ("1.94", "2.0"), "amr_01": ("0.8", "0.5"), "amr_02": ("0.8", "0.5"), "amr_03": ("1.4", "0.5")}


def coarse_map():
    existing = Path(tempfile.gettempdir()) / "warehouse_fleet_maps" / "map-20261202-112654-808738_x3.yaml"  # made by earlier Isaac runs
    if existing.is_file():
        return str(existing)
    import importlib.util

    spec = importlib.util.spec_from_file_location("coarse_map", EXTS / "warehouse.vehicles" / "forklift_nav2" / "coarse_map.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.coarse_map(EXTS / "warehouse.vehicles" / "maps" / "map-20261202-112654-808738" / "map.yaml")


def last_step(vehicle):
    """How far the stack's lifecycle manager got. Without a simulator a healthy stack ends at "Activating planner_server"."""
    text = (Path(tempfile.gettempdir()) / f"probe_{vehicle}.log").read_text(encoding="utf-8", errors="replace")
    steps = [line for line in re.sub(r"\x1b\[[0-9;]*m", "", text).splitlines() if "lifecycle_manager]:" in line]
    return steps[-1].split("lifecycle_manager]:", 1)[1].strip()[:90] if steps else "lifecycle manager never started"


def probe(node, vehicle, seconds):
    from rcl_interfaces.srv import GetParameters

    result = {}
    for layer in ("global_costmap", "local_costmap"):
        client = node.create_client(GetParameters, f"/{vehicle}/{layer}/{layer}/get_parameters")
        start = time.monotonic()
        import rclpy

        while not client.service_is_ready() and time.monotonic() - start < seconds:
            rclpy.spin_once(node, timeout_sec=0.1)
        if not client.service_is_ready():
            result[layer] = f"no service after {seconds:g}s"
        else:
            ready = time.monotonic() - start
            future = client.call_async(GetParameters.Request(names=["robot_radius"]))
            while not future.done() and time.monotonic() - start < seconds + 5:
                rclpy.spin_once(node, timeout_sec=0.1)
            result[layer] = f"ready {ready:.1f}s, answered {time.monotonic() - start:.1f}s" if future.done() else "no answer"
        node.destroy_client(client)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stagger", type=float, default=6.0, help="seconds between launches; 6 is what Start uses")
    parser.add_argument("--seconds", type=float, default=90.0)
    args = parser.parse_args()
    map_path = coarse_map()
    processes, logs = {}, {}
    started = time.monotonic()
    try:
        for vehicle, (radius, turning) in VEHICLES.items():
            logs[vehicle] = open(Path(tempfile.gettempdir()) / f"probe_{vehicle}.log", "w", encoding="utf-8")
            processes[vehicle] = subprocess.Popen(
                [sys.executable, "-u", str(LAUNCH), "--vehicle", vehicle, "--map", map_path, "--radius", radius, "--turning-radius", turning,
                 "--drive", "ackermann" if vehicle.startswith("agv") else "diff"],
                stdout=logs[vehicle], stderr=subprocess.STDOUT, text=True, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            time.sleep(args.stagger)
        import rclpy

        rclpy.init(args=[])
        node = rclpy.create_node("probe_stacks")
        while time.monotonic() - started < args.seconds:
            time.sleep(1)
        print(json.dumps({"event": "launched_for", "seconds": round(time.monotonic() - started, 1)}), flush=True)
        for vehicle in VEHICLES:
            print(json.dumps({"vehicle": vehicle, "alive": processes[vehicle].poll() is None, **probe(node, vehicle, 30),
                              "last_step": last_step(vehicle)}), flush=True)
        names = sorted(f"{ns}/{name}" for name, ns in node.get_node_names_and_namespaces())
        print(json.dumps({"nodes": len(names)}), flush=True)
        node.destroy_node()
        rclpy.shutdown()
    finally:
        for process in processes.values():
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)


if __name__ == "__main__":
    main()
