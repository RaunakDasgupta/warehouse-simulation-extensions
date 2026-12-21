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
    "bt_navigator", "lifecycle_manager",
})
# The FMS calls only compute_path_to_pose and follow_path, so the behavior server and BT navigator are not started (plan W1.2: fewer
# processes and ROS nodes per vehicle on a loaded machine). NAV2_SERVERS keeps their names so a leftover full stack still counts as a clash.
SERVERS = (
    ("nav2_map_server", "map_server"),
    ("nav2_planner", "planner_server"),
    ("nav2_controller", "controller_server"),
)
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


def nav2_servers(drive):
    """The Nav2 servers a stack runs: none for a pallet AGV on the guided controller (RB.4), which needs only the map -> odom transform."""
    return () if drive == "guided" else SERVERS


def parameter_rewrites(vehicle, map_yaml, radius, bt_xml, turning_radius=2.0, reverse=True, speed=1.5, drive="ackermann", accel=None):
    """RewrittenYaml rewrites; dotted paths are relative to the root key so the same key can differ per node."""
    odom, base = f"{vehicle}/odom", f"{vehicle}/base_link"
    return {
        "yaml_filename": str(Path(map_yaml).resolve()),
        "default_nav_to_pose_bt_xml": str(bt_xml),
        "robot_radius": str(radius),
        "inflation_radius": str(radius + 0.45),
        "map_server" + ROS + "frame_id": "map",
        "local_costmap.local_costmap" + ROS + "global_frame": odom,
        "local_costmap.local_costmap" + ROS + "robot_base_frame": base,
        "global_costmap.global_costmap" + ROS + "global_frame": "map",
        "global_costmap.global_costmap" + ROS + "robot_base_frame": base,
        # Smac converts the turning radius to cells when it configures, before the map arrives, using this resolution; the stacks plan on a
        # coarser copy of the map, so a mismatch made the forklift plan with a 3x larger turning circle (STINGRAY_IN unreachable)
        "global_costmap.global_costmap" + ROS + "resolution": str(map_resolution(map_yaml)),
        # the 0.05 m map is 3087x4579 cells (the stacks plan on a 3x coarser copy); Hybrid-A* still needs more time to plan across the warehouse
        **{f"planner_server{ROS}GridBased.max_planning_time": "30.0"},
        **({} if drive == "diff" else {f"planner_server{ROS}GridBased.minimum_turning_radius": str(turning_radius)}),
        # the forklift cannot steer past 60 degrees (curvature 1.24 /m); pure pursuit asks for 2*offset/lookahead^2, so a short lookahead
        # turns a 0.25 m offset from the path into a command the gate rejects
        **{f"controller_server{ROS}controller_frequency": "10.0"},
        # the controller aborts (error 107) when the local costmap is not current within this many sim seconds; the stacks are slow to start
        **{f"controller_server{ROS}costmap_update_timeout": "10.0"},
        **({f"controller_server{ROS}FollowPath.{key}": value for key, value in (
            ("vx_max", str(speed)), ("vx_min", str(-min(speed, REVERSE_SPEED) if reverse else 0.0)),
            ("AckermannConstraints.min_turning_r", str(turning_radius)),
            # acceleration from the parameter baseline (V8 slide 16); braking (ax_min) is not on the slide and stays as configured
            *((("ax_max", str(accel)),) if accel else ()))} if drive in ("diff", "mppi-ackermann") else
           {f"controller_server{ROS}FollowPath.{key}": value for key, value in (
            # pure pursuit weaves when the point it steers at is closer than the wheelbase (forklift 1.4 m). With the fixed curvature
            # lookahead on, RPP steers at curvature_lookahead_dist (0.6 m in nav2.yaml) and lookahead_dist only sets speed and direction.
            # 2.6 m at 2 m/s; down to 1 m when slow, because a longer one cuts the short arcs of a three-point turn and misses the heading
            ("use_fixed_curvature_lookahead", "false"),
            ("lookahead_dist", "2.0"), ("min_lookahead_dist", "1.0"), ("max_lookahead_dist", "3.0"), ("lookahead_time", "1.3"),
            ("desired_linear_vel", str(speed)),
            # RPP slows linearly over this distance, so it brakes hardest at its start, at speed^2 / distance: keep that under 0.8 m/s2
            # (2 m/s: 5 m). With 1.5 m a 1500 kg forklift limited to 1 m/s2 rolled 0.6 m past the port
            ("approach_velocity_scaling_dist", str(round(max(1.5, speed ** 2 / 0.8), 2))),
            # slow down only on curves near the vehicle's own tightest turn (forklift 5 m as before; a Carter at 0.5 m no longer crawls at 0.15 m/s)
            ("regulated_linear_scaling_min_radius", str(2.5 * turning_radius)),
            # the costmaps hold the static map only and the planner already keeps its path a full footprint clear of it; with 2.0-2.3 m aisles
            # against a 1.94 m envelope the controller's own footprint check stops the vehicle on centimetres of tracking error
            ("use_collision_detection", "false"))}),
        # a forklift that reverses off a Reeds-Shepp path tracks badly and drives backwards into aisles it has not looked at; plan forward-only
        **({} if reverse or drive == "diff" else {f"planner_server{ROS}GridBased.motion_model_for_search": "DUBIN"}),
        **({} if reverse or drive != "ackermann" else {f"controller_server{ROS}FollowPath.allow_reversing": "false"}),
    }


