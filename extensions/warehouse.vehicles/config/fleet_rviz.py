"""The fleet RViz view: one window for all five vehicles. Each Nav2 stack keeps its own TF topic (/<ns>/tf); the frames are already
prefixed per vehicle (agv_01/odom, amr_03/front_camera_optical) under the shared `map`, so the five trees merge into one. This script
relays them onto /fleet/tf and /fleet/tf_static, republishes the first vehicle map it hears on /fleet/map (stacks start on demand, so
any of them may be first) and runs rviz2 on fleet.rviz with sim time. It runs in the Jazzy pixi environment like the stacks (RosProcess:
a Zenoh client, closed with Kit); closing the RViz window ends it."""
import argparse
import shutil
import subprocess
import sys
import threading

VEHICLES = ("agv_01", "agv_02", "amr_01", "amr_02", "amr_03")


def merge_static(store, transforms):
    """tf_static keeps the newest transform per child frame; the merged topic republishes all of them, latched."""
    for transform in transforms:
        store[transform.child_frame_id] = transform
    return list(store.values())


def relay():
    from nav_msgs.msg import OccupancyGrid
    from rclpy.node import Node
    from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
    from tf2_msgs.msg import TFMessage

    latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE,
                         history=HistoryPolicy.KEEP_LAST)
    static_in = QoSProfile(depth=100, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE,
                           history=HistoryPolicy.KEEP_LAST)
    node = Node("warehouse_fleet_view")
    tf = node.create_publisher(TFMessage, "/fleet/tf", 100)
    static = node.create_publisher(TFMessage, "/fleet/tf_static", latched)
    grid = node.create_publisher(OccupancyGrid, "/fleet/map", latched)
    stored, source = {}, []

    def on_map(namespace, message):
        if not source or source[0] == namespace:
            source[:] = [namespace]
            grid.publish(message)

    for namespace in VEHICLES:
        node.create_subscription(TFMessage, f"/{namespace}/tf", tf.publish, 100)
        node.create_subscription(TFMessage, f"/{namespace}/tf_static",
                                 lambda message: static.publish(TFMessage(transforms=merge_static(stored, message.transforms))), static_in)
        node.create_subscription(OccupancyGrid, f"/{namespace}/map", lambda message, ns=namespace: on_map(ns, message), latched)
    return node


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    rviz = shutil.which("rviz2")
    if rviz is None:
        print("[ERROR] rviz2 is not in the Jazzy pixi environment: add ros-jazzy-rviz2 to its pixi.toml", flush=True)
        return 1
    import rclpy

    rclpy.init()
    node = relay()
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
