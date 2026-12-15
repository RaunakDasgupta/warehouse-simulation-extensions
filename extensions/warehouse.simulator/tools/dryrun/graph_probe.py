"""Samples what a fresh ROS 2 process sees (cmd_vel: [messages, longest gap, seconds since the last], wall seconds) while Isaac Sim and the fleet stacks run: how long the Nav2 costmap parameter services take to
appear, and how far behind /clock each vehicle's TF stream is (a stale map -> odom transform stops Nav2 from steering). Prints one JSON line
per sample. Started by driver.py inside the pixi ROS environment."""
import json
import sys
import time

import rclpy
from rcl_interfaces.srv import GetParameters
from rosgraph_msgs.msg import Clock
from geometry_msgs.msg import Twist
from tf2_msgs.msg import TFMessage

VEHICLES = ("agv_01", "agv_02", "amr_01", "amr_02", "amr_03")
SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 45.0
OUT = open(sys.argv[2], "a", encoding="utf-8") if len(sys.argv) > 2 else None  # written as it goes: the probe may be cut off
FORKLIFTS = ("agv_01", "agv_02")


def emit(row):
    line = json.dumps(row)
    print(line, flush=True)
    if OUT:
        OUT.write(line + "\n")
        OUT.flush()


def main():
    start = time.monotonic()
    rclpy.init(args=[])
    node = rclpy.create_node("graph_probe")
    clock = {"now": None, "received": 0}
    tf = {}  # "<vehicle> parent>child" -> [latest stamp, messages]

    def on_clock(message):
        clock["now"] = message.clock.sec + message.clock.nanosec * 1e-9
        clock["received"] += 1

    def on_tf(vehicle):
        def handle(message):
            for transform in message.transforms:
                key = f"{vehicle} {transform.header.frame_id}>{transform.child_frame_id}"
                entry = tf.setdefault(key, [0.0, 0])
                entry[0] = max(entry[0], transform.header.stamp.sec + transform.header.stamp.nanosec * 1e-9)
                entry[1] += 1
        return handle

    commands = {v: {"msgs": 0, "last": None, "max_gap": 0.0} for v in FORKLIFTS}  # what Nav2 publishes, in wall seconds

    def on_command(vehicle):
        def handle(_):
            entry, now = commands[vehicle], time.monotonic()
            if entry["last"] is not None:
                entry["max_gap"] = max(entry["max_gap"], now - entry["last"])
            entry["last"] = now
            entry["msgs"] += 1
        return handle

    for vehicle in FORKLIFTS:
        node.create_subscription(Twist, f"/{vehicle}/cmd_vel", on_command(vehicle), 10)
    node.create_subscription(Clock, "/clock", on_clock, 10)
    for vehicle in VEHICLES:
        node.create_subscription(TFMessage, f"/{vehicle}/tf", on_tf(vehicle), 100)
    clients = {v: node.create_client(GetParameters, f"/{v}/global_costmap/global_costmap/get_parameters") for v in VEHICLES}
    seen, last = {}, 0.0
    while time.monotonic() - start < SECONDS:
        rclpy.spin_once(node, timeout_sec=0.2)
        for vehicle, client in clients.items():
            if vehicle not in seen and client.service_is_ready():
                seen[vehicle] = round(time.monotonic() - start, 1)
        if time.monotonic() - last >= 5:
            last = time.monotonic()
            now = clock["now"]
            lag = {key: round(now - value[0], 2) for key, value in sorted(tf.items())} if now is not None else {}
            emit({"event": "sample", "t": round(last - start, 1), "clock": now, "clock_msgs": clock["received"],
                  "cmd_vel": {v: [c["msgs"], round(c["max_gap"], 2), round(last - c["last"], 2) if c["last"] else None] for v, c in commands.items()},
                  "tf_lag": lag, "tf_msgs": {k: v[1] for k, v in sorted(tf.items())}, "services_ready": seen})
    node.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
