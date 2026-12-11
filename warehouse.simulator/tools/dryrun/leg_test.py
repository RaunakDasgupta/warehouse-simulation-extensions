"""Isaac-free full-leg test: the real fleet Nav2 stacks and the real FMS worker drive a stand-in vehicle through whole missions.

The stand-in world replaces Isaac: it publishes /clock, each vehicle's odom -> base_link TF and odom, and turns Nav2's cmd_vel into motion
(differential drive for the AMRs; the forklift AGVs cannot turn tighter than their turning radius). Per mission the worker gets the same
`plan` command the FMS sends (goals = source port, then destination port), offers each path, is granted, follows it and reports arrival.
The test checks the event order (path, arrived, path, arrived, done, idle) and the arrival error against the port pose.

Not covered: physics (wheel slip, the load on the forks, contact), Isaac's real-time factor, traffic grants between vehicles.

Run inside a ROS 2 Jazzy environment with Nav2 and rmw_zenoh, with the Zenoh router up (`pixi run zenoh`):

    pixi run --as-is --manifest-path <jazzy_ws>\\pixi.toml python -u leg_test.py [--missions RetailToPacking,BulkToOutbound] [--speed 2.0]
"""
import argparse
import json
import math
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

EXTS = Path(__file__).resolve().parents[3]
LAUNCH = EXTS / "warehouse.vehicles" / "config" / "fleet_nav2_launch.py"
WORKER = EXTS / "warehouse.fms" / "warehouse_fms" / "fleet_worker.py"
MISSIONS_USDA = EXTS / "warehouse.simulator" / "config" / "fleet_missions.usda"
VEHICLE_FOR_ROLE = {"carton": "AMR_01", "pallet": "AGV_01", "trolley": "AMR_03"}
RADIUS = {"pallet": 1.94, "carton": 0.8, "trolley": 1.4}  # fleet_stacks.ESTIMATED_RADIUS
TURNING_RADIUS = {"pallet": 2.0, "carton": 0.5, "trolley": 0.5}  # fleet_stacks.TURNING_RADIUS
WINDOWS = os.name == "nt"


def _block(text, name):
    """Body of `def Scope "<name>"` (brace matched)."""
    start = text.index("{", text.index(f'def Scope "{name}"'))
    depth = 0
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start + 1:i]
    raise ValueError(f"unbalanced Scope {name}")


def read_missions(path=MISSIONS_USDA):
    """Port approach poses and missions from the missions layer.
    shortcut: a text parser for this one flat layer (no usd-core in the Jazzy env); use pxr if the layer gains nesting or overrides."""
    text = Path(path).read_text(encoding="utf-8")
    ports = {}
    for name, body in re.findall(r'def Xform "(\w+)"\s*{(.*?)\n\s{12}}', _block(text, "Ports"), re.S):
        x, y, _ = (float(v) for v in re.search(r"xformOp:translate = \(([^)]*)\)", body).group(1).split(","))
        heading = math.radians(float(re.search(r"xformOp:rotateZ = (-?[\d.]+)", body).group(1)))
        ports[name] = (x, y, heading)
    missions = {}
    for name, body in re.findall(r'def Scope "(\w+)"\s*{(.*?)}', _block(text, "Missions"), re.S):
        role = re.search(r'warehouse:role = "(\w+)"', body).group(1)
        source, dest = (re.search(rf"warehouse:{k} = </World/Fleet/Ports/(\w+)>", body).group(1) for k in ("source", "destination"))
        missions[name] = (role, source, dest)
    return ports, missions


def goal(pose):
    x, y, heading = pose
    return {"frame_id": "map", "position": [x, y, 0.0], "orientation": [0.0, 0.0, math.sin(heading / 2), math.cos(heading / 2)]}


