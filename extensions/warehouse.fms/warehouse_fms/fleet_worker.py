"""Single-vehicle transit worker: plans a path, waits for the FMS grant, follows it. One long-lived process per vehicle (`serve`).
Run directly in the ROS Jazzy Python."""

from dataclasses import replace
import copy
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

from authored_route import densify, direction_pieces, poses, validate_routes
from route_preflight import VEHICLE_ROLES


class GoalShutdownError(RuntimeError):
    """The server could not confirm that our goal is no longer active."""


def near_pose(measured, target, distance, angle):
    x, y, _, yaw = measured
    return (math.hypot(x - target[0], y - target[1]) <= distance
            and abs(math.remainder(yaw - target[3], math.tau)) <= angle)


to_pose = runpy.run_path(str(Path(__file__).resolve().parents[1] / "warehouse_fms_ros.py"))[
    "to_navigate_to_pose_goal"]
# No limit: the wait ends with a grant, a cancel or the FMS closing stdin. Giving up would drop a job whose load may be on the vehicle.
GRANT_TIMEOUT = math.inf
# A new ROS process takes tens of seconds to discover the Nav2 services and the TF stream while the (slow) simulation is running.
DISCOVERY_SECONDS, CALL_SECONDS = 90, 30
MOTION_ACTIONS = {"follow_path"}  # the actions whose goal moves the vehicle
XY_TOLERANCE, YAW_TOLERANCE = 0.25, 0.35
LINE_UP_METRES, SHORT_PIECE_METRES = 3.0, 2.0  # forklifts back straight out of a port and line up 3 m before the next one
RUN_IN_METRES = (6.0, 5.0, 7.0, 4.0, 8.0)  # straight run into a port, best first: a forklift needs about three look-aheads to settle
START_ROOM = 0.5  # m that must have been granted ahead before an AMR starts again
CUSP_REPLANS = 5  # per leg: before a short piece, or after a stall, the rest is planned again from where the vehicle really is
LONG_PIECE_METRES = 8.0  # a piece this long absorbs the error made at a cusp without a replan
BESIDE_METRES = 1.0  # a second try from nearer to the goal than this goes straight to it and turns there
STUB_METRES = 0.5  # shorter pieces are the planner overshooting a pose by one step and coming back; they are not driven
REPLAN_CORRIDOR_METRES = 3.0  # a replan that strays further from the granted path than this is not worth asking for
START_TOLERANCE = 1.5  # how far the robot may be from the first point of its authored route (a parked Carter creeps ~1 m: dry runs 11, 12)


class Commands:
    def __init__(self):
        self.pending = queue.Queue(maxsize=8)
        self.stopped = threading.Event()
        self.reason = "worker interrupted"
        # A long-lived worker serves many jobs, so a cancel belongs to the job whose plan it follows, not to the process.
        self.plan_seq = self.job_seq = 0
        self.cancelled_seq = -1
        self.offers, self.granted, self.extended = 0, {}, {}  # paths offered in this job, the last grant, and its newest extension
        self.scan = None  # the newest obstacle scan; not a command, so it never waits in the queue

    def stop(self, reason):
        self.reason = reason
        self.stopped.set()

    def read(self, stream):
        try:
            with stream:
                for line in stream:
                    command = json.loads(line)
                    if not isinstance(command, dict) or command.get("command") not in (
                            "plan", "grant", "replan", "cancel", "scan", "extend"):
                        raise ValueError("invalid worker command")
                    if command["command"] == "scan":
                        self.scan = command
                        continue
                    if command["command"] == "extend":
                        self.extended = command
                        continue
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
        self.offers, self.granted, self.extended = 0, {}, {}

    def short(self):
        """Metres before the end of the path where the vehicle has to stand for now: the FMS grants a route stretch by stretch (TR-06)."""
        newest = self.extended if self.extended.get("path") == self.offers else self.granted
        return float(newest.get("short", 0.0))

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


def piece_lengths(points):
    return [sum(math.dist(points[k], points[k + 1]) for k in range(first, last)) for first, last in direction_pieces(points)]


def stays_near(points, granted, distance):
    """Every point within `distance` of the granted path."""
    return all(min(math.dist(p, q) for q in granted) <= distance for p in points)


def goal_at(x, y, heading):
    return {"frame_id": "map", "position": [x, y, 0.0], "orientation": [0.0, 0.0, math.sin(heading / 2), math.cos(heading / 2)]}


def yaw(q):
    norm = math.hypot(q.x, q.y, q.z, q.w)
    if not math.isclose(norm, 1.0, abs_tol=0.01):
        raise ValueError("invalid rotation")
    return math.atan2(2 * (q.w*q.z + q.x*q.y), norm**2 - 2 * (q.y*q.y + q.z*q.z))


class Overrun(RuntimeError):
    """The vehicle drove much further than the piece it was given: it is circling or rocking around a point it cannot reach."""


