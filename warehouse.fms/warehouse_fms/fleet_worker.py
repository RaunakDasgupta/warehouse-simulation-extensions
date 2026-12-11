"""Single-vehicle transit worker: plans a path, waits for the FMS grant, follows it. One long-lived process per vehicle (`serve`).
Run directly in the ROS Jazzy Python."""

import json
import math
import os
from pathlib import Path
import queue
import runpy
import signal
import sys
import threading
import time
import uuid

from carter_worker import GoalShutdownError, near_pose
from authored_route import densify, poses, validate_routes
from route_preflight import VEHICLE_ROLES


to_pose = runpy.run_path(str(Path(__file__).resolve().parents[1] / "warehouse_fms_ros.py"))[
    "to_navigate_to_pose_goal"]
GRANT_TIMEOUT = 15 * 60
# A new ROS process takes tens of seconds to discover the Nav2 services and the TF stream while the (slow) simulation is running.
DISCOVERY_SECONDS, CALL_SECONDS = 90, 30
XY_TOLERANCE, YAW_TOLERANCE = 0.25, 0.35
LINE_UP_METRES, SHORT_PIECE_METRES = 3.0, 2.0  # forklifts back straight out of a port and line up 3 m before the next one
CUSP_REPLANS = 5  # per leg: after each change of direction the rest is planned again from where the vehicle really is
START_TOLERANCE = 0.6  # how far the robot may be from the first point of its authored route


class Commands:
    def __init__(self):
        self.pending = queue.Queue(maxsize=8)
        self.stopped = threading.Event()
        self.reason = "worker interrupted"
        # A long-lived worker serves many jobs, so a cancel belongs to the job whose plan it follows, not to the process.
        self.plan_seq = self.job_seq = 0
        self.cancelled_seq = -1

    def stop(self, reason):
        self.reason = reason
        self.stopped.set()

    def read(self, stream):
        try:
            with stream:
                for line in stream:
                    command = json.loads(line)
                    if not isinstance(command, dict) or command.get("command") not in (
                            "plan", "grant", "replan", "cancel"):
                        raise ValueError("invalid worker command")
                    if command["command"] == "cancel":
                        self.cancelled_seq = self.plan_seq
                        continue
                    if command["command"] == "plan":
                        self.plan_seq += 1
                        command["_seq"] = self.plan_seq
                    self.pending.put_nowait((time.monotonic(), command))
        except Exception as exc:
            self.stop(f"invalid worker input: {exc}")
        else:
            self.stop("FMS stdin closed")

    def begin_job(self, request):
        self.job_seq = request.get("_seq", self.plan_seq)

    def check(self, *, allow_pending=False):
        if self.stopped.is_set():
            raise InterruptedError(self.reason)
        if self.cancelled_seq >= self.job_seq:
            raise InterruptedError("canceled by FMS")
        if not allow_pending and not self.pending.empty():
            raise ValueError("unexpected command before path offer")

    def wait_for_plan(self, spin):
        """Idle between jobs: keep the node spinning (TF and ROS discovery stay warm) and return the next plan. A grant or replan left over
        from a job that already ended is stale and dropped."""
        while True:
            if self.stopped.is_set():
                raise InterruptedError(self.reason)
            try:
                _, message = self.pending.get(timeout=0)
            except queue.Empty:
                spin(0.1)
                continue
            if message["command"] == "plan":
                return message

    def receive(self, allowed, seconds, *, offered_at=0, spin=None):
        end = time.monotonic() + seconds
        while (remaining := end - time.monotonic()) > 0:
            self.check(allow_pending=True)
            try:
                stamp, message = self.pending.get(timeout=0 if spin else min(0.1, remaining))
            except queue.Empty:
                if spin:
                    spin(min(0.1, remaining))
                continue
            if stamp < offered_at or message["command"] not in allowed:
                raise ValueError(f"unexpected {message['command']} while waiting for {'/'.join(allowed)}")
            return message
        raise TimeoutError(f"timed out after {seconds}s waiting for {'/'.join(allowed)}")


def finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def validate(request):
    goals = request.get("goals")
    if not isinstance(goals, list) or len(goals) not in (1, 2):
        raise ValueError("plan requires one or two map goals")
    for goal in goals:
        if not isinstance(goal, dict) or goal.get("frame_id") != "map":
            raise ValueError("goal frame must be map")
        for field, size in (("position", 3), ("orientation", 4)):
            parts = goal.get(field)
            if not isinstance(parts, list) or len(parts) != size or not all(map(finite, parts)):
                raise ValueError(f"invalid goal {field}")
        q = goal["orientation"]
        if q[:2] != [0, 0] or not math.isclose(math.hypot(*q), 1.0, abs_tol=1e-5):
            raise ValueError("goal requires a unit planar quaternion")
    if "radius" in request and (not finite(request["radius"]) or request["radius"] <= 0):
        raise ValueError("radius must be a positive measured loaded radius in metres")
    return goals, request.get("radius")


def direction_pieces(points):
    """Split a path at its cusps (where travel turns back on itself), the same test Nav2's RPP uses: [(first, last), ...] index
    ranges that share the cusp point. Pure pursuit cannot cross a cusp on a real vehicle: its lookahead shrinks to the cusp, and a few
    centimetres of overshoot put the target behind it, so it rocks forward and back. Driving each piece as its own goal makes the
    vehicle stop at the cusp, then set off the other way, as a forklift changes direction."""
    pieces, first, previous = [], 0, None  # previous: the last step longer than 1 mm (repeated points are not a change of direction)
    for i in range(1, len(points)):
        step = (points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1])
        if math.hypot(*step) < 1e-3:
            continue
        if previous and previous[0] * step[0] + previous[1] * step[1] < 0:
            pieces.append((first, i - 1))
            first = i - 1
        previous = step
    return pieces + [(first, len(points) - 1)]


def piece_lengths(points):
    return [sum(math.dist(points[k], points[k + 1]) for k in range(first, last)) for first, last in direction_pieces(points)]


def goal_at(x, y, heading):
    return {"frame_id": "map", "position": [x, y, 0.0], "orientation": [0.0, 0.0, math.sin(heading / 2), math.cos(heading / 2)]}


def yaw(q):
    norm = math.hypot(q.x, q.y, q.z, q.w)
    if not math.isclose(norm, 1.0, abs_tol=0.01):
        raise ValueError("invalid rotation")
    return math.atan2(2 * (q.w*q.z + q.x*q.y), norm**2 - 2 * (q.y*q.y + q.z*q.z))


