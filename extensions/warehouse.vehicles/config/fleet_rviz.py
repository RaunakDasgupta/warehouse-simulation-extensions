"""The fleet RViz view: the whole warehouse from above, one window for all five vehicles. It draws the floor plan Kit wrote
(forklift_nav2/fleet_view.py: racks and walls, the named areas, the load points) and on it every vehicle with its name, where it goes and
the rest of its granted path as a dotted line. Each Nav2 stack keeps its own TF topic (/<ns>/tf); the frames are already prefixed per
vehicle (agv_01/odom, amr_03/front_camera_optical) under the shared `map`, so the five trees merge into one, relayed onto /fleet/tf and
/fleet/tf_static. It runs in the Jazzy pixi environment like the stacks (RosProcess: a Zenoh client, closed with Kit); closing the RViz
window ends it."""
import argparse
import array
import base64
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import threading
import time

# one colour per vehicle, for its symbol, its name and its path; far enough apart on a light floor
VEHICLES = {"agv_01": (0.90, 0.33, 0.02), "agv_02": (0.76, 0.10, 0.36), "amr_01": (0.10, 0.50, 0.20), "amr_02": (0.05, 0.35, 0.75),
            "amr_03": (0.45, 0.20, 0.80)}
AREA_COLORS = {"storage": (0.36, 0.58, 0.90), "work": (0.62, 0.50, 0.86), "dock": (0.16, 0.68, 0.68), "holding": (0.95, 0.70, 0.15),
               "charging": (0.35, 0.75, 0.35)}
INK, PORT = (0.10, 0.13, 0.17), (0.25, 0.29, 0.34)
DOT, GAP, STEP, REACH = 0.9, 2.2, 0.5, 8.0  # metres: a dot, from dot to dot, along the path, how far ahead of its last place a vehicle is looked for
SYMBOL = ((2.8, 0.0), (-2.0, 1.9), (-1.0, 0.0), (-2.0, -1.9))  # an arrowhead, larger than the vehicle: this view shows 230 m
LETTER = 0.9  # m: the width of a letter of a vehicle's name, 2 m high
REFRESH_SECONDS = 0.2
LABEL_WIDTH = 34  # letters per line of a vehicle's label
SILENT_SECONDS = 8.0  # without news from Isaac this long, the view says so
LINE_AT, LINE_WIDTH = (47.0, -163.0), 90  # the status line: the free strip along the top of the floor plan, and letters per line
WARNING = (0.80, 0.10, 0.05)
PORT_NEAR = 3.0


def merge_static(store, transforms):
    """tf_static keeps the newest transform per child frame; the merged topic republishes all of them, latched."""
    for transform in transforms:
        store[transform.child_frame_id] = transform
    return list(store.values())


def dense(points):
    """The path with a point at least every STEP metres."""
    out = [tuple(p[:2]) for p in points[:1]]
    for (ax, ay), (bx, by) in zip((p[:2] for p in points), (p[:2] for p in points[1:])):
        steps = max(1, math.ceil(math.dist((ax, ay), (bx, by)) / STEP))
        out += [(ax + (bx - ax) * k / steps, ay + (by - ay) * k / steps) for k in range(1, steps + 1)]
    return out


def ahead(path, at, start):
    """The index of the path point nearest `at`, looked for only a little ahead of `start`: a path may come back past the same place."""
    best, run = start, 0.0
    for i in range(start, len(path)):
        run += math.dist(path[i - 1], path[i]) if i > start else 0.0
        if run > REACH:
            break
        if math.dist(path[i], at) < math.dist(path[best], at):
            best = i
    if math.dist(path[best], at) > REACH:  # nowhere near: the window was opened in the middle of a trip
        best = min(range(len(path)), key=lambda i: math.dist(path[i], at))
    return best


def dots(path):
    """Points GAP metres apart along the path, the last one on its end."""
    out, run = [], 0.0
    for a, b in zip(path[::-1], path[::-1][1:]):  # counted from the end, so the dots stand still while the vehicle eats them up
        run += math.dist(a, b)
        if run >= GAP:
            out.append(b)
            run = 0.0
    return out[::-1]


def port_name(name):
    """STINGRAY_IN_2 -> Stingray in 2, but ASRS stays ASRS."""
    words = name.split("_")
    return " ".join([words[0] if words[0] == "ASRS" else words[0].capitalize(), *(w.lower() for w in words[1:])])


