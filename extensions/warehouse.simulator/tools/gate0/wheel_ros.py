"""External Jazzy peer. Never advertise or command the public fleet cmd_vel topic."""
import math
import os
import time

import rclpy
from rclpy.qos import qos_profile_sensor_data
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from tf2_msgs.msg import TFMessage
from wheel_common import NONCE, RUN, TOPIC, save


def main():
    from rclpy.utilities import get_rmw_implementation_identifier
    if (get_rmw_implementation_identifier() != "rmw_fastrtps_cpp" or os.environ["ROS_LOCALHOST_ONLY"] != "1"):
        raise RuntimeError("expected loopback Fast DDS before initialization")
    rclpy.init()
    name = "wheel_peer_" + NONCE
    node = rclpy.create_node(name, enable_rosout=False, start_parameter_services=False)

    def spin(duration):
        until = time.monotonic() + duration
        while time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=.02)

    for _ in range(12):
        spin(.25)
        if node.get_node_names_and_namespaces() != [(name, "/")]:
            raise RuntimeError("private domain is occupied")
        if set(dict(node.get_topic_names_and_types())) - {"/parameter_events", "/rosout"}:
            raise RuntimeError("unexpected preflight endpoints")
    save("empty", other_nodes=0, topics=node.get_topic_names_and_types(), discovery_seconds=3,
         rmw=get_rmw_implementation_identifier(), domain=node.context.get_domain_id())
    frames = ("agv_01/odom", "agv_01/base_link")
    pose, counts = {}, {"odom": 0, "tf": 0}

    def measure(kind, header, child, xyz):
        if (header.frame_id, child) == frames:
            pose[kind] = (xyz.x, xyz.y, xyz.z)
            counts[kind] += 1

    def odom(m):
        measure("odom", m.header, m.child_frame_id, m.pose.pose.position)

    def tf(m):
        for t in m.transforms:
            measure("tf", t.header, t.child_frame_id, t.transform.translation)

    node.create_subscription(Odometry, "/agv_01/odom", odom, qos_profile_sensor_data)
    node.create_subscription(TFMessage, "/agv_01/tf", tf, qos_profile_sensor_data)
    deadline = time.monotonic() + 160
    while not (RUN / "baseline.json").exists() or len(pose) != 2:
        if time.monotonic() > deadline:
            raise TimeoutError("no joint baseline or paired odom/TF")
        spin(.05)
    sub = node.get_subscriptions_info_by_topic(TOPIC)
    if len(sub) != 1 or node.count_publishers(TOPIC) or sub[0].topic_type != "geometry_msgs/msg/Twist":
        raise RuntimeError("unexpected cmd endpoint")
    gid = bytes(sub[0].endpoint_gid)
    def check_peer():
        peers = node.get_node_names_and_namespaces()
        endpoints = node.get_subscriptions_info_by_topic(TOPIC)
        if len(endpoints) != 1 or bytes(endpoints[0].endpoint_gid) != gid:
            raise RuntimeError("private subscriber changed")
        # Isaac Sim 6 names each bridge node after its prim path; the fixture's own AGV_01 nodes are expected participants.
        if any(n != name and not n.startswith(("isaac", "_World_Fleet_Vehicles_AGV_01_")) for n, ns in peers):
            raise RuntimeError(f"unexpected participant: {peers}")
        if node.count_publishers(TOPIC) != 1:
            raise RuntimeError("unexpected cmd publisher")

    pub = node.create_publisher(Twist, TOPIC, 1)
    spin(.4)
    start = dict(pose)
    if math.dist(start["odom"], start["tf"]) > .03:
        raise RuntimeError("baseline ROS poses disagree")
    msg = Twist()
    msg.linear.x = .18
    check_peer()
    save("pulse", speed_m_s=.18, duration_limit_s=6.0, topic=TOPIC, subscriber=sub[0].node_name)
    until = time.monotonic() + 6.0  # the headless simulation runs well below real time, so give it wall time for a few sim seconds
    while time.monotonic() < until:
        check_peer()
        if math.dist(start["odom"], pose["odom"]) > .3:
            break  # enough motion measured: stop commanding well inside the fixture's 0.5 m limit
        pub.publish(msg)
        spin(.05)
    for _ in range(6):
        check_peer()
        pub.publish(Twist())
        spin(.05)
    spin(.4)
    distances = {k: math.dist(v[:2], start[k][:2]) for k, v in pose.items()}
    save("ros", passed=all(.015 < d < .5 for d in distances.values())
         and math.dist(pose["odom"], pose["tf"]) < .03, counts=counts, frames=frames,
         start=start, end=pose, planar_displacement_m=distances)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