class Navigation:
    def __init__(self, vehicle, node, commands):
        from nav2_msgs.action import ComputePathToPose, FollowPath
        from rclpy.action import ActionClient
        from tf2_ros import Buffer, TransformListener

        self.node, self.commands = node, commands
        self.ns = vehicle.lower()
        self.base = f"{self.ns}/base_link"
        self.tf = Buffer()
        self.listener = TransformListener(self.tf, node)
        self.clients = {action: ActionClient(node, action, name) for action, name in (
            (ComputePathToPose, "compute_path_to_pose"), (FollowPath, "follow_path"))}
        self.active = set()  # Nav2 servers seen ACTIVE; they stay so for the stack's life

    def spin(self, seconds):
        import rclpy
        rclpy.spin_once(self.node, timeout_sec=seconds)

    def wait(self, predicate, seconds, label, interruptible=True):
        end = time.monotonic() + seconds
        while (remaining := end - time.monotonic()) > 0:
            if interruptible:
                self.commands.check()
            if value := predicate():
                return value
            self.spin(min(0.1, remaining))
        raise TimeoutError(f"timed out after {seconds}s waiting for {label}")

    def verify_radius(self, radius):
        from rcl_interfaces.msg import ParameterType
        from rcl_interfaces.srv import GetParameters

        for layer in ("global_costmap", "local_costmap"):
            service = self.node.create_client(GetParameters, f"{layer}/{layer}/get_parameters")
            try:
                self.wait(service.service_is_ready, DISCOVERY_SECONDS, f"{layer} parameters")
                future = service.call_async(GetParameters.Request(
                    names=["robot_radius", "footprint_padding", "footprint"]))
                self.wait(future.done, CALL_SECONDS, f"{layer} radius")
                robot, padding, footprint = future.result().values
                if (footprint.type != ParameterType.PARAMETER_STRING or
                        footprint.string_value.strip() not in ("", "[]")):
                    raise ValueError(f"{layer} does not use a circular footprint")
                if (any(p.type != ParameterType.PARAMETER_DOUBLE or not finite(p.double_value)
                        for p in (robot, padding)) or robot.double_value <= 0 or padding.double_value < 0
                        or robot.double_value + padding.double_value < radius):
                    raise ValueError(f"{layer} padded robot radius does not cover measured {radius}m")
            finally:
                self.node.destroy_client(service)

    def wait_active(self, server):
        """An action server exists from `configure` on but rejects every goal until its lifecycle is ACTIVE, so a job dispatched while
        the stack is still starting must wait for that, not fail."""
        from lifecycle_msgs.msg import State
        from lifecycle_msgs.srv import GetState

        if server in self.active:
            return
        client = self.node.create_client(GetState, f"{server}/get_state")
        try:
            self.wait(client.service_is_ready, DISCOVERY_SECONDS, f"{server} lifecycle service")

            def active():
                future = client.call_async(GetState.Request())
                self.wait(future.done, CALL_SECONDS, f"{server} lifecycle state")
                return future.result().current_state.id == State.PRIMARY_STATE_ACTIVE
            self.wait(active, DISCOVERY_SECONDS, f"{server} to become active")
            self.active.add(server)
        finally:
            self.node.destroy_client(client)

    def pose(self, after=0):
        from rclpy.time import Time
        from tf2_ros import TransformException

        try:
            msg = self.tf.lookup_transform("map", self.base, Time())
        except TransformException:
            return None
        stamp = Time.from_msg(msg.header.stamp).nanoseconds
        if stamp <= after or not 0 <= self.node.get_clock().now().nanoseconds - stamp <= 1_000_000_000:
            return None
        p = msg.transform.translation
        if not all(map(math.isfinite, (p.x, p.y, p.z))):
            raise ValueError("invalid TF translation")
        return p.x, p.y, p.z, yaw(msg.transform.rotation)

    def cancel(self, action, name, goal_id, sent, handle, result):
        from action_msgs.msg import GoalStatus
        from action_msgs.srv import CancelGoal

        if handle is None:
            # A send timeout isn't proof the server never accepted the goal.
            client = self.node.create_client(CancelGoal, f"{name}/_action/cancel_goal")
            self.wait(client.service_is_ready, 5, "UUID cancel service", False)
            request = CancelGoal.Request()
            request.goal_info.goal_id = goal_id
            cancel = client.call_async(request)
            self.wait(cancel.done, 5, "UUID cancellation", False)
            reply = cancel.result()
            if reply.return_code == CancelGoal.Response.ERROR_GOAL_TERMINATED:
                return
            if any(bytes(g.goal_id.uuid) == bytes(goal_id.uuid) for g in reply.goals_canceling):
                service = action.Impl.GetResultService
                getter = self.node.create_client(service, f"{name}/_action/get_result")
                self.wait(getter.service_is_ready, 5, "UUID result service", False)
                result = getter.call_async(service.Request(goal_id=goal_id))
            else:
                # Cancellation may have reached the server before the send.
                if sent is None:
                    raise RuntimeError("no goal acknowledgement future; cannot exclude a late send")
                self.wait(sent.done, 5, "late acknowledgement", False)
                handle = sent.result()
        if handle is not None:
            if not handle.accepted:
                return
            cancel = handle.cancel_goal_async()
            self.wait(cancel.done, 5, "cancel acknowledgement", False)
            if cancel.result().return_code == CancelGoal.Response.ERROR_GOAL_TERMINATED:
                return
            if result is None:
                result = handle.get_result_async()
        self.wait(result.done, 10, "terminal action result after cancellation", False)
        if result.result().status not in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED,
                                          GoalStatus.STATUS_ABORTED):
            raise RuntimeError("cancel did not confirm terminal status")

    def execute(self, action, name, request, seconds):
        from action_msgs.msg import GoalStatus
        from unique_identifier_msgs.msg import UUID

        client = self.clients[action]
        self.commands.check()
        goal_id = UUID(uuid=list(uuid.uuid4().bytes))
        sent = handle = result = None
        terminal = False
        try:
            # rclpy can raise after the underlying DDS send but before returning a future.
            sent = client.send_goal_async(request, goal_uuid=goal_id)
            self.wait(sent.done, CALL_SECONDS, f"{name} acknowledgement")
            handle = sent.result()
            if not handle.accepted:
                terminal = True
                raise RuntimeError(f"{name} rejected goal")
            result = handle.get_result_async()
            self.wait(result.done, seconds, f"{name} result")
            reply = result.result()
            terminal = reply.status in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED,
                                        GoalStatus.STATUS_ABORTED)
            if reply.status != GoalStatus.STATUS_SUCCEEDED or reply.result.error_code != action.Result.NONE:
                raise RuntimeError(f"{name} status={reply.status} error={reply.result.error_code}")
            return reply.result
        finally:
            if not terminal:
                try:
                    self.cancel(action, name, goal_id, sent, handle, result)
                except Exception as exc:
                    raise GoalShutdownError(f"{name} shutdown unconfirmed: {exc}") from exc

    def plan(self, goal):
        from nav2_msgs.action import ComputePathToPose

        self.wait(self.clients[ComputePathToPose].server_is_ready, DISCOVERY_SECONDS, "compute_path_to_pose server")
        self.wait_active("planner_server")
        current = self.wait(self.pose, DISCOVERY_SECONDS, f"fresh map -> {self.base}")
        path = self.compute(goal)
        if not path.poses or path.header.frame_id != "map":
            raise ValueError("expected nonempty map path")
        if self.ns.startswith("agv"):
            path = self.lined_up(path, goal, current)
        points = []
        for pose in path.poses:
            p = pose.pose.position
            if pose.header.frame_id not in ("", "map") or not all(map(math.isfinite, (p.x, p.y, p.z))):
                raise ValueError("invalid map path pose")
            yaw(pose.pose.orientation)
            points.append([p.x, p.y])
        target = to_pose(goal, stamp=path.header.stamp).pose.pose
        if math.dist(points[-1], goal["position"][:2]) > XY_TOLERANCE:
            raise ValueError("planned endpoint outside arrival tolerance")
        last = path.poses[-1].pose
        if self.ns.startswith("agv") and abs(math.remainder(
                yaw(last.orientation) - yaw(target.orientation), math.tau)) > YAW_TOLERANCE:
            raise ValueError("hybrid plan does not achieve AGV goal heading")
        # A 2D plan may use the last segment tangent. AMRs can rotate in place;
        # never add an independent spin, recovery, or unreserved translation.
        last.orientation = target.orientation
        return path, points

    def compute(self, goal, start=None):
        from nav2_msgs.action import ComputePathToPose

        stamp = self.node.get_clock().now().to_msg()
        request = ComputePathToPose.Goal()
        request.goal = to_pose(goal, stamp=stamp).pose
        request.use_start, request.planner_id = start is not None, "GridBased"
        if start is not None:
            request.start = to_pose(start, stamp=stamp).pose
        return self.execute(ComputePathToPose, "compute_path_to_pose", request, 60).path

    def lined_up(self, path, goal, current):
        """A Reeds-Shepp plan out of or into a pallet port often starts or ends with a ~1 m three-point shuffle that a forklift cannot
        track. Back 3 m straight out of the current port if the plan starts with one, and always line up 3 m before the goal and drive
        straight in. Every part is planned by Nav2, so the costmap checks it; a straight part counts only if the planner keeps it under
        1.5x the straight distance. If any part fails, keep the original path."""
        lengths = piece_lengths([(p.pose.position.x, p.pose.position.y) for p in path.poses])
        if sum(lengths) < 2 * LINE_UP_METRES:
            return path
        x, y, _, h = current
        q = goal["orientation"]
        gx, gy, gh = goal["position"][0], goal["position"][1], 2 * math.atan2(q[2], q[3])
        depart = len(lengths) > 1 and lengths[0] < SHORT_PIECE_METRES
        start = goal_at(x - LINE_UP_METRES * math.cos(h), y - LINE_UP_METRES * math.sin(h), h) if depart else None
        # always finish with a straight run in: pure pursuit then arrives on the port's heading instead of cutting the last turn
        stage = goal_at(gx - LINE_UP_METRES * math.cos(gh), gy - LINE_UP_METRES * math.sin(gh), gh)

        def straight(to, origin=None):
            part = self.compute(to, origin)
            points = [(p.pose.position.x, p.pose.position.y) for p in part.poses]
            # Smac often overshoots the end by one 0.35 m step and comes back; the cusp checker takes such a stub as done at once
            return list(part.poses) if len(points) > 1 and sum(piece_lengths(points)) <= 1.5 * LINE_UP_METRES else None

        try:
            out = straight(start) if start else []
            middle = list(self.compute(stage, start).poses)
            into = straight(goal, stage)
        except RuntimeError:
            return path
        if out is None or into is None or not middle:
            return path
        return type(path)(header=path.header, poses=out + middle[1 if out else 0:] + into[1:])

    def authored(self, route, goal):
        """Follow the FMS's authored route instead of asking Nav2 to plan one. Same checks as a planned path."""
        from geometry_msgs.msg import PoseStamped
        from nav_msgs.msg import Path

        current = self.wait(self.pose, DISCOVERY_SECONDS, f"fresh map -> {self.base}")
        if math.dist(current[:2], route[0]) > START_TOLERANCE:
            raise ValueError("robot is not at the start of its authored route")
        if math.dist(route[-1], goal["position"][:2]) > XY_TOLERANCE:
            raise ValueError("authored route ends outside arrival tolerance")
        q = goal["orientation"]
        points = densify(route)
        path = Path()
        path.header.frame_id = "map"
        path.header.stamp = self.node.get_clock().now().to_msg()
        for x, y, heading in poses(points, 2 * math.atan2(q[2], q[3])):
            pose = PoseStamped()
            pose.header = path.header
            pose.pose.position.x, pose.pose.position.y = x, y
            pose.pose.orientation.z, pose.pose.orientation.w = math.sin(heading / 2), math.cos(heading / 2)
            path.poses.append(pose)
        return path, [list(p) for p in points]

    def follow(self, path, goal, replan=False):
        from nav2_msgs.action import FollowPath

        self.wait(self.clients[FollowPath].server_is_ready, DISCOVERY_SECONDS, "follow_path server")
        self.wait_active("controller_server")
        clock = self.node.get_clock()
        granted_at = clock.now().nanoseconds
        current = self.wait(lambda: self.pose(granted_at), CALL_SECONDS, "fresh TF at grant")
        start = path.poses[0].pose.position
        if math.dist(current[:2], (start.x, start.y)) > XY_TOLERANCE:
            raise ValueError("robot moved away from granted start")
        # One direction at a time (see direction_pieces). A vehicle reaches a cusp only roughly, so a planned path is planned again
        # from its real pose after each cusp; the replan stays local to the cusp, inside the area granted for this leg. Authored
        # routes (fixed path tables) are never replanned.
        replans = CUSP_REPLANS if replan else 0
        while True:
            pieces = direction_pieces([(p.pose.position.x, p.pose.position.y) for p in path.poses])
            first, last = pieces[0]
            request = FollowPath.Goal()
            request.path = path if len(pieces) == 1 else type(path)(header=path.header, poses=path.poses[first:last + 1])
            request.controller_id = "FollowPath"
            request.goal_checker_id = "goal_checker" if len(pieces) == 1 else "cusp_checker"
            try:
                self.execute(FollowPath, "follow_path", request, 900)
                stalled = False
            except RuntimeError as error:  # a piece the vehicle could not track (no progress): plan again from where it is
                if not replans or "status=6 error=105" not in str(error):
                    raise
                stalled = True
            if len(pieces) == 1 and not stalled:
                break
            rest = type(path)(header=path.header, poses=path.poses[last:])
            if replans:
                replans -= 1
                current = self.wait(lambda: self.pose(clock.now().nanoseconds - 1), CALL_SECONDS, "fresh TF at cusp")
                try:
                    rest = self.lined_up(self.compute(goal), goal, current) if self.ns.startswith("agv") else self.compute(goal)
                except RuntimeError:
                    if stalled:
                        raise
                    # keep the rest of the current plan
            path = rest
        after = clock.now().nanoseconds
        measured = self.wait(lambda: self.pose(after), CALL_SECONDS, "fresh post-result TF")
        q = goal["orientation"]
        target = (*goal["position"], 2 * math.atan2(q[2], q[3]))
        if not near_pose(measured, target, XY_TOLERANCE, YAW_TOLERANCE):
            raise RuntimeError("post-result map TF outside XY/heading tolerance")


