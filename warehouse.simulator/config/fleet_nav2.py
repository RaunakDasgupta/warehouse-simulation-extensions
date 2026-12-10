"""Launch one isolated Nav2 transit stack for the Phase 1 simulation scene."""

import argparse
import math
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

import yaml


ROOT = Path(__file__).resolve().parents[2]
VEHICLES = ROOT / "warehouse.vehicles"
CONFIG = VEHICLES / "config"
MAP = VEHICLES / "maps" / "map-20261202-112654-808738" / "map.yaml"
ROSTER = ("AGV_01", "AGV_02", "AMR_01", "AMR_02", "AMR_03")


def parameters(vehicle: str, loaded_radius: float) -> dict:
    if vehicle not in ROSTER:
        raise ValueError(f"Unknown Phase 1 vehicle: {vehicle}")
    if not math.isfinite(loaded_radius) or loaded_radius <= 0:
        raise ValueError("Provide the measured vehicle-plus-load radius in metres")
    ns = vehicle.lower()
    agv = vehicle.startswith("AGV")
    config = yaml.safe_load((CONFIG / "nav2.yaml").read_text())
    local = config["local_costmap"]["local_costmap"]["ros__parameters"]
    if 2 * (loaded_radius + local["footprint_padding"]) >= min(local["width"], local["height"]):
        raise ValueError("The padded loaded radius must fit inside the local costmap")
    settings = {name: section["ros__parameters"] for name, section in config.items()
                if "ros__parameters" in section}
    settings["map_server"].update(frame_id="map", yaml_filename=str(MAP.resolve(strict=True)))
    base = f"{ns}/base_link"
    odom = f"{ns}/odom"
    settings["bt_navigator"].update(global_frame="map", robot_base_frame=base,
                                    default_nav_to_pose_bt_xml=str(CONFIG / "nav2_no_spin.xml"))
    settings["behavior_server"].update(global_frame="map", robot_base_frame=base, local_frame=odom)
    if agv:
        # Bound hybrid search on warehouse-length trips; keep the fine controller costmap.
        for plugin in settings["planner_server"]["planner_plugins"]:
            settings["planner_server"][plugin].update(
                downsample_costmap=True, downsampling_factor=4, angle_quantization_bins=48,
                analytic_expansion_max_length=10.0, downsample_obstacle_heuristic=False,
                max_iterations=3_000_000, max_planning_time=20.0)
    else:
        settings["planner_server"].update(planner_plugins=["GridBased"],
                                          GridBased={"plugin": "nav2_smac_planner::SmacPlanner2D",
                                                     "allow_unknown": False, "tolerance": 0.2})
        del settings["planner_server"]["ForwardOnly"]
    follow = settings["controller_server"]["FollowPath"]
    follow.update(desired_linear_vel=0.25, allow_reversing=agv, use_rotate_to_heading=not agv)
    for kind in ("local_costmap", "global_costmap"):
        costmap = config[kind][kind]["ros__parameters"]
        costmap.update(robot_base_frame=base, robot_radius=float(loaded_radius),
                       global_frame=odom if kind == "local_costmap" else "map")
        costmap["static_layer"]["map_topic"] = f"/{ns}/map"
        costmap["inflation_layer"]["inflation_radius"] = loaded_radius + 0.45
        costmap["plugins"].insert(1, "obstacle_layer")
        costmap["obstacle_layer"] = {
            "plugin": "nav2_costmap_2d::ObstacleLayer", "observation_sources": "scan",
            "scan": {"topic": f"/{ns}/scan", "data_type": "LaserScan", "marking": True,
                     "clearing": True, "expected_update_rate": 1.0},
        }
    return {ns: config}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vehicle", choices=ROSTER)
    parser.add_argument("--loaded-radius", required=True, type=float, help="measured enclosing radius (m)")
    parser.add_argument("--print-config", action="store_true", help="inspect parameters without starting ROS")
    args = parser.parse_args()
    config = parameters(args.vehicle, args.loaded_radius)
    text = yaml.safe_dump(config, sort_keys=False)
    if args.print_config:
        print(text)
        return 0

    from launch import LaunchDescription, LaunchService
    from launch_ros.actions import Node

    ns = args.vehicle.lower()
    # Share the legacy launcher's Jazzy graph-discovery guard, not its test route.
    runpy.run_path(str(CONFIG / "nav2_launch.py"))["check_existing_nav2"](f"/{ns}")
    servers = {"map_server": "nav2_map_server", "planner_server": "nav2_planner",
               "controller_server": "nav2_controller", "behavior_server": "nav2_behaviors",
               "bt_navigator": "nav2_bt_navigator"}
    with TemporaryDirectory(prefix="warehouse-fleet-nav2-") as directory:
        path = Path(directory) / "params.yaml"
        path.write_text(text, encoding="utf-8")
        nodes = [Node(package=package, executable=name, name=name, namespace=ns,
                      parameters=[str(path)], output="screen",
                      remappings=[("/tf", "tf"), ("/tf_static", "tf_static")])
                 for name, package in servers.items()]
        nodes.append(Node(package="nav2_lifecycle_manager", executable="lifecycle_manager",
                          name="lifecycle_manager", namespace=ns, output="screen",
                          parameters=[{"use_sim_time": True, "autostart": True, "node_names": list(servers)}]))
        service = LaunchService()
        service.include_launch_description(LaunchDescription(nodes))
        return service.run()


if __name__ == "__main__":
    raise SystemExit(main())
