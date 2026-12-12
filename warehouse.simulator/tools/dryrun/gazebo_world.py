"""Gazebo (Harmonic) stand-in for Isaac in leg_test.py: same ROS interface as the Isaac scene, so the Nav2 stacks and the FMS worker run
unchanged. Per vehicle: `/<ns>/cmd_vel` in (Twist), `/<ns>/odom` and `/<ns>/tf` (`<ns>/odom -> <ns>/base_link`) out, both from the
vehicle's true pose (Isaac publishes the PhysX chassis pose, not wheel odometry), and `/clock` from the simulation.

What Gazebo adds over the kinematic stand-in: mass, acceleration limits, wheel friction and slip, steering geometry, and collisions with the
racks (walls are the occupied cells of the same Nav2 map, raised 2 m). What it does not have: Isaac's scene, PhysX tuning, the load.
The forklift steers its front wheels here; the Isaac forklift steers at the rear, so its swept path differs slightly in tight turns.
"""
import math
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

WALL_HEIGHT = 2.0


def wall_boxes(map_yaml):
    """Occupied map cells merged into rectangles (x, y, width, depth in metres, centre-based): runs per row, then identical runs in
    consecutive rows."""
    import numpy as np
    import yaml
    from PIL import Image

    meta = yaml.safe_load(Path(map_yaml).read_text(encoding="utf-8"))
    image = np.array(Image.open(Path(map_yaml).parent / meta["image"]).convert("L"))
    occupied = image < (1.0 - meta["occupied_thresh"]) * 255 if not meta.get("negate") else image > meta["occupied_thresh"] * 255
    res, (ox, oy) = meta["resolution"], meta["origin"][:2]
    rows = occupied.shape[0]
    open_runs, boxes = {}, []
    for r in range(rows):
        line = np.concatenate(([False], occupied[r], [False]))
        edges = np.flatnonzero(line[1:] != line[:-1])
        runs = set(zip(edges[::2], edges[1::2]))
        for run in list(open_runs):
            if run not in runs:
                boxes.append((run, open_runs.pop(run), r))
        for run in runs:
            open_runs.setdefault(run, r)
    boxes += [(run, start, rows) for run, start in open_runs.items()]
    result = []
    for (c0, c1), r0, r1 in boxes:  # image row 0 is the top (max y)
        w, d = (c1 - c0) * res, (r1 - r0) * res
        result.append((ox + c0 * res + w / 2, oy + (rows - r1) * res + d / 2, w, d))
    return result


def _diff_drive(ns, pose):
    """A Nova Carter-sized differential-drive AMR: 0.7 x 0.55 m chassis, 0.14 m wheels 0.5 m apart, frictionless casters."""
    x, y, h = pose
    wheel = lambda name, side: f"""
    <link name="{name}"><pose>0 {side * 0.25} 0.14 -1.5708 0 0</pose>
      <inertial><mass>3</mass><inertia><ixx>0.02</ixx><iyy>0.02</iyy><izz>0.03</izz></inertia></inertial>
      <collision name="c"><geometry><cylinder><radius>0.14</radius><length>0.06</length></cylinder></geometry></collision></link>
    <joint name="{name}_joint" type="revolute"><parent>base_link</parent><child>{name}</child><axis><xyz>0 0 1</xyz></axis></joint>"""
    caster = lambda name, dx: f"""
    <link name="{name}"><pose>{dx} 0 0.07 0 0 0</pose>
      <inertial><mass>1</mass><inertia><ixx>0.002</ixx><iyy>0.002</iyy><izz>0.002</izz></inertia></inertial>
      <collision name="c"><geometry><sphere><radius>0.07</radius></sphere></geometry>
        <surface><friction><ode><mu>0</mu><mu2>0</mu2></ode></friction></surface></collision></link>
    <joint name="{name}_joint" type="ball"><parent>base_link</parent><child>{name}</child></joint>"""
    return f"""
  <model name="{ns}"><pose>{x} {y} 0.02 0 0 {h}</pose>
    <link name="base_link"><pose>0 0 0.3 0 0 0</pose>
      <inertial><mass>40</mass><inertia><ixx>1.5</ixx><iyy>2</iyy><izz>3</izz></inertia></inertial>
      <collision name="c"><geometry><box><size>0.7 0.55 0.3</size></box></geometry></collision>
      <visual name="v"><geometry><box><size>0.7 0.55 0.3</size></box></geometry></visual></link>
    {wheel("left_wheel", 1)}{wheel("right_wheel", -1)}{caster("front_caster", 0.28)}{caster("rear_caster", -0.28)}
    <plugin filename="gz-sim-diff-drive-system" name="gz::sim::systems::DiffDrive">
      <left_joint>left_wheel_joint</left_joint><right_joint>right_wheel_joint</right_joint>
      <wheel_separation>0.5</wheel_separation><wheel_radius>0.14</wheel_radius>
      <max_linear_acceleration>1.5</max_linear_acceleration><min_linear_acceleration>-1.5</min_linear_acceleration>
      <max_angular_acceleration>3.0</max_angular_acceleration><min_angular_acceleration>-3.0</min_angular_acceleration>
      <topic>/model/{ns}/cmd_vel</topic><tf_topic>/model/{ns}/wheel_tf</tf_topic><odom_topic>/model/{ns}/wheel_odom</odom_topic>
    </plugin>{_true_pose(ns)}
  </model>"""