def mission(nav, goals, commands, emit, routes=None):
    for index, goal in enumerate(goals):
        while True:
            path, points = nav.authored(routes[index], goal) if routes else nav.plan(goal)
            commands.check()
            offered_at = time.monotonic()
            emit(event="path", index=index, points=points)
            command = commands.receive(("grant", "replan"), GRANT_TIMEOUT,
                                       offered_at=offered_at, spin=nav.spin)
            if command["command"] == "grant":
                break
        nav.follow(path, goal, replan=not routes)
        commands.check()
        emit(event="arrived", index=index)


class ros_session:
    """The worker's ROS 2 context, node and Navigation helper, created once and released on exit."""

    def __init__(self, vehicle, commands):
        self.vehicle, self.commands, self.node = vehicle, commands, None

    def __enter__(self):
        import rclpy
        from rclpy.parameter import Parameter
        from rclpy.signals import SignalHandlerOptions

        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        try:
            self.node = rclpy.create_node("warehouse_fleet_worker", namespace=f"/{self.vehicle.lower()}",
                                          cli_args=["--ros-args", "-r", "/tf:=tf", "-r", "/tf_static:=tf_static"],
                                          parameter_overrides=[Parameter("use_sim_time", value=True)])
            return Navigation(self.vehicle, self.node, self.commands)
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_):
        import rclpy

        if self.node is not None:
            self.node.destroy_node()
        rclpy.try_shutdown()