REVERSE_SPEED = 0.5  # m/s; nobody looks behind a reversing vehicle, so it backs up slowly

# Differential-drive vehicles (the Carter AMRs) use MPPI: it can reverse *and* turn on the spot. Regulated Pure Pursuit cannot do both
# (allow_reversing excludes use_rotate_to_heading), so an AMR that ended up facing away from its path drove a whole leg backwards and then
# could not turn to the port heading. model_dt matches the 10 Hz controller rate set in parameter_rewrites.
MPPI_DIFF = {
    "plugin": "nav2_mppi_controller::MPPIController",
    "motion_model": "DiffDrive", "time_steps": 40, "model_dt": 0.1, "batch_size": 1000, "iteration_count": 1,
    "temperature": 0.3, "gamma": 0.015, "vx_std": 0.2, "vy_std": 0.2, "wz_std": 0.4,
    "vx_max": 1.5, "vx_min": -0.5, "vy_max": 0.0, "wz_max": 1.9, "ax_max": 3.0, "ax_min": -3.0, "ay_max": 3.0, "az_max": 3.5,
    "prune_distance": 9.0,  # longer than the 4 s horizon at 2 m/s, or MPPI sees the path end early and slows
    "transform_tolerance": 0.2, "enforce_path_inversion": True,
    "inversion_xy_tolerance": 0.2, "inversion_yaw_tolerance": 0.4,
    "critics": ["ConstraintCritic", "CostCritic", "GoalCritic", "GoalAngleCritic", "PathAlignCritic", "PathFollowCritic",
                "PathAngleCritic", "PreferForwardCritic"],
    "ConstraintCritic": {"enabled": True, "cost_power": 1, "cost_weight": 4.0},
    "GoalCritic": {"enabled": True, "cost_power": 1, "cost_weight": 5.0, "threshold_to_consider": 1.4},
    "GoalAngleCritic": {"enabled": True, "cost_power": 1, "cost_weight": 3.0, "threshold_to_consider": 0.5},
    "PreferForwardCritic": {"enabled": True, "cost_power": 1, "cost_weight": 5.0, "threshold_to_consider": 0.5},
    "CostCritic": {"enabled": True, "cost_power": 1, "cost_weight": 3.81, "critical_cost": 300.0, "consider_footprint": False,
                   "collision_cost": 1000000.0, "near_goal_distance": 1.0, "trajectory_point_step": 2},
    # offset_from_furthest counts path points. Ours are 0.15-0.2 m apart (FMS lanes, coarse planning map), not the 0.05 m Nav2's defaults assume:
    # with 20 points PathAlign needed 4 m of horizon, so below 1 m/s it was off and the vehicle left its lane at corners
    "PathAlignCritic": {"enabled": True, "cost_power": 1, "cost_weight": 14.0, "max_path_occupancy_ratio": 0.05,
                        "trajectory_point_step": 4, "threshold_to_consider": 0.5, "offset_from_furthest": 5, "use_path_orientations": False},
    "PathFollowCritic": {"enabled": True, "cost_power": 1, "cost_weight": 5.0, "offset_from_furthest": 2, "threshold_to_consider": 1.4},
    "PathAngleCritic": {"enabled": True, "cost_power": 1, "cost_weight": 2.0, "offset_from_furthest": 1, "threshold_to_consider": 0.5,
                        "max_angle_to_furthest": 1.0, "mode": 0},
}
# A differential-drive robot with a round footprint can turn on the spot without sweeping more space, so it plans without a turning radius.
# Hybrid-A* with a 0.5 m radius gave it strings of 0.3 m forward/back shuffles that no controller follows. MPPI decides when to turn in
# place or back up (vx_min < 0).
SMAC_2D = {"plugin": "nav2_smac_planner::SmacPlanner2D", "tolerance": 0.05, "allow_unknown": False, "max_planning_time": 10.0,
           "cost_travel_multiplier": 2.0, "use_final_approach_orientation": False}


def mppi_ackermann():
    """MPPI for the steered forklift: the Hybrid-A* path carries real headings and reverse sections, so the critics follow its orientation
    and direction (PathAngleCritic mode 2, path inversions enforced) instead of cutting the final turn into a port as pure pursuit did."""
    config = {key: (dict(value) if isinstance(value, dict) else value) for key, value in MPPI_DIFF.items()}
    config.update(motion_model="Ackermann", prune_distance=7.0, enforce_path_inversion=False, wz_max=1.0, ax_max=1.0, ax_min=-1.0, AckermannConstraints={"min_turning_r": 2.0})
    config["PathAlignCritic"]["use_path_orientations"] = True
    config["PathAngleCritic"]["mode"] = 2
    return config