class Blocked(RuntimeError):
    """Something stands in the way: Nav2's goal is cancelled, and the leg goes on once the way is free (TR-16)."""


def overrun_watch(pose, length):
    """Call repeatedly while driving a piece of `length` metres; raises Overrun past 1.5x that plus 1 m. Nav2's progress checker does
    not see this: a forklift orbiting a point inside its turning circle keeps moving."""
    limit, driven, last = 1.5 * length + 1.0, 0.0, None

    def check():
        nonlocal driven, last
        now = pose()
        if now is None:
            return
        if last is None or math.dist(now[:2], last) > 0.05:  # ignore jitter while standing
            driven += math.dist(now[:2], last) if last else 0.0
            last = now[:2]
        if driven > limit:
            raise Overrun(f"follow_path overrun: drove {driven:.1f} m on a {length:.1f} m piece")
    return check


def validate_test_motion(request):
    """Whether a plan asks for the fast test motion (testMotion: tests and dry runs only)."""
    value = request.get("test_motion", False)
    if not isinstance(value, bool):
        raise ValueError("test_motion must be true or false")
    return value


def validate_max_speed(request):
    """The route's maximum loaded speed in m/s (Setup > Routes, R03), or None."""
    value = request.get("max_speed")
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 10):
        raise ValueError("max_speed must be a speed in m/s")
    return value


def vehicles_module(module):
    """A pure module of warehouse.vehicles, loaded without its Kit extension package (the worker runs in the ROS Python)."""
    import importlib
    import types

    name = "_forklift_nav2_pure"
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(Path(__file__).resolve().parents[2] / "warehouse.vehicles" / "forklift_nav2")]
        sys.modules[name] = package
    return importlib.import_module(f"{name}.{module}")


def vehicle_controllers(module):
    return vehicles_module(f"controllers.{module}")


def guided_controller():
    return vehicle_controllers("guided")


def boundary_room(controller, short, obstacle=None):
    """room() for drive_guided: up to the ungranted boundary, or to an obstacle before it."""
    return lambda points, pose: min(controller.left() - short() if short() else math.inf, obstacle(points, pose) if obstacle else math.inf)


def drive_guided(controller, read_pose, publish, now, check, spin, wall=time.monotonic, pose_timeout=CALL_SECONDS, on_stop=None,
                 room=None):
    """Run the guided controller to the end of its path. read_pose() -> (x, y, yaw) or None; publish(linear, angular); now() -> sim
    seconds; check() raises when the FMS cancels or the worker stops: the vehicle then ramps to a standstill before the error is raised
    again (a stop request is not a stopped confirmation). Whatever happens, the last command sent is zero.
    room(points, pose) -> metres free of obstacles along the points still ahead."""
    stopping, last, command, seen = None, now(), None, wall()
    try:
        while True:
            if stopping is None:
                try:
                    check()
                except Exception as error:
                    stopping = error
                    controller.stop()
                    if on_stop:
                        on_stop(str(error))
            pose = read_pose()
            if pose is None:
                if wall() - seen > pose_timeout:
                    raise RuntimeError(f"no fresh map pose for {pose_timeout}s; vehicle stopped")
                spin()
                continue
            seen, t = wall(), now()
            if t <= last and stopping is None and command is not None:  # the simulation is paused: nothing moves, so the ramp waits too
                spin()
                continue
            command = controller.step(pose, max(t - last, 1e-3), room(controller.ahead(), pose) if room else math.inf)
            last = t
            publish(command.linear, command.angular)
            if command.done:
                break
            spin()
    finally:
        publish(0.0, 0.0)
    if stopping is not None:
        raise stopping
    if command.outcome != "succeeded":
        raise RuntimeError(f"guided {command.outcome}: {command.reason}")
    return command