def serve(vehicle, commands, emit):
    """Stay alive for the whole run, one job after another (the original forklift extension's long-lived sidecar pattern). Starting a ROS
    process per job meant every job paid ROS discovery again, which timed out while the simulation was busy. The node, its TF buffer and
    its action clients are created once; each job ends with an `idle` event (code 0 on success) instead of a process exit."""
    if vehicle not in VEHICLE_ROLES:
        raise ValueError("unknown fleet vehicle ID")
    with ros_session(vehicle, commands) as nav:
        emit(event="ready")
        verified = None
        while True:
            try:
                request = commands.wait_for_plan(nav.spin)
            except InterruptedError:
                return
            commands.begin_job(request)
            code = 0
            try:
                goals, radius = validate(request)
                routes = validate_routes(request)
                if radius is not None and radius != verified:
                    nav.verify_radius(radius)
                    verified = radius
                mission(nav, goals, commands, emit, routes)
                commands.check(allow_pending=True)
                emit(event="done")
            except GoalShutdownError:
                raise
            except Exception as exc:
                code = 1
                emit(event="failed", message=str(exc))
            emit(event="idle", code=code)
            if commands.stopped.is_set():
                return


def main(argv, emit):
    commands = Commands()
    try:
        if len(argv) != 1:
            raise ValueError("usage: python -u fleet_worker.py VEHICLE_ID")
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: commands.stop("worker interrupted"))
        pipe = os.fdopen(os.dup(sys.stdin.fileno()), encoding="utf-8")
        threading.Thread(target=commands.read, args=(pipe,), daemon=True).start()
        serve(argv[0], commands, emit)
    except GoalShutdownError as exc:
        # No terminal protocol event: FMS must keep the corridor locked.
        print(str(exc), file=sys.stderr, flush=True)
        return 2
    except Exception as exc:
        emit(event="failed", message=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    # Native ROS libraries can log on stdout; keep the protocol on its own FD.
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as protocol:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.exit(main(sys.argv[1:], lambda **event: print(
            json.dumps(event, allow_nan=False, separators=(",", ":")), file=protocol, flush=True)))