def fleet_source(source_file, drive="ackermann"):
    """nav2.yaml with the local costmap reduced to its inflation layer, written to the temp folder. No obstacle sensor feeds that costmap and the
    controller does no collision checking, so it needs no map layer; the static layer waits for the map over a transient-local topic, which is
    not reliably delivered while the machine is busy, and the controller aborts until the costmap is current."""
    import tempfile

    import yaml

    data = yaml.safe_load(Path(source_file).read_text(encoding="utf-8"))
    data["local_costmap"]["local_costmap"]["ros__parameters"]["plugins"] = ["inflation_layer"]
    # The FMS asks only for the GridBased planner. Each Smac hybrid planner builds a heuristic lookup table when it configures, which blocks
    # the planner server for a long time; five stacks doing that twice at once starve each other (their lifecycle services stop answering).
    planner = data["planner_server"]["ros__parameters"]
    planner["planner_plugins"] = ["GridBased"]
    planner.pop("ForwardOnly", None)
    planner["GridBased"]["lookup_table_size"] = 10.0
    if drive == "mppi-ackermann":
        data["controller_server"]["ros__parameters"]["FollowPath"] = mppi_ackermann()
    if drive == "diff":
        data["controller_server"]["ros__parameters"]["FollowPath"] = dict(MPPI_DIFF)
        planner["GridBased"] = dict(SMAC_2D)
        # MPPI docks precisely; a tight heading check leaves room inside the FMS worker's own 0.25 m / 0.35 rad arrival check for the drift
        # of turning on the spot after the position is reached
        data["controller_server"]["ros__parameters"]["goal_checker"].update(xy_goal_tolerance=0.15, yaw_goal_tolerance=0.15)
    target = Path(tempfile.mkdtemp(prefix="warehouse_nav2_")) / "nav2_fleet.yaml"
    target.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(target)


def lifecycle_parameters():
    """Bond off (timeout 0): on the loaded workstation a 4 s stall missed the heartbeat and the manager took the whole stack down mid-job
    (dry run 6). Instead any server that exits shuts the whole launch down (on_exit), which FleetStacks reports as a failed stack."""
    return {"use_sim_time": True, "autostart": True, "bond_timeout": 0.0, "node_names": [name for _, name in SERVERS]}


def readiness(states):
    """states: server -> lifecycle label ("active", "inactive", ...) or None when it did not answer. Returns (all active, what is not)."""
    waiting = {name: state or "no answer" for name, state in states.items() if state != "active"}
    return not waiting, ", ".join(f"{name}={state}" for name, state in sorted(waiting.items()))


def watch_active(vehicle):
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
    clients = {name: node.create_client(GetState, f"{name}/get_state") for _, name in SERVERS}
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
    parser.add_argument("--turning-radius", type=float, default=2.0)
    parser.add_argument("--no-reverse", action="store_true")
    parser.add_argument("--speed", type=float, default=1.5)
    parser.add_argument("--accel", type=float, help="MPPI ax_max in m/s2, from the parameter baseline (V8 slide 16)")
    parser.add_argument("--drive", choices=("guided", "ackermann", "mppi-ackermann", "diff"), default="ackermann",
                        help="diff: differential drive (Carter AMRs), followed by MPPI; ackermann: steered forklift, Regulated Pure Pursuit")
    args = parser.parse_args()
    folder = Path(__file__).parent
    if not VEHICLE.fullmatch(args.vehicle):
        parser.error("--vehicle must be a lowercase ROS namespace such as agv_01")
    if not 0.2 <= args.speed <= 3.0:
        parser.error("--speed must be 0.2-3.0 m/s (AMRs; the forklift command gate rejects more than 3.0)")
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
    threading.Thread(target=watch_active, args=(args.vehicle,), daemon=True).start()
    from nav2_common.launch import RewrittenYaml

    params = RewrittenYaml(
        source_file=fleet_source(folder / "nav2.yaml", args.drive),
        root_key=args.vehicle,
        param_rewrites=parameter_rewrites(args.vehicle, args.map, args.radius, folder / "nav2_no_spin.xml", args.turning_radius,
                                          reverse=not args.no_reverse, speed=args.speed, drive=args.drive, accel=args.accel),
        convert_types=True,
    )
    nodes = [
        Node(package=package, executable=name, name=name, namespace=args.vehicle,
             parameters=[params], output="screen", remappings=remappings, on_exit=Shutdown(reason=f"{name} exited"))
        for package, name in SERVERS
    ]
    nodes.append(Node(
        package="nav2_lifecycle_manager", executable="lifecycle_manager", name="lifecycle_manager",
        namespace=args.vehicle, output="screen",
        parameters=[lifecycle_parameters()],
        on_exit=Shutdown(reason="lifecycle_manager exited"),
    ))
    nodes.append(map_to_odom)
    service = LaunchService()
    service.include_launch_description(LaunchDescription(nodes))
    raise SystemExit(service.run())


if __name__ == "__main__":
    main()
