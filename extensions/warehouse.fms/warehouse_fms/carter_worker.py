"""Single-mission Carter operator. Run this file directly in the Jazzy environment."""

import argparse
import json
import math
import os
from pathlib import Path
import runpy
import signal
import sys
import threading
import time
import uuid


def wms_client():
    if not os.environ.get("WAREHOUSE_MISSION_TOKEN", "").strip():
        raise ValueError("WAREHOUSE_MISSION_TOKEN is required")
    url = os.environ.get("WAREHOUSE_API_URL", "http://localhost:8001/api/v1").rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ValueError("WAREHOUSE_API_URL must be an HTTP(S) API base URL")
    # warehouse_wms.__init__ imports its Kit extension; load just the shared transport.
    path = Path(__file__).resolve().parents[2] / "warehouse.wms" / "warehouse_wms" / "client.py"
    return runpy.run_path(str(path))["WmsClient"](lambda: url)


def read_pose(config, position, yaw):
    xyz = config[position]
    if not isinstance(xyz, list) or len(xyz) != 3:
        raise ValueError(f"{position} must be [x, y, z]")
    values = [*xyz, config[yaw]]
    if not all(type(v) in (float, int) and math.isfinite(v) for v in values):
        raise ValueError(f"{position} and {yaw} must be finite numbers")
    return tuple(map(float, values))


def near_pose(measured, target, distance, angle):
    x, y, _, yaw = measured
    return (math.hypot(x - target[0], y - target[1]) <= distance
            and abs(math.remainder(yaw - target[3], math.tau)) <= angle)


def check_stop(stop):
    if stop.is_set():
        raise InterruptedError("operator interrupted")


class GoalShutdownError(RuntimeError):
    """The server could not confirm that our goal is no longer active."""


def watch_stdin(stream, stop):
    if stream is None or stream.isatty():
        return
    # Don't hold the interpreter's own stdin buffer lock during daemon shutdown.
    pipe = os.fdopen(os.dup(stream.fileno()), encoding="utf-8", errors="replace")

    def read_commands():
        try:
            with pipe:
                for line in pipe:
                    if line.strip() == "cancel":
                        break
                    try:
                        command = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(command, dict) and command.get("command") == "cancel":
                        break
        except OSError:
            pass
        finally:
            stop.set()

    threading.Thread(target=read_commands, name="carter-stdin", daemon=True).start()


