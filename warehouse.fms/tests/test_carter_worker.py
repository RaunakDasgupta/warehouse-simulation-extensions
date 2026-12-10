import importlib.util
import io
import json
import math
import os
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError
import urllib.request

import pytest


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT.parent / "warehouse.simulator" / "config" / "fulfillment_mission.json"
spec = importlib.util.spec_from_file_location("carter_worker", ROOT / "warehouse_fms" / "carter_worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
READY = {"missionId": 7, "status": "carton_ready"}


def test_durable_handoff_uses_configured_authenticated_endpoint(monkeypatch):
    seen = []
    responses = iter([dict(READY, status="mission_claimed"), READY, dict(READY, status="nav2_arrived")])

    def request(req, timeout):
        assert req.full_url == "http://operator.invalid/site/api/simulation/missions/7"
        assert req.get_header("Authorization") == "Bearer unit-test-only"
        assert 0 < timeout <= 5
        seen.append((req.method, json.loads(req.data) if req.data else None))
        response = io.BytesIO(json.dumps(next(responses)).encode())
        response.status = 200
        return response

    def navigate(start, goal, stop):
        assert seen == [("GET", None), ("GET", None)]
        assert start == (-2.8, -194.748, -0.741, 0)
        assert goal == (13.33, -169.8, -0.741, -math.pi/2)
        return 13.31, -169.81, -0.739, 3 * math.pi/2

    monkeypatch.setenv("WAREHOUSE_API_URL", "http://operator.invalid/site/api/")
    monkeypatch.setenv("WAREHOUSE_MISSION_TOKEN", "unit-test-only")
    monkeypatch.setattr(urllib.request, "urlopen", request)
    worker.run_mission(worker.wms_client(), "7", CONFIG, threading.Event(), navigate)
    assert seen[-1] == ("PATCH", {"status": "nav2_arrived", "robotPose": {"x": 13.31, "y": -169.81, "z": -0.739}})


@pytest.mark.parametrize("response", [None, dict(READY, missionId=8), dict(READY, status="nav2_arrived")])
def test_no_goal_or_patch_without_matching_handoff(response):
    client, nav = Mock(), Mock()
    client.mission.return_value = response
    with pytest.raises(RuntimeError):
        worker.run_mission(client, "7", CONFIG, threading.Event(), nav)
    nav.assert_not_called()
    client.update_mission.assert_not_called()


@pytest.mark.parametrize("pose", [(14, -169.8, -0.741, -math.pi/2), (13.33, -169.8, -0.741, 0),
                                  (13.33, -169.8, 0, -math.pi/2), (math.nan, -169.8, -0.741, -math.pi/2),
                                  TimeoutError("no TF"), InterruptedError("ctrl-c")])
def test_failed_navigation_never_publishes_arrival(pose):
    client = Mock()
    client.mission.return_value = READY
    client.update_mission.return_value = dict(READY, status="nav2_failed")
    nav = Mock(side_effect=pose) if isinstance(pose, Exception) else Mock(return_value=pose)
    with pytest.raises((RuntimeError, TimeoutError, InterruptedError)):
        worker.run_mission(client, "7", CONFIG, threading.Event(), nav)
    client.update_mission.assert_called_once_with("7", {"status": "nav2_failed"})


@pytest.mark.parametrize("code", [422, 409])
def test_rejected_arrival_is_not_retried(code):
    client = Mock()
    client.mission.return_value = READY
    error = RuntimeError("PATCH failed")
    error.__cause__ = HTTPError("http://operator.invalid", code, "", {}, None)
    client.update_mission.side_effect = error
    nav = Mock(return_value=(13.34, -169.79, -0.74, -math.pi/2))
    with pytest.raises(RuntimeError, match="PATCH failed"):
        worker.run_mission(client, "7", CONFIG, threading.Event(), nav)
    client.update_mission.assert_called_once_with("7", {
        "status": "nav2_arrived", "robotPose": {"x": 13.34, "y": -169.79, "z": -0.74}})


@pytest.fixture
def stdin_pipe():
    reader, writer = os.pipe()
    with os.fdopen(reader) as stream, os.fdopen(writer, "w") as commands:
        yield stream, commands


@pytest.mark.parametrize("outcome", ["succeeded", "aborted", "error", "cancel", "json_cancel", "eof",
                                     "cancel_stuck", "timeout", "no_ack", "stale"])
def test_jazzy_messages_and_action_lifecycle(monkeypatch, outcome, stdin_pipe):
    """Exercise installed message types but never initialize DDS or contact a ROS graph."""
    rclpy = pytest.importorskip("rclpy")
    import rclpy.action
    import tf2_ros
    from action_msgs.msg import GoalStatus
    from geometry_msgs.msg import TransformStamped
    from nav2_msgs.action import NavigateToPose
    from rclpy.time import Time

    start, goal = (-2.8, -194.748, -0.741, 0.), (13.33, -169.8, -0.741, -math.pi/2)
    stop = threading.Event()
    node, action, handle, tf = Mock(), Mock(), Mock(), Mock()
    ticks = iter(range(1, 2000))
    clock = node.get_clock.return_value
    clock.now.side_effect = lambda: Time(nanoseconds=next(ticks) * 100_000_000)
    wall = iter(range(2000))
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: next(wall)))
    monkeypatch.setattr(rclpy, "init", Mock())
    monkeypatch.setattr(rclpy, "try_shutdown", Mock())
    monkeypatch.setattr(rclpy, "create_node", Mock(return_value=node))
    monkeypatch.setattr(rclpy, "spin_once", Mock())
    monkeypatch.setattr(rclpy.action, "ActionClient", Mock(return_value=action))
    monkeypatch.setattr(tf2_ros, "Buffer", Mock(return_value=tf))
    monkeypatch.setattr(tf2_ros, "TransformListener", Mock())
    action.send_goal_async.return_value.result.return_value = handle
    response = NavigateToPose.Result()
    response.error_code = 1 if outcome == "error" else 0
    result = handle.get_result_async.return_value
    result.result.return_value = SimpleNamespace(
        status=GoalStatus.STATUS_ABORTED if outcome == "aborted" else GoalStatus.STATUS_SUCCEEDED,
        result=response)
    from_pipe = outcome in ("cancel", "json_cancel", "eof", "cancel_stuck")
    if from_pipe:
        stream, commands = stdin_pipe
        worker.watch_stdin(stream, stop)

        def interrupt():
            if handle.cancel_goal_async.called:
                return outcome != "cancel_stuck"
            if outcome == "eof":
                commands.close()
            else:
                commands.write('{"command":"cancel"}\n' if outcome == "json_cancel" else "cancel\n")
                commands.flush()
            assert stop.wait(2)
            return False
        result.done.side_effect = interrupt
    elif outcome == "timeout":
        result.done.side_effect = lambda: handle.cancel_goal_async.called
    elif outcome == "no_ack":
        action.send_goal_async.return_value.done.return_value = False
        raw_cancel, raw_result = Mock(), Mock()
        node.create_client.side_effect = [raw_cancel, raw_result]
        raw_result.call_async.return_value.result.return_value.status = GoalStatus.STATUS_CANCELED
    if from_pipe or outcome == "timeout":
        result.result.return_value.status = GoalStatus.STATUS_CANCELED

    def transform(parent, child, _):
        assert (parent, child) == ("map", "base_link")
        moving = action.send_goal_async.called
        x, y, _, yaw = goal if moving else start
        msg = TransformStamped()
        if not moving or outcome != "stale":
            msg.header.stamp = clock.now().to_msg()
        t, q = msg.transform.translation, msg.transform.rotation
        t.x, t.y, t.z = x, y, 0.02 if moving else 0.01
        q.z, q.w = math.sin(yaw/2), math.cos(yaw/2)
        return msg
    tf.lookup_transform.side_effect = transform
    if outcome == "succeeded":
        assert worker.navigate(start, goal, stop) == pytest.approx((goal[0], goal[1], -0.731, goal[3]))
    else:
        if outcome == "cancel_stuck":
            error = worker.GoalShutdownError
        elif from_pipe:
            error = InterruptedError
        else:
            error = TimeoutError if outcome in ("stale", "timeout", "no_ack") else RuntimeError
        with pytest.raises(error) as caught:
            worker.navigate(start, goal, stop)
        if error is RuntimeError:
            assert type(caught.value) is RuntimeError
    seed = node.create_publisher.return_value.publish.call_args.args[0]
    request = action.send_goal_async.call_args.args[0]
    for msg, p, expected_pose in [(seed, seed.pose.pose, start), (request.pose, request.pose.pose, goal)]:
        assert msg.header.frame_id == "map"
        assert (p.position.x, p.position.y, p.position.z) == expected_pose[:3]
        assert (p.orientation.z, p.orientation.w) == pytest.approx(
            (math.sin(expected_pose[3]/2), math.cos(expected_pose[3]/2)))
    assert handle.cancel_goal_async.call_count == int(from_pipe or outcome == "timeout")
    if from_pipe and outcome != "cancel_stuck":
        result.result.assert_called_once()
    if outcome == "no_ack":
        cancel = raw_cancel.call_async.call_args.args[0]
        assert cancel.goal_info.goal_id == action.send_goal_async.call_args.kwargs["goal_uuid"]
        assert any(cancel.goal_info.goal_id.uuid)
        assert raw_result.call_async.call_args.args[0].goal_id == cancel.goal_info.goal_id
    node.destroy_node.assert_called_once()
