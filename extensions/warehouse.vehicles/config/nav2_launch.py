"""Minimal Windows-compatible Jazzy Nav2 launch, using simulation ground truth."""

import argparse
import json
import os
from pathlib import Path
import time


NAV2_SERVERS = frozenset({
    "map_server", "planner_server", "controller_server", "behavior_server",
    "bt_navigator", "lifecycle_manager",
})


def check_existing_nav2(robot_namespace="/forklift_agv"):
    import rclpy

    rclpy.init(args=[])
    node = None
    try:
        node = rclpy.create_node("warehouse_nav2_preflight", namespace=robot_namespace)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.1)
            conflicts = sorted(
                f"{namespace}/{name}" for name, namespace in node.get_node_names_and_namespaces()
                if namespace in (robot_namespace, f"{robot_namespace}/docking") and name in NAV2_SERVERS)
            if conflicts:
                raise RuntimeError(
                    f"Another Nav2 stack is already present in {robot_namespace}: " +
                    ", ".join(conflicts) +
                    ". Use the existing stack or stop it before launching another.")
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.shutdown()


def reverse_parameters(value):
    if value not in ("0", "1"):
        raise ValueError("FORKLIFT_NAV2_ALLOW_REVERSE must be 0 or 1")
    if value == "1":
        return {"motion_model_for_search": "REEDS_SHEPP", "allow_reversing": "true"}
    return {"motion_model_for_search": "DUBIN", "allow_reversing": "false"}


def main():
    from launch import LaunchDescription, LaunchService
    from launch_ros.actions import Node
    from nav2_common.launch import RewrittenYaml

    parser = argparse.ArgumentParser()
    parser.add_argument("--map", required=True)
    parser.add_argument("--radius", type=float, required=True)
    args = parser.parse_args()
    folder = Path(__file__).parent
    if not Path(args.map).is_file() or not 0 < args.radius < 10:
        parser.error("Provide an existing map.yaml and a positive forklift radius below 10 m")
    try:
        reverse = reverse_parameters(os.environ.get(
            "FORKLIFT_NAV2_ALLOW_REVERSE", os.environ.get("FORKLIFT_NAV2_EXPERIMENTAL_REVERSE", "1")))
    except ValueError as error:
        parser.error(str(error))
    try:
        check_existing_nav2()
    except RuntimeError as error:
        print(json.dumps({"event": "startup_failed", "message": str(error)}), flush=True)
        raise SystemExit(1) from error
    print(json.dumps({"event": "preflight_ok"}), flush=True)
    params = RewrittenYaml(
        source_file=str(folder / "nav2.yaml"),
        root_key="forklift_agv",
        param_rewrites={
            "yaml_filename": str(Path(args.map).resolve()),
            "default_nav_to_pose_bt_xml": str(folder / "nav2_no_spin.xml"),
            "robot_radius": str(args.radius),
            "inflation_radius": str(args.radius + 0.45),
            "planner_server.ros__parameters.GridBased.motion_model_for_search":
                reverse["motion_model_for_search"],
            "allow_reversing": reverse["allow_reversing"],
        },
        convert_types=True,
    )
    docking_params = RewrittenYaml(
        source_file=str(folder / "nav2_docking.yaml"),
        root_key="forklift_agv/docking",
        param_rewrites={},
        convert_types=True,
    )
    servers = [
        ("nav2_map_server", "map_server"),
        ("nav2_planner", "planner_server"),
        ("nav2_controller", "controller_server"),
        ("nav2_behaviors", "behavior_server"),
        ("nav2_bt_navigator", "bt_navigator"),
    ]
    nodes = [
        Node(package=package, executable=name, name=name, namespace="forklift_agv",
             parameters=[params], output="screen", remappings=[("tf", "/tf"), ("tf_static", "/tf_static")])
        for package, name in servers
    ]
    nodes.append(Node(
        package="nav2_lifecycle_manager", executable="lifecycle_manager", name="lifecycle_manager",
        namespace="forklift_agv", parameters=[{"use_sim_time": True, "autostart": True,
                                               "node_names": [name for _, name in servers]}],
        output="screen",
    ))
    docking_servers = [server for server in servers if server[1] in ("controller_server", "behavior_server")]
    nodes.extend(
        Node(package=package, executable=name, name=name, namespace="forklift_agv/docking",
             parameters=[docking_params], output="screen",
             remappings=[("tf", "/tf"), ("tf_static", "/tf_static")])
        for package, name in docking_servers
    )
    nodes.append(Node(
        package="nav2_lifecycle_manager", executable="lifecycle_manager", name="lifecycle_manager",
        namespace="forklift_agv/docking",
        parameters=[{"use_sim_time": True, "autostart": True,
                     "node_names": [name for _, name in docking_servers]}],
        output="screen",
    ))
    service = LaunchService()
    service.include_launch_description(LaunchDescription(nodes))
    raise SystemExit(service.run())


if __name__ == "__main__":
    main()
