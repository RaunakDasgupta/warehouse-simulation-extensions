"""Namespaced Jazzy Nav2 stack for one fleet vehicle (run inside the pixi ROS environment).

Nodes live in /<vehicle> and use that namespace's relative tf/tf_static/odom topics; the global frame is the shared 'map'.
"""

import argparse
import json
from pathlib import Path
import re
import threading
import time


NAV2_SERVERS = frozenset({
    "map_server", "planner_server", "controller_server", "behavior_server",
    "bt_navigator", "lifecycle_manager", "collision_monitor",
})
# The FMS calls only compute_path_to_pose and follow_path, so the behavior server and BT navigator are not started (plan W1.2: fewer
# processes and ROS nodes per vehicle on a loaded machine). NAV2_SERVERS keeps their names so a leftover full stack still counts as a clash.
SERVERS = (
    ("nav2_map_server", "map_server"),
    ("nav2_planner", "planner_server"),
    ("nav2_controller", "controller_server"),
)
MONITOR = ("nav2_collision_monitor", "collision_monitor")
VEHICLE = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")
ROS = ".ros__parameters."


def check_existing_nav2(namespace):
    import rclpy

    rclpy.init(args=[])
    node = None
    try:
        node = rclpy.create_node("warehouse_fleet_preflight", namespace=namespace)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.1)
            conflicts = sorted(
                f"{ns}/{name}" for name, ns in node.get_node_names_and_namespaces()
                if ns == namespace and name in NAV2_SERVERS)
            if conflicts:
                raise RuntimeError(
                    f"Another Nav2 stack is already present in {namespace}: " + ", ".join(conflicts) +
                    ". Use the existing stack or stop it before launching another.")
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.shutdown()


def map_resolution(map_yaml):
    import yaml

    return float(yaml.safe_load(Path(map_yaml).read_text(encoding="utf-8"))["resolution"])


def nav2_servers(drive, monitor=False):
    """The Nav2 servers a stack runs: none for a pallet AGV on the guided controller (RB.4), which needs only the map -> odom transform."""
    return () if drive == "guided" else SERVERS + ((MONITOR,) if monitor else ())


def controller_remappings(monitor):
    """With the Collision Monitor (architecture slide 57's extra stop layer) the controller's command passes through it to cmd_vel."""
    return [("cmd_vel", "cmd_vel_raw")] if monitor else []


def monitor_installed():
    from ament_index_python.packages import PackageNotFoundError, get_package_prefix

    try:
        return bool(get_package_prefix(MONITOR[0]))
    except PackageNotFoundError:
        return False


REVERSE_SPEED = 0.5  # m/s; nobody looks behind a reversing vehicle, so it backs up slowly


def parameter_rewrites(vehicle, map_yaml, radius, speed=1.5, accel=None):
    """What differs per AMR in nav2.yaml. RewrittenYaml: a bare key is replaced everywhere, a dotted path (relative to the root key) once."""
    odom, base = f"{vehicle}/odom", f"{vehicle}/base_link"
    return {
        "yaml_filename": str(Path(map_yaml).resolve()),
        "robot_radius": str(radius),
        "inflation_radius": str(radius + 0.45),
        "local_costmap.local_costmap" + ROS + "global_frame": odom,
        "local_costmap.local_costmap" + ROS + "robot_base_frame": base,
        "global_costmap.global_costmap" + ROS + "robot_base_frame": base,
        # the stacks plan on a coarser copy of the map; the planner configures before the map arrives, so it must already know its resolution
        "global_costmap.global_costmap" + ROS + "resolution": str(map_resolution(map_yaml)),
        # absolute: inside a costmap a relative topic would belong to the costmap's own namespace
        **{f"{costmap}.{costmap}{ROS}obstacle_layer.scan.topic": f"/{vehicle}/scan" for costmap in ("local_costmap", "global_costmap")},
        f"collision_monitor{ROS}base_frame_id": base,
        f"collision_monitor{ROS}odom_frame_id": odom,
        f"collision_monitor{ROS}Body.radius": str(radius),
        f"controller_server{ROS}FollowPath.vx_max": str(speed),
        f"controller_server{ROS}FollowPath.vx_min": str(-min(speed, REVERSE_SPEED)),
        # acceleration from the parameter baseline (V8 slide 16); braking (ax_min) is not on the slide and stays as configured
        **({f"controller_server{ROS}FollowPath.ax_max": str(accel)} if accel else {}),
    }


def lifecycle_parameters(servers=SERVERS):
    """Bond off (timeout 0): on the loaded workstation a 4 s stall missed the heartbeat and the manager took the whole stack down mid-job
    (dry run 6). Instead any server that exits shuts the whole launch down (on_exit), which FleetStacks reports as a failed stack."""
    return {"use_sim_time": True, "autostart": True, "bond_timeout": 0.0, "node_names": [name for _, name in servers]}


def readiness(states):
    """states: server -> lifecycle label ("active", "inactive", ...) or None when it did not answer. Returns (all active, what is not)."""
    waiting = {name: state or "no answer" for name, state in states.items() if state != "active"}
    return not waiting, ", ".join(f"{name}={state}" for name, state in sorted(waiting.items()))