def wait_ready(client, mission, stop, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        check_stop(stop)
        state = client.mission(mission)
        if not isinstance(state, dict) or str(state.get("missionId", "")) != mission:
            raise RuntimeError("WMS returned no matching mission")
        status = state.get("status")
        if status == "carton_ready":
            return
        if status in {"nav2_arrived", "pickup_complete", "nav2_failed", "mission_failed", "timed_out"}:
            raise RuntimeError(f"mission already past handoff: {status}")
        stop.wait(min(0.5, max(0, end - time.monotonic())))
    raise TimeoutError("timed out waiting for durable carton_ready")


def patch(client, mission, **payload):
    state = client.update_mission(mission, payload)
    if (not isinstance(state, dict) or str(state.get("missionId", "")) != mission
            or state.get("status") != payload["status"]):
        raise RuntimeError(f"WMS did not confirm {payload['status']}")


def run_mission(client, mission, config_path, stop, navigate):
    wait_ready(client, mission, stop)
    try:
        check_stop(stop)
        config = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
        start = read_pose(config, "ros_robot_start_pose", "robot_start_yaw")
        goal = read_pose(config, "nav2_goal_pose", "nav2_goal_yaw")
        measured = navigate(start, goal, stop)
        if (not all(map(math.isfinite, measured)) or not near_pose(measured, goal, 0.25, 0.25)
                or abs(measured[2] - goal[2]) > 0.25):
            raise RuntimeError("measured Carter pose outside Nav2 arrival tolerance")
        check_stop(stop)
    except (Exception, KeyboardInterrupt):
        patch(client, mission, status="nav2_failed")
        raise
    # Do not publish a contradictory failure if the arrival PATCH response is lost.
    x, y, z, _ = measured
    patch(client, mission, status="nav2_arrived", robotPose={"x": x, "y": y, "z": z})


def navigate(start, goal, stop):
    import rclpy
    from action_msgs.msg import GoalStatus
    from action_msgs.srv import CancelGoal
    from geometry_msgs.msg import PoseWithCovarianceStamped
    from nav2_msgs.action import NavigateToPose
    from rclpy.action import ActionClient
    from rclpy.parameter import Parameter
    from rclpy.signals import SignalHandlerOptions
    from rclpy.time import Time
    from tf2_ros import Buffer, TransformException, TransformListener
    from unique_identifier_msgs.msg import UUID

    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = None
    try:
        node = rclpy.create_node("warehouse_carter_worker", parameter_overrides=[
            Parameter("use_sim_time", value=True)])
        action = ActionClient(node, NavigateToPose, "/navigate_to_pose")
        seed_pub = node.create_publisher(PoseWithCovarianceStamped, "/initialpose", 1)
        tf = Buffer()
        listener = TransformListener(tf, node)
        clock = node.get_clock()

        def wait(predicate, seconds, label, interruptible=True):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if interruptible:
                    check_stop(stop)
                value = predicate()
                if value:
                    return value
                rclpy.spin_once(node, timeout_sec=min(0.1, max(0., end - time.monotonic())))
            raise TimeoutError(f"timed out waiting for {label}")

        def pose_after(after):
            try:
                stamped = tf.lookup_transform("map", "base_link", Time())
            except TransformException:
                return None
            stamp = Time.from_msg(stamped.header.stamp).nanoseconds
            if stamp <= after or not 0 <= clock.now().nanoseconds - stamp <= 1_000_000_000:
                return None
            t, q = stamped.transform.translation, stamped.transform.rotation
            norm = math.hypot(q.x, q.y, q.z, q.w)
            if not math.isclose(norm, 1.0, abs_tol=0.01):
                raise ValueError("invalid TF rotation")
            yaw = math.atan2(2 * (q.w*q.z + q.x*q.y), norm**2 - 2 * (q.y*q.y + q.z*q.z))
            values = (t.x, t.y, t.z, yaw)
            if not all(map(math.isfinite, values)):
                raise ValueError("nonfinite TF pose")
            return values

        def fill(header, pose, target):
            header.stamp, header.frame_id = clock.now().to_msg(), "map"
            pose.position.x, pose.position.y, pose.position.z, yaw = target
            pose.orientation.z, pose.orientation.w = math.sin(yaw/2), math.cos(yaw/2)

        wait(lambda: action.server_is_ready() and seed_pub.get_subscription_count()
             and clock.now().nanoseconds > 0, 60, "Nav2, /initialpose subscriber and /clock")
        seed = PoseWithCovarianceStamped()
        fill(seed.header, seed.pose.pose, start)
        seed.pose.covariance[0] = seed.pose.covariance[7] = 0.25
        seed.pose.covariance[35] = math.radians(15)**2
        seed_pub.publish(seed)
        seeded_at = Time.from_msg(seed.header.stamp).nanoseconds

        def localized():
            pose = pose_after(seeded_at)
            return pose if pose and near_pose(pose, start, 1.0, 0.5) else None

        initial = wait(localized, 45, "localized map -> base_link at configured start")
        request = NavigateToPose.Goal()
        fill(request.pose.header, request.pose.pose, goal)
        check_stop(stop)
        goal_id = UUID(uuid=list(uuid.uuid4().bytes))
        sent = action.send_goal_async(request, goal_uuid=goal_id)
        handle, result, finished = None, None, False
        terminal = (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED)

        def cancel_and_drain(handle, result):
            if handle is None and sent.done():
                handle = sent.result()
            if handle is None:
                # Lost acknowledgement: cancel by our UUID, never cancel all goals.
                client = node.create_client(CancelGoal, "/navigate_to_pose/_action/cancel_goal")
                wait(client.service_is_ready, 5, "cancel service", False)
                cancel_request = CancelGoal.Request()
                cancel_request.goal_info.goal_id = goal_id
                cancel = client.call_async(cancel_request)
                wait(cancel.done, 5, "UUID cancellation", False)
                reply = cancel.result()
                if reply.return_code == CancelGoal.Response.ERROR_GOAL_TERMINATED:
                    return
                if reply.goals_canceling:
                    service = NavigateToPose.Impl.GetResultService
                    getter = node.create_client(service, "/navigate_to_pose/_action/get_result")
                    wait(getter.service_is_ready, 5, "result service", False)
                    result = getter.call_async(service.Request(goal_id=goal_id))
                else:
                    # The cancel can reach Nav2 before the send. Retry against the late handle.
                    wait(sent.done, 5, "late goal acknowledgement", False)
                    handle = sent.result()
            if handle is not None:
                if not handle.accepted:
                    return
                cancel = handle.cancel_goal_async()
                wait(cancel.done, 5, "goal cancellation", False)
                if cancel.result().return_code == CancelGoal.Response.ERROR_GOAL_TERMINATED:
                    return
                if result is None:
                    result = handle.get_result_async()
            # A cancel ACK only means CANCELING: Nav2 can still be moving.
            wait(result.done, 10, "terminal navigation result", False)
            if result.result().status not in terminal:
                raise RuntimeError("Nav2 goal is not terminal")

        try:
            wait(sent.done, 10, "goal acknowledgement")
            handle = sent.result()
            if not handle.accepted:
                raise RuntimeError("Nav2 rejected the goal")
            result = handle.get_result_async()
            wait(result.done, 300, "navigation result")
            response = result.result()
            finished = response.status in terminal
            if (response.status != GoalStatus.STATUS_SUCCEEDED
                    or response.result.error_code != NavigateToPose.Result.NONE):
                raise RuntimeError(f"Nav2 status={response.status}, error={response.result.error_code}")
            after = clock.now().nanoseconds
            x, y, z, yaw = wait(lambda: pose_after(after), 5, "fresh post-result TF")
            # AMCL is planar. Anchor base_link's measured height change to the USD start Z.
            return x, y, start[2] + (z - initial[2]), yaw
        finally:
            if not finished:
                try:
                    cancel_and_drain(handle, result)
                except Exception as exc:
                    raise GoalShutdownError(f"Goal {bytes(goal_id.uuid).hex()}: shutdown unconfirmed: {exc}") from exc
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.try_shutdown()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission_id")
    parser.add_argument("config_json", type=Path)
    args = parser.parse_args(argv)
    stop = threading.Event()
    previous = signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        watch_stdin(sys.stdin, stop)
        run_mission(wms_client(), args.mission_id, args.config_json, stop, navigate)
        return 0
    except Exception as exc:
        print(f"Carter worker: {exc}", file=sys.stderr)
        if isinstance(exc, GoalShutdownError):
            return 2
        return 130 if stop.is_set() else 1
    finally:
        signal.signal(signal.SIGINT, previous)


if __name__ == "__main__":
    sys.exit(main())