class Navigation:
    def __init__(self, vehicle, node, commands):
        from geometry_msgs.msg import Twist
        from nav2_msgs.action import ComputePathToPose, FollowPath
        from nav_msgs.msg import Path
        from rclpy.action import ActionClient
        from rclpy.qos import DurabilityPolicy, QoSProfile
        from tf2_ros import Buffer, TransformListener

        self.node, self.commands = node, commands
        self.ns = vehicle.lower()
        self.base = f"{self.ns}/base_link"
        self.tf = Buffer()
        self.listener = TransformListener(self.tf, node)
        self.clients = {action: ActionClient(node, action, name) for action, name in (
            (ComputePathToPose, "compute_path_to_pose"), (FollowPath, "follow_path"))}
        self.cmd_vel = node.create_publisher(Twist, "cmd_vel", 10)  # a pallet AGV is driven with it, an AMR only stopped (stand)
        self.route = node.create_publisher(Path, "route", QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))  # see show
        self.active = set()  # Nav2 servers seen ACTIVE; they stay so for the stack's life
        self.speed_limit = None
        self.max_speed = None  # the job's route may set a lower loaded speed
        self.leg_limit = self.slowed = None  # the speed limit of this leg, and whether an obstacle has lowered it
        self.scan = self.scanned = self.laser = None  # (when, obstacle points in the map frame), the message it came from, its publisher

    def spin(self, seconds):
        import rclpy
        rclpy.spin_once(self.node, timeout_sec=seconds)
        self.sense()

    def show(self, points):
        """The path this vehicle was given, for the fleet RViz view; none takes it away. Latched, so a view opened later has it too."""
        from geometry_msgs.msg import PoseStamped
        from nav_msgs.msg import Path

        path = Path()
        path.header.frame_id = "map"
        for x, y in points:
            pose = PoseStamped(header=path.header)
            pose.pose.position.x, pose.pose.position.y = float(x), float(y)
            path.poses.append(pose)
        self.route.publish(path)

    def stand(self):
        """Zero speed from here. The wheels keep the last command they got, so a vehicle whose Nav2 died at speed would drive on (live drill,
        2026-12-23); where Nav2 still runs it stops the vehicle itself and this changes nothing."""
        from geometry_msgs.msg import Twist

        for _ in range(3):
            self.cmd_vel.publish(Twist())
            self.spin(0.05)

    def now(self):
        return self.node.get_clock().now().nanoseconds * 1e-9

    def sense(self):
        """Take in the newest obstacle scan from Kit and pass it on to this AMR's Nav2 costmaps as `scan` (architecture slide 57)."""
        message = self.commands.scan
        if message is None or message is self.scanned:
            return
        self.scanned = message
        obstacles = vehicles_module("obstacles")
        self.scan = self.now(), obstacles.points(message["pose"], message["hits"])
        if self.ns.startswith("agv"):
            return
        from rclpy.qos import qos_profile_sensor_data
        from rclpy.time import Time
        from sensor_msgs.msg import LaserScan
        from tf2_ros import TransformException

        if self.laser is None:
            self.laser = self.node.create_publisher(LaserScan, "scan", qos_profile_sensor_data)
        try:
            stamp = self.tf.lookup_transform("map", self.base, Time()).header.stamp  # the costmaps can place it at once
        except TransformException:
            return
        ranges = obstacles.laser_ranges(message["hits"])
        step = math.tau / len(ranges)
        first = -(obstacles.LASER_PER_BEAM - 1) / 2 * step  # the fine rays lie around the beam they repeat
        scan = LaserScan(angle_min=first, angle_max=first + step * (len(ranges) - 1), angle_increment=step, range_min=0.0,
                         range_max=obstacles.RANGE, ranges=ranges)
        scan.header.frame_id, scan.header.stamp = self.base, stamp
        self.laser.publish(scan)

    def room(self, watch, points, at=None):
        """Metres this vehicle may drive along `points` before an obstacle (Watch.free)."""
        when, seen = self.scan or (-math.inf, [])
        now = self.now()
        return watch.free(points, self.here(points, at), seen, now - when, now)

    def open(self, watch, points):
        return watch.open(points, self.here(points), self.scan[1] if self.scan else [])

    def here(self, points, at=None):
        pose = at or self.pose()
        return tuple((pose or (self.scanned or {}).get("pose") or points[0])[:2])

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

    def standstill(self):
        """A predicate for `wait`: the pose once it has changed less than 1 cm for half a second of sim time."""
        clock = self.node.get_clock()
        after, rest = clock.now().nanoseconds, None

        def check():
            nonlocal rest
            now, pose = clock.now().nanoseconds, self.pose(after)
            if pose is None:
                return None
            if rest is None or math.dist(pose[:2], rest[1][:2]) > 0.01:
                rest = now, pose
            return pose if now - rest[0] >= 500_000_000 else None
        return check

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

    def execute(self, action, name, request, seconds, watch=None):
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
            self.wait(lambda: (watch and watch()) or result.done(), seconds, f"{name} result")
            reply = result.result()
            terminal = reply.status in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED,
                                        GoalStatus.STATUS_ABORTED)
            if reply.status != GoalStatus.STATUS_SUCCEEDED or reply.result.error_code != action.Result.NONE:
                raise RuntimeError(f"{name} status={reply.status} error={reply.result.error_code}")
            return reply.result
        except Exception:
            if name in MOTION_ACTIONS:
                self.stand()
            raise
        finally:
            if not terminal:
                try:
                    self.cancel(action, name, goal_id, sent, handle, result)
                except Exception as exc:
                    # Only a goal that drives must hold the corridor; an unconfirmed plan fails just this job (dry run 7).
                    error = GoalShutdownError if name in MOTION_ACTIONS else RuntimeError
                    raise error(f"{name} shutdown unconfirmed: {exc}") from exc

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
        path = self.execute(ComputePathToPose, "compute_path_to_pose", request, 60).path
        if path.poses:
            # the planner may end off the goal and the controller stop its goal tolerance before that: finish on the goal, or the
            # arrival check fails (forklifts too: Mac fleet run e2e-28, Smac Hybrid ended 0.064 m off and AGV_01 stopped 0.27 m away)
            end = path.poses[-1].pose.position
            if 0.02 < math.dist((end.x, end.y), goal["position"][:2]) <= XY_TOLERANCE:
                path.poses.append(request.goal)
        return path

    def straight(self, start, goal):
        """A straight line between two poses of one heading, or None if it is blocked. Not planned: Smac works in 5 degree heading steps,
        so for a vehicle 2 degrees off the grid its "straight" path is a shuffle."""
        from nav2_msgs.srv import IsPathValid
        from nav_msgs.msg import Path

        stamp, (a, b) = self.node.get_clock().now().to_msg(), (p["position"] for p in (start, goal))
        steps = max(1, math.ceil(math.dist(a, b) / 0.1))
        poses = [to_pose({**goal, "position": [u + (v - u) * k / steps for u, v in zip(a, b)]}, stamp=stamp).pose
                 for k in range(steps + 1)]
        client = self.node.create_client(IsPathValid, "is_path_valid")
        try:
            self.wait(client.service_is_ready, CALL_SECONDS, "path check")
            for part in (poses, poses[::-1]):  # Nav2 checks only from the point nearest the vehicle onwards: ask both ways
                request = IsPathValid.Request(path=Path(header=poses[0].header, poses=part))
                future = client.call_async(request)
                self.wait(future.done, CALL_SECONDS, "path check")
                if not future.result().is_valid:
                    return None
        finally:
            self.node.destroy_client(client)
        return poses

    def lined_up(self, path, goal, current, back_out=True):
        """A Reeds-Shepp plan out of or into a pallet port often starts or ends with a ~1 m three-point shuffle that a forklift cannot
        track. Back 3 m straight out of the current port if the plan starts with one, and always finish with a straight run into the
        port. The run-in's length is the first of RUN_IN_METRES that leaves no short piece, else the one with the fewest. Nav2 plans the
        middle and checks the straight parts. If nothing fits, keep the original path."""
        def lengths(poses):
            # One stub is an overshoot and is not driven. Stubs in a row are a shuffle that turns the vehicle: they count, as short pieces.
            every = [0.0 if v < STUB_METRES else v for v in piece_lengths([(p.pose.position.x, p.pose.position.y) for p in poses])]
            return [v for k, v in enumerate(every) if v or 0.0 in every[max(0, k - 1):k] + every[k + 1:k + 2]]

        pieces = lengths(path.poses)
        if (back_out and sum(pieces) < 2 * LINE_UP_METRES) or (not back_out and len(pieces) == 1):
            return path  # a short hop, or a replan that reaches the goal in one move
        x, y, _, h = current
        q = goal["orientation"]
        gx, gy, gh = goal["position"][0], goal["position"][1], 2 * math.atan2(q[2], q[3])
        start, out, found = None, [], []
        if back_out and len(pieces) > 1 and pieces[0] < SHORT_PIECE_METRES:
            start = goal_at(x - LINE_UP_METRES * math.cos(h), y - LINE_UP_METRES * math.sin(h), h)
            out = self.straight(goal_at(x, y, h), start)
            if out is None:
                return path
        for run_in in RUN_IN_METRES:
            stage = goal_at(gx - run_in * math.cos(gh), gy - run_in * math.sin(gh), gh)
            try:
                into = self.straight(stage, goal)
                middle = list(self.compute(stage, start).poses) if into else []
            except RuntimeError:
                continue
            if not middle:
                continue
            poses = out + middle[1 if out else 0:] + into[1:]
            pieces = lengths(poses)
            short = sum(v < SHORT_PIECE_METRES for v in pieces)
            found.append((short, len(pieces), len(found), poses))
            if not short:
                break
        return type(path)(header=path.header, poses=min(found)[3]) if found else path

    def limit_speed(self, loaded, test=False):
        """An AMR's cruise for this leg (V8 slide 16): its loaded speed as a share of the unloaded one, or no limit when empty. A lower
        maximum of the job's route holds on the loaded leg. Test motion: only that maximum, and what an obstacle asks for."""
        from nav2_msgs.msg import SpeedLimit

        if self.speed_limit is None:
            self.speed_limit = self.node.create_publisher(SpeedLimit, "speed_limit", 10)
        self.wait(self.speed_limit.get_subscription_count, DISCOVERY_SECONDS, "controller_server speed_limit")
        self.leg_limit = None
        baseline = vehicles_module("baseline")
        role = VEHICLE_ROLES[self.ns.upper()]
        own = baseline.values()[f"motion.{baseline.robot_class(role)}.speed_loaded"]
        if loaded and self.max_speed and (test or self.max_speed < own):
            self.leg_limit, self.slowed = SpeedLimit(percentage=False, speed_limit=float(self.max_speed)), None
            self.speed_limit.publish(self.leg_limit)
            return
        if test:
            self.slow(False)
            return
        self.slowed = False
        self.leg_limit = SpeedLimit(percentage=True, speed_limit=100.0 * own / baseline.motion(role)["speed"] if loaded else 0.0)
        self.speed_limit.publish(self.leg_limit)

    def slow(self, on, speed=0.0):
        """Drive at `speed` near an obstacle, then at this leg's own limit again."""
        from nav2_msgs.msg import SpeedLimit

        if on != self.slowed:
            self.slowed = on
            self.speed_limit.publish(SpeedLimit(percentage=False, speed_limit=speed) if on
                                     else self.leg_limit or SpeedLimit(percentage=True, speed_limit=0.0))

    def authored(self, route, goal):
        """Follow the FMS's authored route instead of asking Nav2 to plan one. Same checks as a planned path."""
        from geometry_msgs.msg import PoseStamped
        from nav_msgs.msg import Path

        current = self.wait(self.pose, DISCOVERY_SECONDS, f"fresh map -> {self.base}")
        if math.dist(route[-1], goal["position"][:2]) > XY_TOLERANCE:
            raise ValueError("authored route ends outside arrival tolerance")
        # join the route where it stands, at the nearest point of its first metres: a parked Carter creeps, often along its own lane (e2e-26:
        # 1.6 m up the packing aisle), and the FMS asks again whenever a waiting vehicle has left its path's start
        dense, run, join = densify(route), 0.0, 0
        for i in range(1, len(dense)):
            run += math.dist(dense[i - 1], dense[i])
            if run > 2 * START_TOLERANCE:
                break
            if math.dist(current[:2], dense[i]) < math.dist(current[:2], dense[join]):
                join = i
        if math.dist(current[:2], dense[join]) > START_TOLERANCE:
            raise ValueError("robot is not at the start of its authored route")
        points = ([tuple(current[:2])] if math.dist(current[:2], dense[join]) > 0.05 else []) + dense[join:]
        q = goal["orientation"]
        points = densify(points)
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

    def again(self, goal, clock):
        """The rest of a leg planned from where the vehicle stands now, or None."""
        asked_at = clock.now().nanoseconds
        current = self.wait(lambda: self.pose(asked_at), CALL_SECONDS, "fresh TF at cusp")
        try:
            path = self.compute(goal)
            if self.ns.startswith("agv"):
                path = self.lined_up(path, goal, current, back_out=False)
        except RuntimeError as error:
            print(f"drive replan from ({current[0]:.1f}, {current[1]:.1f}) failed: {error}", file=sys.stderr, flush=True)  # kept in the job trail
            return None
        return path if path.poses else None

    def localized(self):
        """A map pose, waiting for TF discovery; None when there is none."""
        try:
            return self.wait(self.pose, DISCOVERY_SECONDS, "a map pose")
        except TimeoutError:
            return None

    def stopped(self):
        """Whether the vehicle was measured standing still (a stop command alone does not prove it)."""
        try:
            return bool(self.wait(self.standstill(), CALL_SECONDS, "standstill after a stop", interruptible=False))
        except TimeoutError:
            return False

    def guide(self, points, goal, loaded, test=False, on_stop=None, watch=None):
        """Drive a granted pallet leg with the guided controller (RB.4): Twist on cmd_vel, no Nav2."""
        from geometry_msgs.msg import Twist

        self.wait(lambda: self.cmd_vel.get_subscription_count() > 0, DISCOVERY_SECONDS, "the forklift's command gate on cmd_vel")
        clock = self.node.get_clock()
        granted_at = clock.now().nanoseconds
        current = self.wait(lambda: self.pose(granted_at), CALL_SECONDS, "fresh TF at grant")
        if math.dist(current[:2], points[0]) > XY_TOLERANCE:
            raise ValueError("robot moved away from granted start")
        guided = guided_controller()
        limits = guided.Limits.for_role("pallet", test)
        if self.max_speed:
            limits = replace(limits, cruise_loaded=min(limits.cruise_loaded, self.max_speed))
        controller = guided.GuidedController(points, limits, loaded)

        def publish(linear, angular):
            message = Twist()
            message.linear.x, message.angular.z = float(linear), float(angular)
            self.cmd_vel.publish(message)

        def read_pose():
            pose = self.pose()
            return None if pose is None else (pose[0], pose[1], pose[3])

        print(f"guided {sum(piece_lengths(points)):.1f} m, {'loaded' if loaded else 'empty'}", file=sys.stderr, flush=True)
        drive_guided(controller, read_pose, publish, lambda: clock.now().nanoseconds * 1e-9, self.commands.check,
                     lambda: self.spin(0.02), on_stop=on_stop, room=watch and boundary_room(controller, self.commands.short, lambda ahead, pose: self.room(watch, ahead, pose)))
        measured = self.wait(self.standstill(), DISCOVERY_SECONDS, "post-result standstill")
        q = goal["orientation"]
        if not near_pose(measured, (*goal["position"], 2 * math.atan2(q[2], q[3])), XY_TOLERANCE, YAW_TOLERANCE):
            raise RuntimeError("post-result map TF outside XY/heading tolerance")

    def hold(self, rest, goal, watch, around):
        """Stand until the way along `rest` is free, and return the path to go on with. When it stays blocked, Nav2 plans a way round:
        its map ends at this vehicle's own lanes, and `around(points)` has the FMS grant it before it is driven (TR-15, TR-16)."""
        def xy(path):
            return [(p.pose.position.x, p.pose.position.y) for p in path.poses]

        asked, retry = False, self.now() + watch.limits.blocked_timeout
        while True:
            self.commands.check()
            self.spin(0.1)
            if self.room(watch, xy(rest)) > 0.0:
                if 0.0 < self.commands.short() > sum(piece_lengths(xy(rest))) - START_ROOM:
                    retry = self.now() + watch.limits.blocked_timeout  # it waits for its next stretch, not for an obstacle
                    continue
                if not asked or around([list(p) for p in xy(rest)]):  # after a refused way round the FMS waits for a path to grant
                    return rest
            elif around and self.now() >= retry:
                fresh = self.again(goal, self.node.get_clock())
                # near the granted path: a way round the obstacle, not another route or back along a one-way lane (slide 36)
                if fresh and stays_near(xy(fresh), xy(rest), REPLAN_CORRIDOR_METRES) and self.open(watch, xy(fresh)):
                    q = fresh.poses[-1].pose.orientation
                    q.x, q.y, q.z, q.w = map(float, goal["orientation"])
                    asked = True
                    if around([list(p) for p in xy(fresh)]):
                        watch.clear()
                        return fresh
                retry = self.now() + watch.limits.blocked_timeout

    def follow(self, path, goal, offer=None, watch=None, around=None):
        """Drive a granted path. `offer(points)` asks the FMS for a path planned again on the way: True once granted, False to plan another.
        `watch` (obstacles.Watch) slows and stops it for obstacles; `around` is the offer for a way round one that stays."""
        from nav2_msgs.action import FollowPath

        self.wait(self.clients[FollowPath].server_is_ready, DISCOVERY_SECONDS, "follow_path server")
        self.wait_active("controller_server")
        clock = self.node.get_clock()
        granted_at = clock.now().nanoseconds
        current = self.wait(lambda: self.pose(granted_at), CALL_SECONDS, "fresh TF at grant")
        start = path.poses[0].pose.position
        if math.dist(current[:2], (start.x, start.y)) > XY_TOLERANCE:
            raise ValueError("robot moved away from granted start")
        # One direction at a time (see direction_pieces). A vehicle reaches a cusp only roughly, so before a short piece, or after a
        # piece it could not track, a planned path is planned again from its real pose. A replan never backs out again, stays near the
        # granted path and waits for its own grant. Authored routes (fixed path tables) are never replanned.
        def xy(some):
            return [(p.pose.position.x, p.pose.position.y) for p in some.poses]

        q = goal["orientation"]
        target = (*goal["position"], 2 * math.atan2(q[2], q[3]))
        granted, replans, replanned = xy(path), CUSP_REPLANS if offer else 0, False
        then = None  # the turn at the goal after a second try has driven across to it
        once_more = watch is not None and not offer  # fixed lanes: one more try after a stall or a missed docking (arch slide 32: bounded retry)
        while True:
            pieces = direction_pieces(xy(path))
            # A first stub on the granted path is an overshoot and is skipped. On a plan from the real pose it is the move the next one
            # starts from (dry run 10: 0.4 m forward before a reverse; skipped, AGV_02 stalled through every replan), so it is driven.
            stub = len(pieces) > 1 and piece_lengths(xy(path)[pieces[0][0]:pieces[0][1] + 1])[0] < STUB_METRES
            # On a plan from the real pose, a stub the vehicle already stands within (start tolerance) would be "reached" at once and change
            # nothing; driving it made the next replan give the same stub, and four replans went in a second (Mac fleet run 2026-12-17).
            while len(pieces) > 1 and (length := piece_lengths(xy(path)[pieces[0][0]:pieces[0][1] + 1])[0]) < STUB_METRES and (
                    not replanned or length <= XY_TOLERANCE):
                path = type(path)(header=path.header, poses=path.poses[pieces[0][1]:])
                pieces = direction_pieces(xy(path))
            first, last = pieces[0]
            request = FollowPath.Goal()
            request.path = path if len(pieces) == 1 else type(path)(header=path.header, poses=path.poses[first:last + 1])
            request.controller_id = "FollowPath"
            request.goal_checker_id = "goal_checker" if len(pieces) == 1 and not then or (replanned and stub) else "cusp_checker"  # the cusp tolerance could end a stub at once
            stalled = None
            (ax, ay), (bx, by) = xy(request.path)[0], xy(request.path)[-1]
            print(f"drive {sum(piece_lengths(xy(request.path))):.1f} m ({ax:.1f}, {ay:.1f}) -> ({bx:.1f}, {by:.1f}), "
                  f"{len(pieces) - 1} more after it, {replans} replans left", file=sys.stderr, flush=True)
            overrun, piece, passed = overrun_watch(self.pose, sum(piece_lengths(xy(request.path)))), xy(request.path), 0
            behind = [0.0]  # metres of the whole path driven at each point of it
            for a, b in zip(xy(path), xy(path)[1:]):
                behind.append(behind[-1] + math.dist(a, b))

            def again():
                """(path, what to drive after it) for a second try. Beside its goal and facing the right way an AMR stands still for good: it
                cannot move sideways, and turning away costs more than it sees to gain. So it turns to the goal, drives across, and turns back."""
                x, y, _, heading = self.pose()
                rest = type(path)(header=path.header, poses=path.poses[min(first + passed, len(path.poses) - 2):])
                if not XY_TOLERANCE / 2 < math.dist((x, y), target[:2]) < BESIDE_METRES:
                    return rest, None
                yaw = math.atan2(target[1] - y, target[0] - x)
                if math.cos(yaw - heading) < 0:
                    yaw += math.pi  # the goal is behind it: it backs up
                across = type(path)(header=path.header, poses=[copy.deepcopy(path.poses[-1]) for _ in range(5)])
                for k, pose in enumerate(p.pose for p in across.poses):
                    pose.position.x, pose.position.y = x + (target[0] - x) * k / 4, y + (target[1] - y) * k / 4
                    pose.orientation.z, pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
                return across, type(path)(header=path.header, poses=path.poses[-2:])

            def look():
                nonlocal passed
                overrun()
                if watch is None:
                    return
                at = self.here(piece)
                passed = min(range(passed, min(passed + 40, len(piece))), key=lambda i: math.dist(piece[i], at))  # forward only
                room = self.room(watch, piece[passed:], at)
                if room <= 0.0:
                    raise Blocked(watch.blocked)
                if short := self.commands.short():
                    room = min(room, behind[-1] - behind[first + passed] - short)
                    if room <= 0.0:
                        raise Blocked("its next stretch")
                self.slow(room < watch.limits.slowdown_distance - watch.limits.stop_distance, watch.limits.slowdown_speed)

            try:
                if watch:
                    look()
                self.execute(FollowPath, "follow_path", request, 900, look)
            except Blocked as error:
                print(f"drive stopped for {error}", file=sys.stderr, flush=True)
                left = type(path)(header=path.header, poses=path.poses[min(passed, len(path.poses) - 2):])
                path = self.hold(left, goal, watch, around)
                continue
            except RuntimeError as error:  # 105: no progress
                if once_more and "status=6 error=105" in str(error):
                    once_more = False
                    print("drive stalled; one more try from here", file=sys.stderr, flush=True)
                    path, then = again()
                    continue
                if not replans or not (isinstance(error, Overrun) or "status=6 error=105" in str(error)):
                    raise
                stalled = error
            if then and not stalled:
                path, then = then, None
                continue
            if len(pieces) == 1 and not stalled:
                measured = self.wait(self.standstill(), DISCOVERY_SECONDS, "post-result standstill")  # Nav2 reports the goal while still rolling
                if near_pose(measured, target, XY_TOLERANCE, YAW_TOLERANCE):
                    return
                if not once_more:
                    raise RuntimeError("post-result map TF outside XY/heading tolerance")
                once_more = False
                print("docking missed; one more try from here", file=sys.stderr, flush=True)
                path, then = again()
                continue
            rest = type(path)(header=path.header, poses=path.poses[last:])
            # a long piece absorbs a small miss at the cusp, but not one past the start tolerance: a forklift on a curve at its tightest
            # radius never regains the line (Mac fleet run 2026-12-17: 0.4 m short, then 0.91 m out of its corridor)
            if replans and (stalled or piece_lengths(xy(rest))[0] < LONG_PIECE_METRES or math.dist(
                    self.wait(lambda asked=clock.now().nanoseconds: self.pose(asked), CALL_SECONDS, "fresh TF at cusp")[:2],
                    xy(rest)[0]) > XY_TOLERANCE):  # asked once: TF always lags the clock, so "newer than now" on every try never comes
                replans -= 1
                fresh = self.again(goal, clock)
                if fresh and stays_near(xy(fresh), granted, REPLAN_CORRIDOR_METRES):
                    while not offer([list(p) for p in xy(fresh)]):
                        other = self.again(goal, clock)
                        if other and stays_near(xy(other), granted, REPLAN_CORRIDOR_METRES):
                            fresh = other
                    rest, granted, replanned = fresh, xy(fresh), True
                elif stalled:
                    raise stalled
            path = rest


