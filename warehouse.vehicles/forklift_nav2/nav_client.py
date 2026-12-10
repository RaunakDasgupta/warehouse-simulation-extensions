"""Run in pixi's ROS environment, not inside Isaac's Python interpreter."""

import json
import math
import os
from pathlib import Path as FilePath
import queue
import sys
import threading
import time

if __package__:
    from .robot import ros_namespace
    from .docking import MAX_DOCK_GAP, MIN_DOCK_GAP, approach_path, dock_reached, rear_dock_reached, staging_pose
    from .routing import path_cost, route_options
else:
    from robot import ros_namespace
    from docking import MAX_DOCK_GAP, MIN_DOCK_GAP, approach_path, dock_reached, rear_dock_reached, staging_pose
    from routing import path_cost, route_options

BACKUP_SPEED = 0.15
MAX_BACKUP_DISTANCE = 5.0
LIFECYCLE_CHECK_INTERVAL = 1.0
LIFECYCLE_TIMEOUT = 5.0


class StopMonitor:
    def __init__(self):
        self.reset()

    def reset(self):
        self.last = None
        self.since = None

    def update(self, linear, angular, now, stamp_age=0.0):
        if (not math.isfinite(linear) or not math.isfinite(angular) or
                not math.isfinite(stamp_age) or abs(stamp_age) > 0.5 or
                abs(linear) > 0.03 or abs(angular) > 0.03):
            self.reset()
            return
        if self.last is None or now - self.last > 0.5:
            self.since = now
        self.last = now

    def stopped(self, now):
        return (self.last is not None and self.since is not None and
                now - self.last <= 0.5 and now - self.since >= 0.5)