def _ackermann(ns, pose, turning_radius):
    """A pallet forklift: 2.2 x 1.2 m, 1500 kg, front wheels steered to the planner's minimum turning radius."""
    x, y, h = pose
    base = 1.4
    tightest = 0.8 * turning_radius  # the vehicle turns 20 % tighter than the planner assumes, so it can hold planned arcs
    limit = math.asin(min(1.0, base / tightest))  # the plugin's own rule: tightest radius = wheel base / sin(steering_limit)
    inner = math.atan2(base, tightest - 0.55)  # the inside wheel steers further than the vehicle's mean angle

    def wheel(name, dx, dy, steer):
        hub = f"{name}_steer" if steer else "base_link"
        steering = f"""
    <link name="{name}_steer"><pose>{dx} {dy} 0.25 0 0 0</pose>
      <inertial><mass>5</mass><inertia><ixx>0.05</ixx><iyy>0.05</iyy><izz>0.05</izz></inertia></inertial></link>
    <joint name="{name}_steer_joint" type="revolute"><parent>base_link</parent><child>{name}_steer</child>
      <axis><xyz>0 0 1</xyz><limit><lower>{-inner}</lower><upper>{inner}</upper><effort>1e6</effort></limit></axis></joint>""" if steer else ""
        return steering + f"""
    <link name="{name}"><pose>{dx} {dy} 0.25 -1.5708 0 0</pose>
      <inertial><mass>20</mass><inertia><ixx>0.4</ixx><iyy>0.4</iyy><izz>0.6</izz></inertia></inertial>
      <collision name="c"><geometry><cylinder><radius>0.25</radius><length>0.2</length></cylinder></geometry></collision></link>
    <joint name="{name}_joint" type="revolute"><parent>{hub}</parent><child>{name}</child><axis><xyz>0 0 1</xyz></axis></joint>"""
    return f"""
  <model name="{ns}"><pose>{x} {y} 0.02 0 0 {h}</pose>
    <link name="base_link"><pose>0 0 0.6 0 0 0</pose>
      <inertial><mass>1500</mass><inertia><ixx>300</ixx><iyy>700</iyy><izz>800</izz></inertia></inertial>
      <collision name="c"><geometry><box><size>2.2 1.2 0.6</size></box></geometry></collision>
      <visual name="v"><geometry><box><size>2.2 1.2 0.6</size></box></geometry></visual></link>
    {wheel("front_left", base / 2, 0.55, True)}{wheel("front_right", base / 2, -0.55, True)}
    {wheel("rear_left", -base / 2, 0.55, False)}{wheel("rear_right", -base / 2, -0.55, False)}
    <plugin filename="gz-sim-ackermann-steering-system" name="gz::sim::systems::AckermannSteering">
      <left_joint>rear_left_joint</left_joint><right_joint>rear_right_joint</right_joint>
      <left_steering_joint>front_left_steer_joint</left_steering_joint><right_steering_joint>front_right_steer_joint</right_steering_joint>
      <steer_p_gain>10.0</steer_p_gain>  <!-- default 1.0 lags the commanded angle and the forklift weaves -->
      <kingpin_width>1.1</kingpin_width><steering_limit>{limit}</steering_limit><wheel_base>{base}</wheel_base>
      <wheel_separation>1.1</wheel_separation><wheel_radius>0.25</wheel_radius>
      <max_acceleration>1.0</max_acceleration><min_acceleration>-1.0</min_acceleration>
      <topic>/model/{ns}/cmd_vel</topic><tf_topic>/model/{ns}/wheel_tf</tf_topic><odom_topic>/model/{ns}/wheel_odom</odom_topic>
    </plugin>{_true_pose(ns)}
  </model>"""


def _true_pose(ns):
    return f"""
    <plugin filename="gz-sim-odometry-publisher-system" name="gz::sim::systems::OdometryPublisher">
      <odom_frame>{ns}/odom</odom_frame><robot_base_frame>{ns}/base_link</robot_base_frame><dimensions>2</dimensions>
      <odom_publish_frequency>50</odom_publish_frequency><odom_topic>/{ns}/odom_gz</odom_topic><tf_topic>/{ns}/tf_gz</tf_topic>
    </plugin>"""