def coarse_map():
    import importlib.util

    spec = importlib.util.spec_from_file_location("coarse_map", EXTS / "warehouse.vehicles" / "forklift_nav2" / "coarse_map.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.coarse_map(EXTS / "warehouse.vehicles" / "maps" / "map-20261202-112654-808738" / "map.yaml")


class World:
    """Stand-in for Isaac: sim clock (1x wall time), and per vehicle a kinematic body driven by cmd_vel."""

    def __init__(self, starts, turning, speed):
        import rclpy
        from geometry_msgs.msg import Twist
        from nav_msgs.msg import Odometry
        from rosgraph_msgs.msg import Clock
        from tf2_msgs.msg import TFMessage

        rclpy.init(args=[])
        self.node = rclpy.create_node("leg_test_world")
        self.clock = self.node.create_publisher(Clock, "/clock", 10)
        self.state = {v: list(p) for v, p in starts.items()}  # x, y, heading
        self.command = {v: (0.0, 0.0, 0.0) for v in starts}  # v, w, wall time received
        self.turning, self.speed = turning, speed
        self.tf = {v: self.node.create_publisher(TFMessage, f"/{v.lower()}/tf", 50) for v in starts}
        self.odom = {v: self.node.create_publisher(Odometry, f"/{v.lower()}/odom", 50) for v in starts}
        for v in starts:
            self.node.create_subscription(Twist, f"/{v.lower()}/cmd_vel",
                                          lambda msg, v=v: self.command.__setitem__(v, (msg.linear.x, msg.angular.z, time.monotonic())), 10)
        self.lock, self.start, self.running = threading.Lock(), time.monotonic(), True
        self.trace = {v: [] for v in starts}  # once a second: seconds, x, y, heading deg, commanded v, w
        threading.Thread(target=lambda: rclpy.spin(self.node), daemon=True).start()
        threading.Thread(target=self._loop, daemon=True).start()

    def pose(self, vehicle):
        with self.lock:
            return tuple(self.state[vehicle])

    def _loop(self):
        from geometry_msgs.msg import TransformStamped
        from nav_msgs.msg import Odometry
        from rosgraph_msgs.msg import Clock
        from tf2_msgs.msg import TFMessage

        dt, last = 0.02, time.monotonic()
        while self.running:
            time.sleep(dt)
            now = time.monotonic()
            step, last = now - last, now
            sim = now - self.start + 1.0
            stamp = Clock()
            stamp.clock.sec, stamp.clock.nanosec = int(sim), int((sim % 1) * 1e9)
            self.clock.publish(stamp)
            for v, state in self.state.items():
                lin, ang, received = self.command[v]
                if now - received > 0.5:  # a vehicle stops when commands stop
                    lin = ang = 0.0
                lin = max(-self.speed, min(self.speed, lin))
                if self.turning[v] > 0.6:  # Ackermann forklift: no turning on the spot
                    ang = max(-abs(lin) / self.turning[v], min(abs(lin) / self.turning[v], ang))
                with self.lock:
                    state[2] = math.remainder(state[2] + ang * step, math.tau)
                    state[0] += lin * math.cos(state[2]) * step
                    state[1] += lin * math.sin(state[2]) * step
                    x, y, h = state
                if not self.trace[v] or now - self.start - self.trace[v][-1][0] >= 1.0:
                    self.trace[v].append((round(now - self.start, 1), round(x, 2), round(y, 2), round(math.degrees(h)), round(lin, 2), round(ang, 2)))
                ns = v.lower()
                t = TransformStamped()
                t.header.stamp = stamp.clock
                t.header.frame_id, t.child_frame_id = f"{ns}/odom", f"{ns}/base_link"
                t.transform.translation.x, t.transform.translation.y = x, y
                t.transform.rotation.z, t.transform.rotation.w = math.sin(h / 2), math.cos(h / 2)
                self.tf[v].publish(TFMessage(transforms=[t]))
                odom = Odometry()
                odom.header = t.header
                odom.child_frame_id = t.child_frame_id
                odom.pose.pose.position.x, odom.pose.pose.position.y = x, y
                odom.pose.pose.orientation = t.transform.rotation
                odom.twist.twist.linear.x, odom.twist.twist.angular.z = lin, ang
                self.odom[v].publish(odom)

    def close(self):
        import rclpy

        self.running = False
        self.node.destroy_node()
        rclpy.try_shutdown()


def spawn(arguments, log, stdin=None, stdout=None):
    flags = dict(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) if WINDOWS else dict(start_new_session=True)
    return subprocess.Popen([sys.executable, "-u", *map(str, arguments)], stdin=stdin, stdout=stdout or log, stderr=log, text=True,
                            env=dict(os.environ, PYTHONUNBUFFERED="1"), **flags)


def kill(process):
    if process.poll() is not None:
        return
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        import signal

        for sig, wait in ((signal.SIGINT, 5), (signal.SIGKILL, 2)):
            try:
                os.killpg(process.pid, sig)
                process.wait(wait)
                return
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass


def run_mission(name, vehicle, goals, worker, events, world, timeout, args_no_reverse=False):
    """Drive one mission through the worker protocol exactly as FleetOperations does; returns the result record."""
    record = {"mission": name, "vehicle": vehicle, "events": [], "legs": [], "ok": False}
    started = time.monotonic()
    worker.stdin.write(json.dumps({"command": "plan", "goals": goals, "radius": RADIUS[ROLE_OF[vehicle]]}) + "\n")
    worker.stdin.flush()
    leg = {}
    while time.monotonic() - started < timeout:
        try:
            event = events.get(timeout=1)
        except queue.Empty:
            if worker.poll() is not None:
                record["error"] = f"worker exited with {worker.returncode}"
                break
            continue
        kind = event.get("event")
        if kind == "ready":  # the long-lived worker's startup event, not part of a job
            continue
        record["events"].append(kind)
        elapsed = round(time.monotonic() - started, 1)
        if kind == "path":
            points = event["points"]
            record["last_path"] = points
            leg = {"planned_m": round(sum(math.dist(a, b) for a, b in zip(points, points[1:])), 1), "path_at_s": elapsed}
            worker.stdin.write(json.dumps({"command": "grant"}) + "\n")
            worker.stdin.flush()
        elif kind == "arrived":
            x, y, h = world.pose(vehicle)
            target = goals[event["index"]]
            want = 2 * math.atan2(target["orientation"][2], target["orientation"][3])
            leg.update(arrived_at_s=elapsed, error_xy_m=round(math.dist((x, y), target["position"][:2]), 3),
                       error_yaw_deg=round(math.degrees(abs(math.remainder(h - want, math.tau))), 1))
            record["legs"].append(leg)
        elif kind == "failed":
            record["error"] = event.get("message")
            x, y, h = world.pose(vehicle)
            record["stopped_at"] = [round(x, 2), round(y, 2), round(math.degrees(h))]
            if ROLE_OF[vehicle] == "pallet" and record["legs"] and re.search(r"error=20[58]\b", record["error"] or "") and args_no_reverse:
                record["hint"] = "forward-only forklifts cannot leave a pallet port they entered nose-first"
        elif kind == "idle":
            record["ok"] = event.get("code") == 0 and record["events"] == ["path", "arrived", "path", "arrived", "done", "idle"]
            break
    else:
        record["error"] = f"no idle event within {timeout:g}s"
    record["seconds"] = round(time.monotonic() - started, 1)
    path = record.pop("last_path", None)
    if not record["ok"] and path:  # keep the failed leg's path for a look afterwards
        (Path(tempfile.gettempdir()) / "warehouse_leg_test" / f"path_{name}.json").write_text(json.dumps(path))
    return record


ROLE_OF = {v: r for r, v in VEHICLE_FOR_ROLE.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--missions", default="RetailToPacking,BulkToOutbound,TrolleyToStaging")
    parser.add_argument("--speed", type=float, default=2.0, help="cruise speed, m/s (the Vehicles extension's cruiseSpeed)")
    parser.add_argument("--back-off", type=float, default=4.0, help="start this far behind the source port, metres")
    parser.add_argument("--timeout", type=float, default=600.0, help="per mission, seconds")
    parser.add_argument("--sim", choices=("stand-in", "gazebo"), default="stand-in",
                        help="stand-in: kinematic vehicles in this process; gazebo: Gazebo Harmonic physics (needs ros_gz)")
    parser.add_argument("--agv-drive", choices=("ackermann", "mppi-ackermann"), default="ackermann",
                        help="forklift controller: Regulated Pure Pursuit (default) or MPPI with the Ackermann model (being tuned, plan 2.6)")
    parser.add_argument("--no-reverse-agvs", action="store_true", help="forklifts plan and drive forward only (the old setting)")
    args = parser.parse_args()

    ports, missions = read_missions()
    chosen = [m.strip() for m in args.missions.split(",") if m.strip()]
    unknown = [m for m in chosen if m not in missions]
    if unknown:
        parser.error(f"unknown missions {unknown}; known: {sorted(missions)}")
    jobs = {}  # vehicle -> (mission, goals)
    for name in chosen:
        role, source, dest = missions[name]
        vehicle = VEHICLE_FOR_ROLE[role]
        if vehicle in jobs:
            parser.error(f"{name} and {jobs[vehicle][0]} both need {vehicle}; run them separately")
        jobs[vehicle] = (name, [goal(ports[source]), goal(ports[dest])])
    starts = {}
    for vehicle, (name, goals) in jobs.items():
        x, y, h = ports[missions[name][1]]
        starts[vehicle] = (x - args.back_off * math.cos(h), y - args.back_off * math.sin(h), h)

    map_path = coarse_map()
    logs_dir = Path(tempfile.gettempdir()) / "warehouse_leg_test"
    logs_dir.mkdir(exist_ok=True)
    turning = {v: TURNING_RADIUS[ROLE_OF[v]] for v in jobs}
    if args.sim == "gazebo":
        from gazebo_world import GazeboWorld

        world = GazeboWorld(map_path, starts, {v: "ackermann" if ROLE_OF[v] == "pallet" else "diff" for v in jobs}, turning, kill, logs_dir)
    else:
        world = World(starts, turning, args.speed)
    processes, results = [], []
    try:
        for vehicle in jobs:
            role = ROLE_OF[vehicle]
            log = open(logs_dir / f"stack_{vehicle.lower()}.log", "w", encoding="utf-8")
            processes.append(spawn([LAUNCH, "--vehicle", vehicle.lower(), "--map", map_path, "--radius", RADIUS[role],
                                    "--turning-radius", TURNING_RADIUS[role], "--speed", args.speed,
                                    "--drive", args.agv_drive if role == "pallet" else "diff",
                                    *(["--no-reverse"] if role == "pallet" and args.no_reverse_agvs else [])], log))
        threads = []
        for vehicle, (name, goals) in jobs.items():
            log = open(logs_dir / f"worker_{vehicle.lower()}.log", "w", encoding="utf-8")
            worker = spawn([WORKER, vehicle], log, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            processes.append(worker)
            events = queue.Queue()

            def pump(worker=worker, events=events):
                for line in worker.stdout:
                    try:
                        events.put(json.loads(line))
                    except ValueError:
                        pass

            threading.Thread(target=pump, daemon=True).start()
            thread = threading.Thread(target=lambda *a: results.append(run_mission(*a)),
                                      args=(name, vehicle, goals, worker, events, world, args.timeout, args.no_reverse_agvs))
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join()
    finally:
        for process in reversed(processes):
            kill(process)
        world.close()
        for vehicle, rows in world.trace.items():
            (logs_dir / f"trace_{vehicle.lower()}.csv").write_text("s,x,y,heading,v,w\n" + "\n".join(",".join(map(str, r)) for r in rows))
    for record in sorted(results, key=lambda r: r["mission"]):
        print(json.dumps(record), flush=True)
    passed = sum(r["ok"] for r in results)
    print(json.dumps({"passed": passed, "missions": len(results), "speed": args.speed, "logs": str(logs_dir)}), flush=True)
    return 0 if passed == len(results) == len(jobs) else 1


if __name__ == "__main__":
    sys.exit(main())