def marker(ns, kind, color, scale, at=(0.0, 0.0), z=0.0, points=(), text="", alpha=1.0, heading=0.0):
    from geometry_msgs.msg import Point
    from visualization_msgs.msg import Marker

    m = Marker(ns=ns, type=getattr(Marker, kind), action=Marker.ADD, text=text)
    m.header.frame_id = "map"
    m.pose.position.x, m.pose.position.y, m.pose.position.z = float(at[0]), float(at[1]), float(z)
    m.pose.orientation.z, m.pose.orientation.w = math.sin(heading / 2), math.cos(heading / 2)
    m.scale.x, m.scale.y, m.scale.z = (float(v) for v in scale)
    m.color.r, m.color.g, m.color.b, m.color.a = (float(v) for v in (*color, alpha))  # an int arrives as 0
    m.points = [Point(x=float(x), y=float(y)) for x, y in points]
    return m


def gone(ns):
    from visualization_msgs.msg import Marker

    m = Marker(ns=ns, action=Marker.DELETE)
    m.header.frame_id = "map"
    return m


def floor(plan):
    """The markers that never change: the areas with their names, and the load points."""
    from visualization_msgs.msg import MarkerArray

    out = []
    for area in plan["areas"]:
        x0, y0, x1, y1 = area["rect"]
        color, middle = AREA_COLORS[area["kind"]], ((x0 + x1) / 2, (y0 + y1) / 2)
        size = 1.7 if min(x1 - x0, y1 - y0) < 12 else 2.3
        out.append(marker(f"{area['id']} fill", "CUBE", color, (x1 - x0, y1 - y0, 0.02), middle, -0.5, alpha=0.35))
        out.append(marker(f"{area['id']} edge", "LINE_STRIP", color, (0.5, 0, 0), z=-0.4,
                          points=[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]))
        # beside the area, not on it, where racks and vehicles would cover it: above (+x is up in this view), or below where vehicles park
        beside = x1 + size if area["kind"] in ("storage", "work") else x0 - size
        out.append(marker(f"{area['id']} name", "TEXT_VIEW_FACING", INK, (0, 0, size), (beside, middle[1]), 3.0, text=area["name"]))
    for port in plan["ports"]:
        out.append(marker(f"{port['name']} point", "CYLINDER", PORT, (1.6, 1.6, 0.02), (port["x"], port["y"]), 0.0))
    return MarkerArray(markers=out)


def read_status(path, now):
    """What the FMS wrote last (fleet_view.write_status); empty before it wrote anything or while it writes."""
    try:
        status, age = json.loads(Path(path).read_text(encoding="utf-8")), now - Path(path).stat().st_mtime
    except (OSError, ValueError):
        return {"line": "", "fine": True, "vehicles": {}}
    if age > SILENT_SECONDS:
        return {"line": f"Isaac has said nothing for {age:.0f} s: it is busy or was closed", "fine": False, "vehicles": {}}
    return status


def label_of(name, goal, status):
    """A vehicle's name, where it goes, and what it does or waits for."""
    doing = textwrap.wrap(status["vehicles"].get(name.upper(), "").replace(" · ", ", "), LABEL_WIDTH)  # RViz's font has no middle dot
    return "\n".join([name.upper(), *([f"to {goal}"] if goal else []), *doing])


def goal_of(path, ports):
    """The load point a path leads to, or "" (a way home or to a charger)."""
    near = min(ports, key=lambda p: math.dist((p["x"], p["y"]), path[-1]), default=None)
    return port_name(near["name"]) if near and math.dist((near["x"], near["y"]), path[-1]) <= PORT_NEAR else ""


def vehicle_markers(name, color, pose, path, ports, status):
    """One vehicle: its symbol, its name with where it goes and what it does, and the rest of its path."""
    x, y, heading = pose
    turn = lambda px, py: (px * math.cos(heading) - py * math.sin(heading), px * math.sin(heading) + py * math.cos(heading))
    nose, left, back, right = (turn(*p) for p in SYMBOL)
    label = label_of(name, goal_of(path, ports) if len(path) > 1 else "", status)
    out = [marker(f"{name} symbol", "TRIANGLE_LIST", color, (1, 1, 1), (x, y), 2.0, points=(nose, left, back, nose, back, right))]
    rest = dots(path)
    if len(path) > 1:
        out.append(marker(f"{name} end", "CYLINDER", color, (2.6, 2.6, 0.02), path[-1], 0.6))
        out.append(marker(f"{name} end hole", "CYLINDER", (1, 1, 1), (1.4, 1.4, 0.02), path[-1], 0.7))
    else:
        out += [gone(f"{name} end"), gone(f"{name} end hole")]
    out.append(marker(f"{name} path", "SPHERE_LIST", color, (DOT, DOT, 0.1), z=1.0, points=rest) if rest else gone(f"{name} path"))
    # to the right of the symbol (-y in this view; the text is centred on its place): robots park one above the other
    beside = y - 3.5 - LETTER * max(map(len, label.split("\n"))) / 2
    out.append(marker(f"{name} name", "TEXT_VIEW_FACING", color, (0, 0, 2.0), (x, beside), 5.0, text=label))
    return out