def watch_active(vehicle, servers=SERVERS):
    """Print {"event": "active"} once every Nav2 server of this stack is in the lifecycle ACTIVE state. The costmaps wait for the map
    transform, so this is only true once the simulator is publishing it; the lifecycle manager's own is_active answer comes too early.
    Every 30 s until then, print which servers are not active, so a stack stuck in "starting" says why."""
    import rclpy
    from lifecycle_msgs.msg import State
    from lifecycle_msgs.srv import GetState
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor

    context = Context()
    rclpy.init(args=[], context=context)
    node = rclpy.create_node("warehouse_fleet_ready", namespace="/" + vehicle, context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    clients = {name: node.create_client(GetState, f"{name}/get_state") for _, name in servers}
    reported = time.monotonic()
    while True:
        states = dict.fromkeys(clients)
        try:
            futures = {name: client.call_async(GetState.Request()) for name, client in clients.items()
                       if client.wait_for_service(timeout_sec=0.5)}
            deadline = time.monotonic() + 5.0
            while not all(f.done() for f in futures.values()) and time.monotonic() < deadline:
                executor.spin_once(timeout_sec=0.1)
            for name, future in futures.items():
                if future.done() and future.exception() is None and future.result() is not None:
                    state = future.result().current_state
                    states[name] = "active" if state.id == State.PRIMARY_STATE_ACTIVE else (state.label or str(state.id))
        except Exception as error:  # one failed call must not end the watch, or the stack stays "starting" for good
            print(f"[{vehicle}] readiness check failed: {error!r}", flush=True)
        active, waiting = readiness(states)
        if active:
            print(json.dumps({"event": "active"}), flush=True)
            return
        if time.monotonic() - reported >= 30.0:
            reported = time.monotonic()
            print(f"[{vehicle}] Nav2 not active yet: {waiting}", flush=True)
        time.sleep(2.0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vehicle", required=True)
    parser.add_argument("--map", required=True)
    parser.add_argument("--radius", type=float, required=True)
    parser.add_argument("--speed", type=float, default=1.5)
    parser.add_argument("--accel", type=float, help="MPPI ax_max in m/s2, from the parameter baseline (V8 slide 16)")
    parser.add_argument("--drive", choices=("guided", "diff"), required=True,
                        help="diff: a differential-drive AMR on Nav2; guided: a pallet AGV, driven by its FMS worker")
    parser.add_argument("--monitor", action="store_true", help="run Nav2's Collision Monitor; it stops the vehicle when no obstacle scan comes in")
    args = parser.parse_args()
    if not VEHICLE.fullmatch(args.vehicle):
        parser.error("--vehicle must be a lowercase ROS namespace such as agv_01")
    if not 0.2 <= args.speed <= 3.0:
        parser.error("--speed must be 0.2-3.0 m/s")
    if args.accel is not None and not 0.05 <= args.accel <= 3.0:
        parser.error("--accel must be 0.05-3.0 m/s2")
    if not Path(args.map).is_file() or not 0 < args.radius < 10:
        parser.error("Provide an existing map.yaml and a positive vehicle radius below 10 m")
    namespace = "/" + args.vehicle
    try:
        check_existing_nav2(namespace)
    except RuntimeError as error:
        print(json.dumps({"event": "startup_failed", "message": str(error)}), flush=True)
        raise SystemExit(1) from error
    print(json.dumps({"event": "preflight_ok"}), flush=True)
    from launch import LaunchDescription, LaunchService
    from launch.actions import Shutdown
    from launch_ros.actions import Node

    remappings = [("/tf", "tf"), ("/tf_static", "tf_static")]
    # The map frame is the world frame, so map -> odom is the identity. Published once and latched (static), it never goes stale; the
    # simulator's own dynamic copy stopped refreshing a few seconds into a run (see lidar_guard.suspend_map_tf).
    map_to_odom = Node(
        package="tf2_ros", executable="static_transform_publisher", name="map_to_odom", namespace=args.vehicle, output="screen",
        arguments=["--frame-id", "map", "--child-frame-id", f"{args.vehicle}/odom"], remappings=remappings,
    )
    if not nav2_servers(args.drive):  # a guided AGV: its worker drives cmd_vel itself and waits for a fresh TF pose before moving
        print(json.dumps({"event": "active"}), flush=True)
        service = LaunchService()
        service.include_launch_description(LaunchDescription([map_to_odom]))
        raise SystemExit(service.run())
    monitor = args.monitor and monitor_installed()
    if args.monitor and not monitor:
        print(f"[WARN] [{args.vehicle}] nav2_collision_monitor is not installed: driving without the extra stop layer", flush=True)
    servers = nav2_servers(args.drive, monitor)
    threading.Thread(target=watch_active, args=(args.vehicle, servers), daemon=True).start()
    from nav2_common.launch import RewrittenYaml

    params = RewrittenYaml(
        source_file=str(Path(__file__).with_name("nav2.yaml")),
        root_key=args.vehicle,
        param_rewrites=parameter_rewrites(args.vehicle, args.map, args.radius, args.speed, args.accel),
        convert_types=True,
    )
    nodes = [
        Node(package=package, executable=name, name=name, namespace=args.vehicle,
             parameters=[params], output="screen",
             remappings=remappings + (controller_remappings(monitor) if name == "controller_server" else []),
             on_exit=Shutdown(reason=f"{name} exited"))
        for package, name in servers
    ]
    nodes.append(Node(
        package="nav2_lifecycle_manager", executable="lifecycle_manager", name="lifecycle_manager",
        namespace=args.vehicle, output="screen",
        parameters=[lifecycle_parameters(servers)],
        on_exit=Shutdown(reason="lifecycle_manager exited"),
    ))
    nodes.append(map_to_odom)
    service = LaunchService()
    service.include_launch_description(LaunchDescription(nodes))
    raise SystemExit(service.run())


if __name__ == "__main__":
    main()
