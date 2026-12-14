"""ROS2 twist control and explicitly simulation-ground-truth odometry/TF."""

import math
import os
import time

from .physics import rear_drive
from .steering_navigation import angle


class CommandGate:
    def __init__(self):
        self.armed = False
        self.latest = None

    def arm(self, enabled):
        self.armed = enabled
        self.latest = None

    def receive(self, linear, angular, now):
        rear_drive(linear, angular)
        if abs(linear) > 0.5:
            raise ValueError("ROS cmd_vel exceeds the commissioned 0.5 m/s speed limit")
        if self.armed:
            self.latest = (linear, angular, now)

    def command(self, now):
        if not self.armed or self.latest is None or now - self.latest[2] > 0.5:
            return 0.0, 0.0
        return self.latest[:2]


class RosBridge:
    def __init__(self, report_error):
        if "ROS_DOMAIN_ID" not in os.environ:
            raise ValueError("Set a dedicated ROS_DOMAIN_ID before starting Isaac Sim for ROS2 control")
        import rclpy
        from geometry_msgs.msg import TransformStamped, Twist
        from nav_msgs.msg import Odometry
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rosgraph_msgs.msg import Clock
        from sensor_msgs.msg import JointState
        from tf2_msgs.msg import TFMessage

        self.rclpy, self.report_error = rclpy, report_error
        self.TransformStamped, self.Odometry, self.Clock = TransformStamped, Odometry, Clock
        self.TFMessage, self.JointState = TFMessage, JointState
        self.context = Context()
        self.context.init(args=[])
        self.node = rclpy.create_node("warehouse_forklift", context=self.context)
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(self.node)
        self.gate = CommandGate()
        self.subscriber = self.node.create_subscription(Twist, "cmd_vel", self._receive, 1)
        self.odometry = self.node.create_publisher(Odometry, "odom", 10)
        self.transforms = self.node.create_publisher(TFMessage, "tf", 10)
        self.clock = self.node.create_publisher(Clock, "clock", 10)
        self.joints = self.node.create_publisher(JointState, "joint_states", 10)
        self.previous = None
        self.timed_out = False

    def _receive(self, message):
        try:
            if any(not math.isfinite(v) or abs(v) > 1e-8 for v in (
                message.linear.y, message.linear.z, message.angular.x, message.angular.y,
            )):
                raise ValueError("Forklift cmd_vel supports only linear.x and angular.z")
            self.gate.receive(message.linear.x, message.angular.z, time.monotonic())
            self.timed_out = False
        except ValueError as error:
            self.gate.arm(False)
            self.report_error(error)

    def update(self, sim_time, motion):
        self.executor.spin_once(timeout_sec=0)
        command = self.gate.command(time.monotonic())
        if self.gate.armed and self.gate.latest is not None and command == (0.0, 0.0) and not self.timed_out:
            if time.monotonic() - self.gate.latest[2] > 0.5:
                self.node.get_logger().warning("cmd_vel timeout: wheel drive stopped")
                self.timed_out = True
        motion.command(*command)
        pose = motion.pose()
        stamp = self.Clock().clock
        ns = max(0, round(sim_time * 1_000_000_000))
        stamp.sec, stamp.nanosec = divmod(ns, 1_000_000_000)
        clock = self.Clock()
        clock.clock = stamp
        self.clock.publish(clock)
        odom = self.Odometry()
        odom.header.stamp, odom.header.frame_id, odom.child_frame_id = stamp, "odom", "base_link"
        odom.pose.pose.position.x, odom.pose.pose.position.y = pose[:2]
        odom.pose.pose.orientation.z, odom.pose.pose.orientation.w = math.sin(pose[2] / 2), math.cos(pose[2] / 2)
        if self.previous is not None and sim_time > self.previous[0]:
            then, before = self.previous
            dt = sim_time - then
            vx, vy = (pose[0] - before[0]) / dt, (pose[1] - before[1]) / dt
            odom.twist.twist.linear.x = math.cos(pose[2]) * vx + math.sin(pose[2]) * vy
            odom.twist.twist.linear.y = -math.sin(pose[2]) * vx + math.cos(pose[2]) * vy
            odom.twist.twist.angular.z = angle(pose[2] - before[2]) / dt
        self.previous = sim_time, pose
        self.odometry.publish(odom)
        base = self.TransformStamped()
        base.header, base.child_frame_id = odom.header, "base_link"
        base.transform.translation.x, base.transform.translation.y = pose[:2]
        base.transform.rotation = odom.pose.pose.orientation
        world = self.TransformStamped()
        world.header.stamp, world.header.frame_id, world.child_frame_id = stamp, "map", "odom"
        world.transform.rotation.w = 1.0
        self.transforms.publish(self.TFMessage(transforms=[world, base]))
        joints = self.JointState()
        joints.header.stamp = stamp
        joints.name = list(motion.robot.dof_names)
        joints.position = [float(v) for v in motion.robot.get_dof_positions().numpy()[0]]
        joints.velocity = [float(v) for v in motion.robot.get_dof_velocities().numpy()[0]]
        self.joints.publish(joints)

    def close(self):
        self.gate.arm(False)
        self.executor.remove_node(self.node)
        self.executor.shutdown()
        self.node.destroy_node()
        self.context.shutdown()