def write_world(map_yaml, vehicles, folder):
    """vehicles: {namespace: (pose, drive, turning_radius)}. Returns (world.sdf, bridge.yaml)."""
    walls = "".join(f"""
    <collision name="w{i}"><pose>{x:.3f} {y:.3f} {WALL_HEIGHT / 2} 0 0 0</pose><geometry><box><size>{w:.3f} {d:.3f} {WALL_HEIGHT}</size></box></geometry></collision>"""
                    for i, (x, y, w, d) in enumerate(wall_boxes(map_yaml)))
    models = "".join(_diff_drive(ns, pose) if drive == "diff" else _ackermann(ns, pose, turning) for ns, (pose, drive, turning) in vehicles.items())
    world = f"""<?xml version="1.0"?>
<sdf version="1.9"><world name="warehouse">
  <physics name="1ms" type="ignored"><max_step_size>0.002</max_step_size><real_time_factor>1.0</real_time_factor></physics>
  <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
  <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
  <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
  <model name="ground"><static>true</static><link name="l">
    <collision name="c"><geometry><plane><normal>0 0 1</normal><size>1000 1000</size></plane></geometry></collision></link></model>
  <model name="racks"><static>true</static><link name="l">{walls}
  </link></model>{models}
</world></sdf>"""
    folder = Path(folder)
    (folder / "world.sdf").write_text(world, encoding="utf-8")
    bridge = ["- {ros_topic_name: /clock, gz_topic_name: /world/warehouse/clock, ros_type_name: rosgraph_msgs/msg/Clock, "
              "gz_type_name: gz.msgs.Clock, direction: GZ_TO_ROS}"]
    for ns in vehicles:
        bridge += [
            f"- {{ros_topic_name: /{ns}/cmd_vel, gz_topic_name: /model/{ns}/cmd_vel, ros_type_name: geometry_msgs/msg/Twist, "
            "gz_type_name: gz.msgs.Twist, direction: ROS_TO_GZ}",
            f"- {{ros_topic_name: /{ns}/odom, gz_topic_name: /{ns}/odom_gz, ros_type_name: nav_msgs/msg/Odometry, "
            "gz_type_name: gz.msgs.Odometry, direction: GZ_TO_ROS}",
            f"- {{ros_topic_name: /{ns}/tf, gz_topic_name: /{ns}/tf_gz, ros_type_name: tf2_msgs/msg/TFMessage, "
            "gz_type_name: gz.msgs.Pose_V, direction: GZ_TO_ROS}",
        ]
    (folder / "bridge.yaml").write_text("\n".join(bridge) + "\n", encoding="utf-8")
    return folder / "world.sdf", folder / "bridge.yaml"


def _bridge_executable():
    """ros_gz_bridge's parameter_bridge, found through the ament index (`ros2 run` is not in every Jazzy environment)."""
    from ament_index_python.packages import get_package_prefix

    folder = Path(get_package_prefix("ros_gz_bridge")) / "lib" / "ros_gz_bridge"
    return str(next(p for p in (folder / "parameter_bridge.exe", folder / "parameter_bridge") if p.exists()))


class GazeboWorld:
    """Same interface as leg_test.World: pose(vehicle), trace, close()."""

    def __init__(self, map_yaml, starts, drives, turning, kill, logs):
        import rclpy
        from nav_msgs.msg import Odometry

        folder = Path(tempfile.mkdtemp(prefix="warehouse_gz_"))
        world, bridge = write_world(map_yaml, {v.lower(): (starts[v], drives[v], turning[v]) for v in starts}, folder)
        self._kill = kill
        env = dict(os.environ, GZ_SIM_RESOURCE_PATH=str(folder))
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        self.processes = [
            subprocess.Popen(["gz", "sim", "-s", "-r", "-v", "2", str(world)], stdout=open(logs / "gazebo.log", "w"),
                             stderr=subprocess.STDOUT, env=env, **group),
            subprocess.Popen([_bridge_executable(), "--ros-args", "-p", f"config_file:={bridge}"],
                             stdout=open(logs / "bridge.log", "w"), stderr=subprocess.STDOUT, **group),
        ]
        rclpy.init(args=[])
        self.node = rclpy.create_node("leg_test_gazebo")
        self.state, self.trace, self.lock, self.start = {}, {v: [] for v in starts}, threading.Lock(), time.monotonic()
        for v in starts:
            self.node.create_subscription(Odometry, f"/{v.lower()}/odom", lambda msg, v=v: self._odom(v, msg), 10)
        threading.Thread(target=lambda: rclpy.spin(self.node), daemon=True).start()

    def _odom(self, vehicle, msg):
        p, q, t = msg.pose.pose.position, msg.pose.pose.orientation, msg.twist.twist
        heading = 2 * math.atan2(q.z, q.w)
        with self.lock:
            self.state[vehicle] = (p.x, p.y, heading)
        now = time.monotonic() - self.start
        rows = self.trace[vehicle]
        if not rows or now - rows[-1][0] >= 1.0:
            rows.append((round(now, 1), round(p.x, 2), round(p.y, 2), round(math.degrees(heading)), round(t.linear.x, 2), round(t.angular.z, 2)))

    def pose(self, vehicle):
        with self.lock:
            return self.state.get(vehicle, (math.nan, math.nan, math.nan))

    def close(self):
        import rclpy

        for process in self.processes:
            self._kill(process)
        self.node.destroy_node()
        rclpy.try_shutdown()