def validate_goals(goals):
    def finite(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    def pose(value):
        return isinstance(value, list) and len(value) == 3 and all(finite(item) for item in value)

    def valid(goal):
        if isinstance(goal, dict):
            if set(goal) in ({"backup"}, {"undock"}):
                distance = next(iter(goal.values()))
                return finite(distance) and 0 < distance <= MAX_BACKUP_DISTANCE
            if set(goal) == {"transit", "via"}:
                options = goal["transit"]
                return (isinstance(options, list) and 1 <= len(options) <= 4 and
                        all(pose(option) for option in options) and
                        (goal["via"] is None or pose(goal["via"])))
            if set(goal) in ({"dock"}, {"rear_dock"}, {"depart"}, {"forward"}):
                return pose(next(iter(goal.values())))
            return False
        return pose(goal)

    if not isinstance(goals, list) or not goals or not all(valid(goal) for goal in goals):
        raise ValueError("Navigation requires finite [x, y, yaw], forward/dock poses, or valid backup/undock steps")
    return goals


def main():
    import rclpy
    from action_msgs.msg import GoalStatus, GoalStatusArray
    from action_msgs.srv import CancelGoal
    from geometry_msgs.msg import PoseStamped
    from nav2_msgs.action import BackUp, ComputePathThroughPoses, FollowPath, NavigateToPose
    from nav_msgs.msg import Odometry, Path
    from rclpy.action import ActionClient
    from rclpy.parameter import Parameter
    from lifecycle_msgs.srv import GetState

    namespace = ros_namespace(os.environ.get("FORKLIFT_NAV2_NAMESPACE", "/forklift_agv"))
    rclpy.init()
    node = rclpy.create_node("forklift_agv_mission_client", parameter_overrides=[Parameter("use_sim_time", value=True)])
    client = ActionClient(node, NavigateToPose, f"{namespace}/navigate_to_pose")
    backup_client = ActionClient(node, BackUp, f"{namespace}/backup")
    dock_client = ActionClient(node, FollowPath, f"{namespace}/docking/follow_path")
    undock_client = ActionClient(node, BackUp, f"{namespace}/docking/backup")
    transit_client = ActionClient(node, FollowPath, f"{namespace}/follow_path")
    planner_client = ActionClient(node, ComputePathThroughPoses, f"{namespace}/compute_path_through_poses")
    lifecycle = node.create_client(GetState, f"{namespace}/bt_navigator/get_state")
    cancel_client = node.create_client(
        CancelGoal, f"{namespace}/navigate_to_pose/_action/cancel_goal")
    dock_lifecycle = node.create_client(GetState, f"{namespace}/docking/controller_server/get_state")
    inbox = queue.Queue()
    state = {
        "goals": [], "index": 0, "handle": None, "pending": False, "cancel": False,
        "mission": None, "active_goal_ids": set(), "status_sequence": 0,
        "cancel_all_ids": set(), "cancel_all_sequence": 0, "settling": None,
        "guarded": False, "guard_wait": None, "verify_dock": None, "pose": None,
        "path": None, "route_search": None, "transit_path": None,
        "require_docking": True,
        "require_odometry": False, "odometry_at": None,
    }
    stop_monitor = StopMonitor()

    def emit(event, **values):
        print(json.dumps(dict(event=event, mission=state["mission"], **values)), flush=True)

    def read_commands():
        for line in sys.stdin:
            try:
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("Navigation command must be a JSON object")
                inbox.put(message)
            except (json.JSONDecodeError, ValueError) as error:
                inbox.put({"command": "invalid", "error": str(error)})
        inbox.put({"command": "shutdown"})

    threading.Thread(target=read_commands, daemon=True).start()

    def fail(message):
        emit("error", message=message)

    def action_status(message):
        state["status_sequence"] += 1
        active = (GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING)
        state["active_goal_ids"] = {
            tuple(item.goal_info.goal_id.uuid)
            for item in message.status_list if item.status in active
        }
        if (state["cancel_all_ids"] and
                state["status_sequence"] > state["cancel_all_sequence"] and
                not state["cancel_all_ids"].intersection(state["active_goal_ids"])):
            state["cancel_all_ids"] = set()
            emit("cancelled")

    node.create_subscription(
        GoalStatusArray, f"{namespace}/navigate_to_pose/_action/status", action_status, 10)

    def odometry(message):
        twist = message.twist.twist
        stamp = message.header.stamp
        stamp_ns = stamp.sec * 1_000_000_000 + stamp.nanosec
        age = (node.get_clock().now().nanoseconds - stamp_ns) / 1_000_000_000
        linear = math.hypot(twist.linear.x, twist.linear.y, twist.linear.z)
        angular = math.hypot(twist.angular.x, twist.angular.y, twist.angular.z)
        stop_monitor.update(linear, angular, time.monotonic(), age)
        p, q = message.pose.pose.position, message.pose.pose.orientation
        values = (p.x, p.y, p.z, q.x, q.y, q.z, q.w, linear, angular, age)
        state["odometry_at"] = (
            time.monotonic()
            if (message.header.frame_id and all(math.isfinite(value) for value in values)
                and abs(q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w - 1) <= 0.01 and abs(age) <= 0.5)
            else None)
        if state["guarded"] and (linear > 0.005 or angular > 0.005):
            stop_monitor.reset()
        if state["guarded"]:
            p, q = message.pose.pose.position, message.pose.pose.orientation
            values = (p.x, p.y, q.x, q.y, q.z, q.w)
            if (message.header.frame_id != "forklift_agv/odom" or
                    not all(math.isfinite(value) for value in values) or
                    abs(sum(value * value for value in values[2:]) - 1) > 0.01 or abs(age) > 0.5):
                state["pose"] = None
            else:
                yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y**2 + q.z**2))
                state["pose"] = (p.x, p.y, yaw), time.monotonic()

    node.create_subscription(Odometry, f"{namespace}/odom", odometry, 10)

    def cancel_all_received(future):
        try:
            response = future.result()
        except Exception as error:
            fail(f"Nav2 cancellation failed: {error}")
            return
        goals = {tuple(info.goal_id.uuid) for info in response.goals_canceling}
        if not goals:
            if state["active_goal_ids"]:
                fail("Nav2 refused cancellation; keep wheel control disarmed")
            else:
                emit("cancelled")
            return
        state["cancel_all_ids"] = goals
        state["cancel_all_sequence"] = state["status_sequence"]

    def cancelled(future):
        try:
            response = future.result()
        except Exception as error:
            fail(f"Nav2 cancellation failed: {error}")
            return
        if not response.goals_canceling:
            fail("Nav2 refused goal cancellation; keep wheel control disarmed")

    def request_cancel():
        state["cancel"] = True
        state["guard_wait"] = None
        state["verify_dock"] = None
        cancel_route_search()
        if state["handle"] is not None:
            state["handle"].cancel_goal_async().add_done_callback(cancelled)
        elif not state["pending"]:
            state["goals"] = []
            state["settling"] = None
            emit("cancelled")

    def settle():
        stop_monitor.reset()
        state["settling"] = time.monotonic()

    def result_received(future):
        try:
            result = future.result()
        except Exception as error:
            state["handle"] = None
            state["goals"] = []
            fail(f"Nav2 result failed: {error}")
            return
        state["handle"] = None
        if state["cancel"]:
            state["goals"] = []
            emit("cancelled")
        elif result.status == GoalStatus.STATUS_SUCCEEDED:
            step = state["goals"][state["index"]]
            state["transit_path"] = None
            if isinstance(step, dict):
                if "dock" in step:
                    state["verify_dock"] = step["dock"], False
                elif "rear_dock" in step:
                    state["verify_dock"] = step["rear_dock"], True
            was_backup = isinstance(step, dict) and "forward" not in step
            state["index"] += 1
            has_next = state["index"] < len(state["goals"])
            next_is_backup = (has_next and isinstance(state["goals"][state["index"]], dict)
                              and "forward" not in state["goals"][state["index"]])
            if was_backup or next_is_backup:
                settle()
            elif not has_next:
                state["goals"] = []
                emit("complete")
            else:
                send_goal()
        else:
            step = state["goals"][state["index"]]
            action = next(iter(step)) if isinstance(step, dict) else "navigation"
            state["goals"] = []
            details = getattr(result, "result", None)
            code, message = getattr(details, "error_code", 0), getattr(details, "error_msg", "")
            diagnostic = f"; error code {code}" if code else ""
            if message:
                diagnostic += f": {message}" if code else f"; {message}"
            fail(f"Nav2 {action} failed with action status {result.status}{diagnostic}")

    def accepted(future):
        state["pending"] = False
        try:
            handle = future.result()
        except Exception as error:
            state["goals"] = []
            fail(f"Nav2 goal acceptance failed: {error}")
            return
        if not handle.accepted:
            state["goals"] = []
            if state["cancel"]:
                emit("cancelled")
            else:
                fail("Nav2 rejected the goal")
            return
        state["handle"] = handle
        handle.get_result_async().add_done_callback(result_received)
        if state["cancel"]:
            request_cancel()
        else:
            emit("moving", index=state["index"], total=len(state["goals"]))

    def pose_message(values):
        x, y, yaw = values
        pose = PoseStamped()
        pose.header.frame_id = "forklift_agv/map"
        pose.header.stamp = node.get_clock().now().to_msg()
        pose.pose.position.x, pose.pose.position.y = float(x), float(y)
        pose.pose.orientation.z, pose.pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        return pose

    def cancel_route_search():
        search, state["route_search"] = state["route_search"], None
        if search is None:
            return
        if search.get("handle") is not None:
            search["handle"].cancel_goal_async()
        elif search.get("future") is not None:
            def cancel_accepted(future):
                try:
                    handle = future.result()
                    if handle.accepted:
                        handle.cancel_goal_async()
                except Exception as error:
                    fail(f"Route-search cancellation failed: {error}")
            search["future"].add_done_callback(cancel_accepted)

    def selected_route(pose, candidate, cost, route):
        index = state["index"]
        if (index + 1 < len(state["goals"]) and isinstance(state["goals"][index + 1], dict) and
                "rear_dock" in state["goals"][index + 1]):
            state["goals"][index + 1]["rear_dock"] = list(staging_pose(pose))
        emit("route_selected", index=index, total=len(state["goals"]),
             candidate=candidate, route=route, via=route == "h2",
             seconds=cost[0], turns=cost[1], distance=cost[2])

    def begin_route_search(step):
        measured = state["pose"]
        if measured is None or time.monotonic() - measured[1] > 0.5:
            state["goals"] = []
            fail("Transit selection requires fresh measured odometry")
            return
        for candidate, pose in enumerate(step["transit"]):
            if (math.dist(measured[0][:2], pose[:2]) <= 0.005 and
                    abs((measured[0][2] - pose[2] + math.pi) % (2 * math.pi) - math.pi) <= 0.02):
                selected_route(pose, candidate, (0, 0, 0), "direct")
                state["index"] += 1
                settle()
                return
        if not planner_client.server_is_ready() or not transit_client.server_is_ready():
            state["goals"] = []
            fail("Nav2 transit planner/controller action servers are unavailable")
            return
        state["route_search"] = {
            "start": measured[0], "options": route_options(measured[0], step),
            "future": None, "handle": None, "best": None, "failures": [],
        }

    def advance_route_search(now):
        search = state["route_search"]
        if search is None:
            return
        future = search["future"]
        if future is not None:
            if not future.done():
                if now > search["deadline"]:
                    cancel_route_search()
                    state["goals"] = []
                    fail("Nav2 route-search timed out; no transit motion was authorized")
                return
            try:
                response = future.result()
                if search["handle"] is None:
                    if not response.accepted:
                        raise ValueError("Nav2 rejected a route candidate")
                    search["handle"] = response
                    search["future"] = response.get_result_async()
                    search["deadline"] = now + 35
                    return
                if response.status != GoalStatus.STATUS_SUCCEEDED:
                    raise ValueError(
                        f"Nav2 route candidate failed: {response.result.error_code} {response.result.error_msg}")
                path = response.result.path
                if path.header.frame_id != "forklift_agv/map":
                    raise ValueError("Nav2 returned a transit path outside the map frame")
                poses = []
                for item in path.poses:
                    p, q = item.pose.position, item.pose.orientation
                    poses.append((p.x, p.y, math.atan2(2 * (q.w*q.z + q.x*q.y),
                                                     1 - 2 * (q.y*q.y + q.z*q.z))))
                cost = path_cost(poses)
                if search["best"] is None or cost < search["best"][0]:
                    search["best"] = cost, search["option"], path
            except Exception as error:
                search["failures"].append(str(error))
                emit("log", message=f"Discarding transit candidate: {error}")
            search["future"], search["handle"] = None, None
        while search["options"]:
            option = search["options"].pop(0)
            if search["best"] is not None and option["lower_bound"] > search["best"][0][0]:
                continue
            goal = ComputePathThroughPoses.Goal()
            goal.use_start, goal.planner_id = True, "ForwardOnly"
            goal.start = pose_message(search["start"])
            goal.goals = [pose_message(pose) for pose in option["poses"]]
            search["option"], search["deadline"] = option, now + 15
            try:
                search["future"] = planner_client.send_goal_async(goal)
            except Exception as error:
                cancel_route_search()
                state["goals"] = []
                fail(f"Nav2 route submission failed: {error}")
            return
        state["route_search"] = None
        if search["best"] is None:
            state["goals"] = []
            fail("No feasible Nav2 transit route: " + "; ".join(search["failures"]))
            return
        cost, option, state["transit_path"] = search["best"]
        measured = state["pose"]
        if (measured is None or now - measured[1] > 0.5 or
                math.dist(measured[0][:2], search["start"][:2]) > 0.05 or
                abs((measured[0][2] - search["start"][2] + math.pi) % (2 * math.pi) - math.pi) > 0.04):
            state["goals"] = []
            state["transit_path"] = None
            fail("Forklift moved during route search or odometry became stale; retry from its measured pose")
            return
        selected_route(option["poses"][-1], option["candidate"], cost, option["route"])
        if search["failures"]:
            emit("log", message=f"{len(search['failures'])} infeasible transit candidates were excluded")
        send_goal()

    def send_goal(authorized=False):
        index, mission, total = state["index"], state["mission"], len(state["goals"])
        step = state["goals"][index]
        precision = next((key for key in ("dock", "rear_dock", "depart")
                          if isinstance(step, dict) and key in step), None)
        if isinstance(step, dict) and "transit" in step and state["transit_path"] is None:
            begin_route_search(step)
            return
        if state["guarded"] and not authorized:
            state["path"] = None
            if precision is not None:
                measured = state["pose"]
                try:
                    if measured is None or time.monotonic() - measured[1] > 0.5:
                        raise ValueError("Precision path requires fresh measured odometry")
                    state["path"] = approach_path(measured[0], step[precision], reverse=precision == "rear_dock")
                except ValueError as error:
                    state["goals"] = []
                    fail(str(error))
                    return
            state["guard_wait"] = index
            emit("command_request", index=index, total=total, path=state["path"])
            return
        if precision is not None or isinstance(step, dict) and "transit" in step:
            if precision is not None and not state["path"]:
                if precision != "depart":
                    state["verify_dock"] = step[precision], precision == "rear_dock"
                state["index"] += 1
                settle()
                return
            goal = FollowPath.Goal()
            if precision is not None:
                goal.path = Path()
                goal.path.header.frame_id = "forklift_agv/map"
                goal.path.header.stamp = node.get_clock().now().to_msg()
                goal.path.poses = [pose_message(pose) for pose in state["path"]]
            else:
                goal.path = state["transit_path"]
            goal.controller_id = "ReverseDock" if precision == "rear_dock" else "FollowPath"
            goal.goal_checker_id = "rear_goal_checker" if precision == "rear_dock" else "goal_checker"
            action_client = dock_client if precision is not None else transit_client
            def feedback_distance(feedback):
                return float(feedback.distance_to_goal)
        elif isinstance(step, dict) and ("backup" in step or "undock" in step):
            distance = step.get("backup", step.get("undock"))
            goal = BackUp.Goal()
            goal.target.x = -float(distance)
            goal.speed = BACKUP_SPEED
            goal.time_allowance.sec = math.ceil(distance / BACKUP_SPEED * 3 + 10)
            action_client = undock_client if "undock" in step else backup_client
            def feedback_distance(feedback):
                traveled = float(feedback.distance_traveled)
                return max(0.0, distance - traveled) if math.isfinite(traveled) and traveled >= 0 else math.nan
        else:
            forward_only = isinstance(step, dict) and "forward" in step
            x, y, yaw = step["forward"] if forward_only else step
            goal = NavigateToPose.Goal()
            goal.behavior_tree = (
                str(FilePath(__file__).parents[1] / "config" / "nav2_forward.xml") if forward_only else "")
            goal.pose.header.frame_id = "forklift_agv/map"
            goal.pose.header.stamp = node.get_clock().now().to_msg()
            goal.pose.pose.position.x, goal.pose.pose.position.y = float(x), float(y)
            goal.pose.pose.orientation.z, goal.pose.pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
            action_client = client
            def feedback_distance(feedback):
                return float(feedback.distance_remaining)
        def feedback_received(feedback):
            if (state["mission"] != mission or state["index"] != index or
                    not state["goals"] or state["cancel"]):
                return
            distance = feedback_distance(feedback.feedback)
            if not math.isfinite(distance) or distance < 0:
                fail("Nav2 returned an invalid remaining distance")
                return
            emit("feedback", index=index, total=total, distance=distance)

        state["pending"] = True
        action_client.send_goal_async(goal, feedback_callback=feedback_received).add_done_callback(accepted)

    started, connected = time.monotonic(), False
    lifecycle_check, lifecycle_sent, next_check, last_available = None, 0.0, 0.0, started
    dock_check, dock_active, dock_sent = None, False, 0.0
    def unavailable(message, now):
        nonlocal connected, started
        connected, started = False, now
        state["cancel"] = True
        if state["settling"] is not None:
            state["settling"] = None
            state["goals"] = []
        state["guard_wait"] = None
        state["verify_dock"] = None
        cancel_route_search()
        emit("unavailable", message=message)

    try:
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.05)
            advance_route_search(time.monotonic())
            if state["settling"] is not None:
                now = time.monotonic()
                if stop_monitor.stopped(now):
                    state["settling"] = None
                    if state["verify_dock"] is not None:
                        measured, (goal, rear) = state["pose"], state["verify_dock"]
                        state["verify_dock"] = None
                        if (measured is None or now - measured[1] > 0.5 or
                                not (rear_dock_reached if rear else dock_reached)(measured[0], goal)):
                            state["goals"] = []
                            gap = "10-15" if rear else f"{MIN_DOCK_GAP*100:g}-{MAX_DOCK_GAP*100:g}"
                            fail(f"Docking finished outside the {gap} cm gap or alignment tolerance")
                            continue
                        emit("docked", pose=list(measured[0]), goal=goal, rear=rear,
                             index=state["index"] - 1, total=len(state["goals"]))
                    if state["index"] == len(state["goals"]):
                        state["goals"] = []
                        emit("complete")
                    else:
                        send_goal()
                elif now - state["settling"] > 15:
                    state["settling"] = None
                    state["goals"] = []
                    fail("Forklift did not stop with fresh odometry before the next maneuver")
            now = time.monotonic()
            if dock_check is not None and dock_check.done():
                try:
                    dock_active = (dock_check.result().current_state.id == 3 and
                                   dock_client.server_is_ready() and undock_client.server_is_ready())
                except Exception as error:
                    fail(f"Docking lifecycle check failed: {error}")
                    break
                dock_check = None
            elif dock_check is not None and now - dock_sent > LIFECYCLE_TIMEOUT:
                dock_lifecycle.remove_pending_request(dock_check)
                dock_check.cancel()
                dock_check, dock_active = None, False
                if connected:
                    unavailable("Docking lifecycle check timed out; wheel control must stop", now)
            if lifecycle_check is not None and lifecycle_check.done():
                try:
                    active = (lifecycle_check.result().current_state.id == 3 and
                              client.server_is_ready() and (not state["require_docking"] or dock_active)
                              and (not state["require_odometry"] or (
                                  state["odometry_at"] is not None and now - state["odometry_at"] <= 0.5)))
                except Exception as error:
                    fail(f"Nav2 lifecycle check failed: {error}")
                    break
                lifecycle_check = None
                last_available = now
                if active and not connected:
                    connected = True
                    emit("ready")
                elif not active and connected:
                    unavailable("Nav2 navigator is inactive or required odometry is stale/invalid", now)
            elif lifecycle_check is not None and now - lifecycle_sent > LIFECYCLE_TIMEOUT:
                lifecycle.remove_pending_request(lifecycle_check)
                lifecycle_check.cancel()
                lifecycle_check = None
                if dock_check is not None:
                    dock_lifecycle.remove_pending_request(dock_check)
                    dock_check.cancel()
                    dock_check = None
                dock_active = False
                if connected:
                    unavailable("Nav2 lifecycle check timed out; distance feedback is unavailable", now)
            if lifecycle_check is None and now >= next_check:
                if (lifecycle.service_is_ready() and
                        (not state["require_docking"] or dock_lifecycle.service_is_ready())):
                    lifecycle_check = lifecycle.call_async(GetState.Request())
                    if state["require_docking"] and dock_check is None:
                        dock_check = dock_lifecycle.call_async(GetState.Request())
                        dock_sent = now
                    lifecycle_sent = now
                elif connected and now - last_available > LIFECYCLE_TIMEOUT:
                    unavailable("Nav2 lifecycle service is unavailable; distance feedback is unavailable", now)
                next_check = now + LIFECYCLE_CHECK_INTERVAL
            if not connected and now - started > 180:
                emit("startup_failed",
                     message="Nav2 is not active after 180 seconds. Check Nav2 lifecycle and Zenoh router.")
                return 1
            while not inbox.empty():
                message = inbox.get_nowait()
                command = message.get("command")
                if command == "shutdown":
                    if (state["handle"] is not None or state["pending"] or state["settling"] is not None or
                            state["route_search"] is not None):
                        request_cancel()
                    return
                if command == "cancel":
                    request_cancel()
                elif command == "configure":
                    if (state["handle"] is not None or state["pending"] or
                            state["settling"] is not None or state["guard_wait"] is not None or
                            state["route_search"] is not None):
                        fail("Cancel the active Nav2 goal before changing lifecycle requirements")
                        continue
                    if not isinstance(message.get("require_docking"), bool):
                        fail("require_docking must be a Boolean")
                        continue
                    if not isinstance(message.get("require_odometry", False), bool):
                        fail("require_odometry must be a Boolean")
                        continue
                    state["require_docking"] = message["require_docking"]
                    state["require_odometry"] = message.get("require_odometry", False)
                    state["mission"] = message.get("mission")
                    connected, started, dock_active = False, now, False
                    if dock_check is not None:
                        dock_lifecycle.remove_pending_request(dock_check)
                        dock_check.cancel()
                        dock_check = None
                elif command == "command_ready":
                    if (message.get("mission") == state["mission"] and
                            message.get("index") == state["guard_wait"] and
                            state["guard_wait"] is not None and not state["cancel"]):
                        state["guard_wait"] = None
                        send_goal(authorized=True)
                elif command == "cancel_all":
                    state["mission"] = message.get("mission")
                    if not cancel_client.service_is_ready():
                        fail("Nav2 cancellation service is not ready; keep wheel control disarmed")
                        continue
                    request = CancelGoal.Request()
                    request.goal_info.goal_id.uuid = [0] * 16
                    request.goal_info.stamp.sec = 0
                    request.goal_info.stamp.nanosec = 0
                    try:
                        cancel_client.call_async(request).add_done_callback(cancel_all_received)
                    except Exception as error:
                        fail(f"Nav2 cancellation failed: {error}")
                elif command == "navigate":
                    if (state["handle"] is not None or state["pending"] or
                            state["settling"] is not None or state["guard_wait"] is not None or
                            state["route_search"] is not None):
                        fail("Cancel the active Nav2 goal before sending another")
                        continue
                    try:
                        goals = validate_goals(message["goals"])
                    except (ValueError, KeyError, TypeError) as error:
                        fail(str(error))
                        continue
                    if not connected:
                        fail("Nav2 is not ready")
                        continue
                    if any(isinstance(goal, dict) and "backup" in goal for goal in goals) and not backup_client.server_is_ready():
                        fail("Nav2 backup action is not ready")
                        continue
                    if (any(isinstance(goal, dict) and any(
                            key in goal for key in ("dock", "rear_dock", "depart", "undock", "transit")) for goal in goals)
                            and (message.get("guarded") is not True or not state["require_docking"]
                                 or not dock_active or not dock_client.server_is_ready()
                                 or not undock_client.server_is_ready())):
                        fail("Precision docking requires the clearance guard and active docking action servers")
                        continue
                    state.update(goals=goals, index=0, cancel=False, mission=message.get("mission"),
                                 guarded=message.get("guarded") is True, guard_wait=None, verify_dock=None)
                    state["transit_path"] = None
                    if isinstance(goals[0], dict) and "forward" not in goals[0]:
                        settle()
                    else:
                        send_goal()
                elif command != "cancel":
                    fail("Invalid navigation command")
    finally:
        cancel_route_search()
        client.destroy()
        backup_client.destroy()
        dock_client.destroy()
        undock_client.destroy()
        transit_client.destroy()
        planner_client.destroy()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
