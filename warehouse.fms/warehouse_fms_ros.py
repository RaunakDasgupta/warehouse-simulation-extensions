"""ROS-process message adapter; importing this module does not load Kit or ROS."""


def to_navigate_to_pose_goal(goal, *, stamp):
    """Convert one preflight goal with a caller-supplied builtin_interfaces/Time."""
    from nav2_msgs.action import NavigateToPose

    request = NavigateToPose.Goal()
    request.pose.header.frame_id = goal["frame_id"]
    request.pose.header.stamp = stamp
    pose = request.pose.pose
    pose.position.x, pose.position.y, pose.position.z = map(float, goal["position"])
    q = pose.orientation
    q.x, q.y, q.z, q.w = map(float, goal["orientation"])
    return request