def relay(plan, status_file=None):
    from geometry_msgs.msg import TransformStamped  # noqa: F401 - the buffer needs its type support loaded
    from nav_msgs.msg import OccupancyGrid, Path
    from rclpy.node import Node
    from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
    from rclpy.time import Time
    from tf2_msgs.msg import TFMessage
    from tf2_ros import Buffer, TransformException
    from visualization_msgs.msg import MarkerArray

    latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE,
                         history=HistoryPolicy.KEEP_LAST)
    static_in = QoSProfile(depth=100, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE,
                           history=HistoryPolicy.KEEP_LAST)
    node = Node("warehouse_fleet_view")
    tf = node.create_publisher(TFMessage, "/fleet/tf", 100)
    static = node.create_publisher(TFMessage, "/fleet/tf_static", latched)
    vehicles = node.create_publisher(MarkerArray, "/fleet/vehicles", 1)
    stored, frames, paths = {}, Buffer(node=node), {}

    grid = OccupancyGrid()
    grid.header.frame_id = "map"
    source = plan["map"]
    grid.info.resolution, grid.info.width, grid.info.height = source["resolution"], source["width"], source["height"]
    grid.info.origin.position.x, grid.info.origin.position.y = source["origin"]
    grid.info.origin.position.z, grid.info.origin.orientation.w = -1.0, 1.0
    grid.data = array.array("b", base64.b64decode(source["data"]))
    node.fixed = [node.create_publisher(kind, topic, latched) for kind, topic in ((OccupancyGrid, "/fleet/map"), (MarkerArray, "/fleet/areas"))]
    for publisher, message in zip(node.fixed, (grid, floor(plan))):
        publisher.publish(message)

    def on_tf(message):
        tf.publish(message)
        for transform in message.transforms:
            frames.set_transform(transform, "fleet")

    def on_static(message):
        static.publish(TFMessage(transforms=merge_static(stored, message.transforms)))
        for transform in message.transforms:
            frames.set_transform_static(transform, "fleet")

    def on_path(namespace, message):
        paths[namespace] = [dense([(p.pose.position.x, p.pose.position.y) for p in message.poses]), 0]

    def draw():
        status = read_status(status_file or "", time.time())
        line = textwrap.fill(status["line"], LINE_WIDTH)
        out = [marker("status", "TEXT_VIEW_FACING", INK if status["fine"] else WARNING, (0, 0, 3.4), LINE_AT, 6.0, text=line)] if line else [gone("status")]
        for namespace, color in VEHICLES.items():
            try:
                # from odom, which is the map frame here (fleet_nav2_launch.py): a parked vehicle whose Nav2 does not run yet has no map frame
                t = frames.lookup_transform(f"{namespace}/odom", f"{namespace}/base_link", Time()).transform
            except TransformException:
                continue  # its bridge does not run yet
            at, q = (t.translation.x, t.translation.y), t.rotation
            path, start = paths.get(namespace, ((), 0))
            if path and not node.count_publishers(f"/{namespace}/route"):  # its worker is gone, and with it the job
                path = ()
            if path:
                start = paths[namespace][1] = ahead(path, at, start)
            heading = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
            out += vehicle_markers(namespace, color, (*at, heading), path[start:], plan["ports"], status)
        vehicles.publish(MarkerArray(markers=out))

    for namespace in VEHICLES:
        node.create_subscription(TFMessage, f"/{namespace}/tf", on_tf, 100)
        node.create_subscription(TFMessage, f"/{namespace}/tf_static", on_static, static_in)
        node.create_subscription(Path, f"/{namespace}/route", lambda message, ns=namespace: on_path(ns, message), latched)
    node.create_timer(REFRESH_SECONDS, draw)
    return node


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--plan", required=True, help="the floor plan Kit wrote (forklift_nav2/fleet_view.py)")
    args = parser.parse_args()
    rviz = shutil.which("rviz2")
    if rviz is None:
        print("[ERROR] rviz2 is not in the Jazzy pixi environment: add ros-jazzy-rviz2 to its pixi.toml", flush=True)
        return 1
    with open(args.plan, encoding="utf-8") as file:
        plan = json.load(file)
    import rclpy

    rclpy.init()
    node = relay(plan, Path(args.plan).with_name("fleet_status.json"))
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    view = subprocess.Popen([rviz, "-d", args.config, "--ros-args", "-p", "use_sim_time:=true",
                             "-r", "/tf:=/fleet/tf", "-r", "/tf_static:=/fleet/tf_static"])
    # Kit closing the pipe closes the window too (the process job also ends it with Kit)
    threading.Thread(target=lambda: (sys.stdin.read(), view.terminate()), daemon=True).start()
    code = view.wait()
    node.destroy_node()
    rclpy.try_shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