def guided_leg(nav, command_id, emit, offer, points, goal, loaded, test, watch=None):
    """One pallet leg as one vehicle command (architecture slide 35), each state change reported to the FMS. Raises what stopped it."""
    lifecycle = vehicle_controllers("lifecycle")
    vehicle = lifecycle.VehicleCommands(nav.ns)

    def tell(command):
        emit(event="command", id=command.id, kind=command.kind, state=command.state, reason=command.reason, final=command.final)

    def end(outcome, reason="", moving=False):
        pose = nav.pose()
        tell(vehicle.finish(command_id, outcome, pose and (pose[0], pose[1], pose[3]), moving, loaded, reason))

    def stopping(reason):
        tell(vehicle.request_stop(command_id, reason))

    tell(vehicle.receive(command_id, "navigate"))
    # the FMS preflight checked the scene binding and the load before it sent the plan; the command gate is awaited before driving
    ready = lifecycle.Readiness(scene=True, controller=True, route_revision=True, localized=nav.localized() is not None, load_known=True)
    command = vehicle.accept(command_id, ready, "fms")
    tell(command)
    if command.state == "rejected":
        raise RuntimeError(f"command rejected: {command.reason}")
    try:
        while not offer([list(p) for p in points]):
            pass
        tell(vehicle.start(command_id))
        nav.guide(points, goal, loaded=loaded, test=test, on_stop=stopping, **({"watch": watch} if watch else {}))
    except InterruptedError as error:
        standing = command.state != "stopping" or nav.stopped()  # before its grant it never moved
        if command.state == "stopping" and standing:
            tell(vehicle.confirm_stopped(command_id))
        end("cancelled", str(error), moving=False if standing else None)
        raise
    except Exception as error:
        end("failed", str(error), moving=None)  # a zero command was sent, but no standstill was measured
        raise
    end("succeeded")


