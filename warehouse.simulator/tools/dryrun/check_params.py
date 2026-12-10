"""Prints the Nav2 parameters the fleet launch file really produces for one vehicle (run inside the pixi ROS environment):

    pixi run --as-is --manifest-path <jazzy_ws>\\pixi.toml python check_params.py agv_01
"""
import importlib.util
import sys
from pathlib import Path

import yaml
from launch import LaunchContext
from nav2_common.launch import RewrittenYaml

CONFIG = Path(__file__).resolve().parents[3] / "warehouse.vehicles" / "config"
vehicle = sys.argv[1] if len(sys.argv) > 1 else "agv_01"
spec = importlib.util.spec_from_file_location("fleet_nav2_launch", CONFIG / "fleet_nav2_launch.py")
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)
agv = vehicle.startswith("agv")
rewrites = launch.parameter_rewrites(vehicle, CONFIG.parent / "maps" / "map-20261202-112654-808738" / "map.yaml", 1.94 if agv else 0.8,
                                     CONFIG / "nav2_no_spin.xml", 2.0 if agv else 0.5, reverse=not agv)
path = RewrittenYaml(source_file=launch.fleet_source(CONFIG / "nav2.yaml"), root_key=vehicle, param_rewrites=rewrites, convert_types=True).perform(LaunchContext())
data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))[vehicle]
for node, keys in (("planner_server", ("planner_plugins", "ForwardOnly", "GridBased.lookup_table_size", "GridBased.motion_model_for_search",
                                       "GridBased.minimum_turning_radius", "GridBased.max_planning_time")),
                   ("controller_server", ("controller_frequency", "costmap_update_timeout", "FollowPath.allow_reversing", "FollowPath.lookahead_dist",
                                          "FollowPath.use_collision_detection"))):
    for key in keys:
        value = data[node]["ros__parameters"]
        for part in key.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        print(f"{node}.{key} = {value!r}")
for costmap in ("local_costmap", "global_costmap"):
    print(f"{costmap}.plugins = {data[costmap][costmap]['ros__parameters'].get('plugins')!r}")