def mission(nav, goals, commands, emit, routes=None, guided=False, test=False, watch=None, loaded=False):
    """`loaded`: the vehicle goes on with the load it carries (its only leg); otherwise leg 1 carries the load."""
    if watch:  # it does not move before it can see
        nav.wait(lambda: nav.scan and nav.now() - nav.scan[0] <= watch.limits.scan_timeout, DISCOVERY_SECONDS, "an obstacle scan")
    for index, goal in enumerate(goals):
        def offer(points):
            commands.check()
            offered_at = time.monotonic()
            commands.offers += 1
            emit(event="path", index=index, points=points)
            nav.show(points)
            answer = commands.receive(("grant", "replan"), GRANT_TIMEOUT, offered_at=offered_at, spin=nav.spin)
            commands.granted = answer
            return answer["command"] == "grant"

        if guided:  # a pallet AGV drives its leg exactly as the FMS laid it out (RB.4); index 1 carries the load
            guided_leg(nav, f"{commands.job_seq}-{index}", emit, offer, [tuple(p) for p in routes[index]], goal, loaded or index == 1, test, watch)
            commands.check()
            emit(event="arrived", index=index)
            continue
        while True:
            path, points = nav.authored(routes[index], goal) if routes else nav.plan(goal)
            if offer(points):
                break
        if not test or watch or nav.max_speed or nav.leg_limit:  # the last: lift the limit of the leg before
            nav.limit_speed(loaded or index == 1, test)
        nav.follow(path, goal, None if routes else offer, **({"watch": watch, "around": offer} if watch else {}))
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
                nav.max_speed = validate_max_speed(request)
                guided = VEHICLE_ROLES[vehicle] == "pallet"
                if guided and routes is None:  # AGVs never free-plan: they drive the legs the FMS lays out on the route graph
                    raise ValueError("a pallet AGV needs its legs from the FMS route graph (no active route revision?)")
                if radius is not None and radius != verified and not guided:  # the radius check reads the Nav2 costmap
                    nav.verify_radius(radius)
                    verified = radius
                watch = None
                if request.get("obstacles") and radius is not None:
                    obstacles = vehicles_module("obstacles")
                    watch = obstacles.Watch(obstacles.Limits.from_baseline(), radius, emit)
                mission(nav, goals, commands, emit, routes, guided, validate_test_motion(request), **({"watch": watch} if watch else {}),
                        **({"loaded": True} if request.get("loaded") is True else {}))
                commands.check(allow_pending=True)
                emit(event="done")
            except GoalShutdownError:
                raise
            except Exception as exc:
                code = 1
                emit(event="failed", message=str(exc))
            nav.show([])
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
