import io
import json
import math
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


WORKERS = Path(__file__).resolve().parents[1] / "warehouse_fms"
sys.path.insert(0, str(WORKERS))
try:
    import fleet_worker as worker
finally:
    sys.path.remove(str(WORKERS))

GOALS = [{"frame_id": "map", "position": [x, 1, 0], "orientation": [0, 0, 1, 0]} for x in (3, 5)]


def send(commands, name, **fields):
    commands.pending.put_nowait((time.monotonic(), {"command": name, **fields}))


def test_replan_discards_old_path_and_grants_are_single_use():
    commands, nav = worker.Commands(), Mock()
    nav.plan.side_effect = [(a, [[a, a]]) for a in range(4)]
    replies = iter(["replan", "grant", "replan", "grant"])
    events = []

    def emit(**message):
        events.append(message)
        if message["event"] == "path":
            send(commands, next(replies))

    worker.mission(nav, GOALS, commands, emit)
    assert [c.args for c in nav.follow.call_args_list] == [(1, GOALS[0]), (3, GOALS[1])]
    assert [(e["event"], e["index"]) for e in events] == [
        ("path", 0), ("path", 0), ("arrived", 0), ("path", 1), ("path", 1), ("arrived", 1)]


@pytest.mark.parametrize("reply", ["early_grant", "cancel", "eof", "timeout"])
def test_no_motion_without_current_grant(reply, monkeypatch):
    commands, nav = worker.Commands(), Mock()
    nav.plan.return_value = (object(), [[0, 0]])
    if reply == "early_grant":
        send(commands, "grant")
    if reply == "timeout":
        monkeypatch.setattr(worker, "GRANT_TIMEOUT", 0)
    events = []

    def emit(**event):
        events.append(event)
        if reply in ("cancel", "eof"):
            commands.read(io.StringIO('{"command":"cancel"}\n' if reply == "cancel" else ""))

    with pytest.raises((TimeoutError, ValueError, InterruptedError)):
        worker.mission(nav, GOALS, commands, emit)
    nav.follow.assert_not_called()
    assert all(e["event"] == "path" for e in events)


@pytest.mark.parametrize("radius", [None, -1, 0, True, math.inf, "3"])
def test_reject_invalid_supplied_radius(radius):
    with pytest.raises(ValueError, match="radius"):
        worker.validate({"goals": GOALS, "radius": radius})


def test_validate_accepts_one_goal_for_a_step_aside_and_refuses_none_or_three():
    assert worker.validate({"goals": GOALS[:1], "radius": 0.9})[0] == GOALS[:1]
    for goals in ([], GOALS + GOALS[:1]):
        with pytest.raises(ValueError, match="one or two"):
            worker.validate({"goals": goals, "radius": 0.9})


class FakeSession:
    """Stands in for the ROS session so `serve` can be driven without ROS."""
    nav = Mock()

    def __init__(self, *_):
        pass

    def __enter__(self):
        return self.nav

    def __exit__(self, *_):
        pass


def plan(commands, goals=GOALS, seq=None):
    commands.plan_seq += 1
    commands.pending.put_nowait((time.monotonic(), {"command": "plan", "goals": goals, "radius": 0.9, "_seq": commands.plan_seq}))


def serve_with(monkeypatch, commands, mission):
    events = []
    monkeypatch.setattr(worker, "ros_session", FakeSession)
    monkeypatch.setattr(worker, "mission", mission)

    def emit(**event):
        events.append(event)
        if event["event"] == "idle" and sum(e["event"] == "idle" for e in events) == 2:
            commands.stop("test over")
    worker.serve("AMR_01", commands, emit)
    return events


def test_serve_runs_jobs_back_to_back_in_one_process(monkeypatch):
    commands, jobs = worker.Commands(), []
    plan(commands)
    plan(commands)
    events = serve_with(monkeypatch, commands, lambda nav, goals, cmds, emit, routes=None: jobs.append(len(goals)))
    assert jobs == [2, 2]
    assert [e["event"] for e in events] == ["ready", "done", "idle", "done", "idle"]
    assert [e["code"] for e in events if e["event"] == "idle"] == [0, 0]


def test_a_failed_job_reports_idle_and_the_next_job_still_runs(monkeypatch):
    commands = worker.Commands()
    plan(commands, goals=[GOALS[0], {}])  # the second goal is not a valid map goal
    plan(commands)
    events = serve_with(monkeypatch, commands, lambda nav, goals, cmds, emit, routes=None: None)
    assert [(e["event"], e.get("code")) for e in events] == [("ready", None), ("failed", None), ("idle", 1), ("done", None), ("idle", 0)]
    assert events[1]["message"] == "goal frame must be map"


def test_a_cancel_belongs_to_the_job_it_follows_and_stale_commands_are_dropped():
    commands = worker.Commands()
    line = json.dumps({"command": "plan", "goals": GOALS})
    commands.read(io.StringIO("\n".join([line, '{"command":"cancel"}', line, ""])))
    commands.stopped.clear()  # the stream ended; here only the cancel bookkeeping matters
    first, second = commands.pending.get_nowait()[1], commands.pending.get_nowait()[1]
    commands.begin_job(first)
    with pytest.raises(InterruptedError, match="canceled"):
        commands.check()
    commands.begin_job(second)
    commands.check()  # the cancel came before this job's plan
    send(commands, "grant")
    send(commands, "plan", goals=GOALS)
    assert commands.wait_for_plan(Mock())["command"] == "plan"  # the grant left over from the earlier job was dropped


def test_stopping_the_process_ends_an_idle_worker_without_a_failure(monkeypatch):
    commands = worker.Commands()
    commands.stop("FMS stdin closed")
    events = []
    monkeypatch.setattr(worker, "ros_session", FakeSession)
    worker.serve("AMR_01", commands, lambda **event: events.append(event))
    assert [e["event"] for e in events] == ["ready"]


def one_job(vehicle, commands, emit):
    """The steps serve() runs for one job, with failures raised so the tests can check each one."""
    request = commands.receive(("plan",), 60)
    goals, radius = worker.validate(request)
    routes = worker.validate_routes(request)
    with worker.ros_session(vehicle, commands) as nav:
        if radius is not None:
            nav.verify_radius(radius)
        worker.mission(nav, goals, commands, emit, routes)
    commands.check()
    emit(event="done")


@pytest.fixture
def jazzy(monkeypatch):
    """Use installed Jazzy message definitions only; no DDS context or drivers."""
    rclpy = pytest.importorskip("rclpy")
    import rclpy.action
    import tf2_ros
    from action_msgs.msg import GoalStatus
    from geometry_msgs.msg import PoseStamped, TransformStamped
    from nav2_msgs.action import ComputePathToPose, FollowPath
    from rcl_interfaces.msg import ParameterValue, ParameterType
    from rclpy.time import Time

    node, tf = Mock(), Mock()
    now = iter(range(1, 100000))
    clock = node.get_clock.return_value
    clock.now.side_effect = lambda: Time(nanoseconds=next(now) * 100_000_000)
    actions = {}
    sent, requests = [], []
    xy = [0., 1.]
    state = SimpleNamespace(heading=True, stale=False, endpoint_yaw=0., cancel_on_result=False,
                            stuck=False, radius=0.8, no_ack=False, action_error=0, moved=False, inactive_polls=0)
    commands = worker.Commands()

    def action_client(node_arg, kind, name):
        assert node_arg is node
        client = actions[name] = Mock()
        handle = client.send_goal_async.return_value.result.return_value
        result = handle.get_result_async.return_value

        def send_goal(request, *, goal_uuid):
            assert any(goal_uuid.uuid)
            assert isinstance(request, kind.Goal)
            sent.append(name)
            requests.append(request)
            msg = kind.Result()
            if name == "compute_path_to_pose":
                assert request.planner_id == "GridBased" and not request.use_start
                assert request.goal.header.frame_id == "map"
                msg.path.header.frame_id = "map"
                for x in (xy[0], request.goal.pose.position.x):
                    p = PoseStamped()
                    p.header.frame_id = "map"
                    p.pose.position.x, p.pose.position.y = x, 1.
                    p.pose.orientation.z = math.sin(state.endpoint_yaw / 2)
                    p.pose.orientation.w = math.cos(state.endpoint_yaw / 2)
                    msg.path.poses.append(p)
                state.path = msg.path
                if state.moved:
                    xy[0] += 1.
            elif name == "follow_path":
                assert request.path is state.path and request.controller_id == "FollowPath"
                assert request.path.poses[-1].pose.orientation.z == 1.
                xy[0] = request.path.poses[-1].pose.position.x
            else:
                pytest.fail(f"unexpected action {name}")
            msg.error_code = state.action_error
            result.result.return_value = SimpleNamespace(status=GoalStatus.STATUS_SUCCEEDED, result=msg)
            return client.send_goal_async.return_value
        client.send_goal_async.side_effect = send_goal
        if kind == FollowPath:
            def done():
                if state.cancel_on_result:
                    commands.stop("stdin closed")
                    return handle.cancel_goal_async.called and not state.stuck
                return True
            result.done.side_effect = done
            client.send_goal_async.return_value.done.side_effect = lambda: not state.no_ack
        return client

    def transform(parent, child, _):
        assert parent == "map" and child in ("amr_01/base_link", "agv_01/base_link")
        msg = TransformStamped()
        if not (sent and sent[-1] == "follow_path" and state.stale):
            msg.header.stamp = clock.now().to_msg()
        msg.transform.translation.x, msg.transform.translation.y = xy
        q = msg.transform.rotation
        q.w = float(not state.heading)
        q.z = float(state.heading)
        return msg
    tf.lookup_transform.side_effect = transform

    def parameter_client(kind, name):
        if name in ("planner_server/get_state", "controller_server/get_state"):
            from lifecycle_msgs.msg import State

            client = Mock()

            def state_reply(_):
                reply = Mock()
                polls, state.inactive_polls = state.inactive_polls, max(0, state.inactive_polls - 1)
                reply.result.return_value.current_state.id = State.PRIMARY_STATE_INACTIVE if polls else State.PRIMARY_STATE_ACTIVE
                return reply
            client.call_async.side_effect = state_reply
            return client
        assert name in ("local_costmap/local_costmap/get_parameters", "global_costmap/global_costmap/get_parameters")
        client = Mock()
        client.call_async.return_value.result.return_value.values = [
            ParameterValue(type=ParameterType.PARAMETER_DOUBLE, double_value=state.radius),
            ParameterValue(type=ParameterType.PARAMETER_DOUBLE, double_value=0.1),
            ParameterValue(type=ParameterType.PARAMETER_STRING, string_value="[]")]
        return client
    node.create_client.side_effect = parameter_client
    monkeypatch.setattr(rclpy, "init", Mock())
    monkeypatch.setattr(rclpy, "create_node", Mock(return_value=node))
    monkeypatch.setattr(rclpy, "spin_once", Mock())
    monkeypatch.setattr(rclpy, "try_shutdown", Mock())
    monkeypatch.setattr(rclpy.action, "ActionClient", action_client)
    monkeypatch.setattr(tf2_ros, "Buffer", Mock(return_value=tf))
    monkeypatch.setattr(tf2_ros, "TransformListener", Mock())
    wall = iter(range(100000))
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: next(wall)))
    events = []

    def emit(**event):
        events.append(event)
        if event["event"] == "path":
            commands.pending.put_nowait((worker.time.monotonic(), {"command": "grant"}))

    def run(vehicle="AMR_01", plan=None):
        commands.pending.put_nowait((0, plan or {"command": "plan", "goals": GOALS, "radius": 0.9}))
        one_job(vehicle, commands, emit)
    return SimpleNamespace(**locals())


def test_jazzy_two_granted_paths_fresh_tf_and_namespaced_servers(jazzy):
    j = jazzy
    j.run()
    kwargs = j.rclpy.create_node.call_args.kwargs
    assert kwargs["namespace"] == "/amr_01"
    assert {"/tf:=tf", "/tf_static:=tf_static"} <= set(kwargs["cli_args"])
    assert j.sent == ["compute_path_to_pose", "follow_path"] * 2
    assert j.events == [{"event": "path", "index": 0, "points": [[0., 1.], [3., 1.]]},
                        {"event": "arrived", "index": 0},
                        {"event": "path", "index": 1, "points": [[3., 1.], [5., 1.]]},
                        {"event": "arrived", "index": 1}, {"event": "done"}]


@pytest.mark.parametrize("setting,value,exc,match", [
    ("heading", False, RuntimeError, "heading"), ("stale", True, TimeoutError, "post-result"),
    ("radius", 0.7, ValueError, "radius"), ("moved", True, ValueError, "granted start"),
    ("action_error", 5, RuntimeError, "error=5"), ("cancel_on_result", True, InterruptedError, "stdin"),
    ("stuck", True, worker.GoalShutdownError, "shutdown unconfirmed")])
def test_jazzy_fails_closed(jazzy, setting, value, exc, match):
    j = jazzy
    setattr(j.state, setting, value)
    if setting == "stuck":
        j.state.cancel_on_result = True
    with pytest.raises(exc, match=match):
        j.run()
    assert not any(e["event"] in ("done", "arrived") for e in j.events)
    if setting in ("cancel_on_result", "stuck"):
        handle = j.actions["follow_path"].send_goal_async.return_value.result.return_value
        handle.cancel_goal_async.assert_called_once()
    if setting == "radius":
        assert not j.sent
    j.node.destroy_node.assert_called_once()


def test_agv_requires_planned_heading_before_offering_path(jazzy):
    with pytest.raises(ValueError, match="AGV goal heading"):
        jazzy.run("AGV_01")
    assert not jazzy.events and jazzy.sent == ["compute_path_to_pose"]


def test_plan_waits_for_a_starting_planner_to_become_active(jazzy):
    """Nav2 rejects goals while a server is still inactive; the worker must wait for ACTIVE instead of failing the job."""
    nav = worker.Navigation("AMR_01", jazzy.node, jazzy.commands)
    jazzy.state.inactive_polls = 3
    nav.plan(GOALS[0])
    assert jazzy.state.inactive_polls == 0 and jazzy.sent == ["compute_path_to_pose"]


def test_server_unavailable_does_not_send(jazzy):
    nav = worker.Navigation("AMR_01", jazzy.node, jazzy.commands)
    jazzy.actions["compute_path_to_pose"].server_is_ready.return_value = False
    with pytest.raises(TimeoutError, match=f"{worker.DISCOVERY_SECONDS}s waiting for compute_path_to_pose server"):
        nav.plan(GOALS[0])
    assert not jazzy.sent


def test_lost_follow_ack_cancels_specific_uuid_and_drains_terminal_result(jazzy):
    from action_msgs.msg import GoalInfo, GoalStatus
    from action_msgs.srv import CancelGoal

    j = jazzy
    nav = worker.Navigation("AMR_01", j.node, j.commands)
    path, _ = nav.plan(GOALS[0])
    j.state.no_ack = True
    cancel, result = Mock(), Mock()
    ids = []

    def cancel_request(req):
        ids.append(req.goal_info.goal_id)
        future = Mock()
        future.result.return_value = CancelGoal.Response(
            goals_canceling=[GoalInfo(goal_id=req.goal_info.goal_id)])
        return future
    cancel.call_async.side_effect = cancel_request
    result.call_async.return_value.result.return_value.status = GoalStatus.STATUS_CANCELED
    nav.active.add("controller_server")  # these tests script the cancel services only
    j.node.create_client.side_effect = [cancel, result]
    with pytest.raises(TimeoutError, match="follow_path acknowledgement"):
        nav.follow(path, GOALS[0])
    assert ids == [j.actions["follow_path"].send_goal_async.call_args.kwargs["goal_uuid"]]
    assert result.call_async.call_args.args[0].goal_id == ids[0]


def test_send_exception_with_no_ack_cannot_release_corridor(jazzy):
    from action_msgs.srv import CancelGoal

    j = jazzy
    nav = worker.Navigation("AMR_01", j.node, j.commands)
    path, _ = nav.plan(GOALS[0])
    sender = j.actions["follow_path"].send_goal_async
    sender.side_effect = RuntimeError("DDS send error")
    raw_cancel = Mock()
    nav.active.add("controller_server")
    j.node.create_client.side_effect = [raw_cancel]
    raw_cancel.call_async.return_value.result.return_value = CancelGoal.Response(
        return_code=CancelGoal.Response.ERROR_UNKNOWN_GOAL_ID)
    with pytest.raises(worker.GoalShutdownError, match="cannot exclude a late send"):
        nav.follow(path, GOALS[0])
    assert raw_cancel.call_async.call_args.args[0].goal_info.goal_id == sender.call_args.kwargs["goal_uuid"]


def test_jazzy_authored_routes_are_followed_without_asking_nav2_to_plan(jazzy, monkeypatch):
    j = jazzy
    original = worker.Navigation.authored

    def authored(self, route, goal):
        path, points = original(self, route, goal)
        j.state.path = path  # the mocked follow_path server checks it was handed the path it expects
        return path, points

    monkeypatch.setattr(worker.Navigation, "authored", authored)
    j.run(plan={"command": "plan", "goals": GOALS, "radius": 0.9, "routes": [[[0, 1], [3, 1]], [[3, 1], [5, 1]]]})
    assert "compute_path_to_pose" not in j.sent and j.sent.count("follow_path") == 2
    paths = [e for e in j.events if e["event"] == "path"]
    assert paths[0]["points"][0] == [0.0, 1.0] and paths[0]["points"][-1] == [3.0, 1.0]
    assert j.state.path.poses[-1].pose.orientation.z == 1.0  # the last pose takes the goal's heading


def test_jazzy_a_robot_off_its_authored_route_or_a_route_missing_the_goal_is_refused(jazzy):
    j = jazzy
    nav = worker.Navigation("AMR_01", j.node, j.commands)
    with pytest.raises(ValueError, match="not at the start"):
        nav.authored([(10.0, 1.0), (3.0, 1.0)], GOALS[0])
    with pytest.raises(ValueError, match="ends outside arrival tolerance"):
        nav.authored([(0.0, 1.0), (2.0, 1.0)], GOALS[0])
    assert "follow_path" not in j.sent


def test_paths_split_at_cusps_into_one_piece_per_direction():
    straight = [(0, 0), (1, 0), (2, 0)]
    assert worker.direction_pieces(straight) == [(0, 2)]
    # forward out of a port, back up past it, forward again: two cusps, pieces share the cusp point
    shuffle = [(0, 0), (1, 0), (2, 0), (1.5, 0.2), (1, 0.5), (1.5, 1), (2.5, 1)]
    assert worker.direction_pieces(shuffle) == [(0, 2), (2, 4), (4, 6)]
    assert worker.direction_pieces([(0, 0), (1, 1)]) == [(0, 1)]
    assert worker.direction_pieces([(0, 0), (1, 0), (1, 0), (2, 0)]) == [(0, 3)]  # a repeated point where two paths join is no cusp


def test_forklift_paths_line_up_straight_into_the_port_and_back_out_of_a_shuffle():
    def path_of(*points):
        poses = [SimpleNamespace(pose=SimpleNamespace(position=SimpleNamespace(x=x, y=y))) for x, y in points]
        return SimpleNamespace(header="map", poses=poses)

    def at(goal):
        return tuple(round(v, 2) + 0.0 for v in goal["position"][:2]) if goal else None

    def compute(goal, start=None):
        calls.append((at(goal), at(start)))
        return middles.get(at(goal)) or path_of(at(start) or (0, 0), at(goal))

    calls, middles, blocked = [], {}, set()
    nav = SimpleNamespace(compute=compute, straight=lambda a, b: None if at(b) in blocked else path_of(at(a), at(b)).poses)
    goal = worker.goal_at(0.0, 50.0, math.pi / 2)  # port entered heading +y
    here = (0.0, 0.0, 0.0, math.pi / 2)  # nose-in at a port, heading +y
    points = lambda path: [(p.pose.position.x, p.pose.position.y) for p in path.poses]
    lined_up = lambda path, **more: worker.Navigation.lined_up(nav, path, goal, here, **more)

    clean = path_of((0, 0), (0, -5), (0, 50))  # 5 m back out, then forward: no need to back out again, but still line up
    assert points(lined_up(clean)) == [(0, 0), (0, 44), (0, 50)]

    shuffle = path_of((0, 0), (0.3, -1), (0.5, 0), (0, 49), (0.3, 48.6), (0, 50))  # 1 m out, ..., 1.4 m three-point turn in
    assert points(lined_up(shuffle)) == [(0, 0), (0, -3), (0, 44), (0, 50)]

    middles[(0.0, 44.0)] = path_of((0, -3), (0, 44.7), (0, 44))  # a 0.7 m shuffle at 6 m before the port: line up at 5 m instead
    calls.clear()
    assert points(lined_up(shuffle)) == [(0, 0), (0, -3), (0, 45), (0, 50)] and len(calls) == 2

    for y in (42.0, 43.0, 45.0, 46.0):  # every distance ends in a shuffle: take the one with the fewest short pieces
        middles[(0.0, y)] = path_of((0, -3), (0, y + 0.7), (0, y), (0, y + 0.7), (0, y))
    assert (0, 44.7) in points(lined_up(shuffle))

    short = path_of((0, 0), (0, 4))
    assert lined_up(short) is short  # a 4 m leg is left alone
    one_move = path_of((0, 47), (0, 50))
    assert lined_up(one_move, back_out=False) is one_move  # so is a replan that gets there in one move
    assert points(lined_up(shuffle, back_out=False))[:2] != [(0, 0), (0, -3)]  # a replan never backs out again

    blocked.add((0.0, -3.0))
    assert lined_up(shuffle) is shuffle  # no room behind
    blocked = {(0.0, 50.0)}
    nav.straight = lambda a, b: None if at(b) in blocked else path_of(at(a), at(b)).poses
    assert lined_up(shuffle) is shuffle  # no straight run in

    def no_room(goal, start=None):
        raise RuntimeError("compute_path_to_pose status=6 error=205")
    nav.compute, blocked = no_room, set()
    assert lined_up(shuffle) is shuffle


def test_planned_paths_are_replanned_from_the_real_pose_after_each_cusp_and_authored_ones_are_not():
    from geometry_msgs.msg import PoseStamped
    from nav_msgs.msg import Path as RosPath

    def path_of(*points):
        path = RosPath()
        path.header.frame_id = "map"
        for x, y in points:
            pose = PoseStamped()
            pose.pose.position.x, pose.pose.position.y = float(x), float(y)
            path.poses.append(pose)
        return path

    followed, poses = [], iter([(0.0, 0.0, 0.0, 0.0), (1.8, 0.3, 0.0, 0.0), (0.0, 0.3, 0.0, 0.0)])  # at grant, at the cusp, at the goal
    replanned = path_of((1.8, 0.3), (0, 0.3))  # from where the vehicle really stopped, not the planned cusp at (2, 0)
    nav = SimpleNamespace(ns="amr_01", node=SimpleNamespace(get_clock=lambda: SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=1))),
                          clients={}, wait=lambda predicate, *a: predicate(), wait_active=lambda server: None,
                          pose=lambda after=0: next(poses), standstill=lambda: lambda: next(poses), compute=lambda goal: replanned,
                          execute=lambda action, name, request, seconds, watch=None: followed.append(
                              ([(p.pose.position.x, p.pose.position.y) for p in request.path.poses], request.goal_checker_id)))
    from nav2_msgs.action import FollowPath
    nav.clients[FollowPath] = SimpleNamespace(server_is_ready=lambda: True)
    planned = path_of((0, 0), (2, 0), (0, 0.1))  # forward to a cusp, then back
    worker.Navigation.follow(nav, planned, {"position": [0.0, 0.3, 0.0], "orientation": [0, 0, 0, 1]}, replan=True)
    assert followed == [([(0, 0), (2, 0)], "cusp_checker"), ([(1.8, 0.3), (0, 0.3)], "goal_checker")]

    followed.clear()
    poses = iter([(0.0, 0.0, 0.0, 0.0), (0.0, 0.1, 0.0, 0.0)])
    worker.Navigation.follow(nav, planned, {"position": [0.0, 0.1, 0.0], "orientation": [0, 0, 0, 1]})  # authored: no replan
    assert followed == [([(0, 0), (2, 0)], "cusp_checker"), ([(2, 0), (0, 0.1)], "goal_checker")]

    followed.clear()  # a piece that makes no progress is planned again from the real pose, while replans last
    poses = iter([(0.0, 0.0, 0.0, 0.0), (1.0, 0.5, 0.0, 0.0), (0.0, 0.3, 0.0, 0.0)])
    replies = iter([RuntimeError("follow_path status=6 error=105"), None])

    def execute(action, name, request, seconds, watch=None):
        followed.append([(p.pose.position.x, p.pose.position.y) for p in request.path.poses])
        reply = next(replies)
        if reply:
            raise reply
    nav.execute = execute
    worker.Navigation.follow(nav, path_of((0, 0), (0, 0.3)), {"position": [0.0, 0.3, 0.0], "orientation": [0, 0, 0, 1]}, replan=True)
    assert followed == [[(0, 0), (0, 0.3)], [(1.8, 0.3), (0, 0.3)]]
    poses, replies = iter([(0.0, 0.0, 0.0, 0.0)]), iter([RuntimeError("follow_path status=6 error=105")])
    with pytest.raises(RuntimeError, match="error=105"):
        worker.Navigation.follow(nav, path_of((0, 0), (0, 0.3)), {"position": [0.0, 0.3, 0.0], "orientation": [0, 0, 0, 1]})

    # a replan that leaves the granted path is not driven: the rest of the granted one is, or the stall is reported
    nav.compute = lambda goal: path_of((1.8, 0.3), (1.8, 9), (0, 0.1))
    nav.execute = lambda action, name, request, seconds, watch=None: followed.append([(p.pose.position.x, p.pose.position.y) for p in request.path.poses])
    followed.clear()
    poses = iter([(0.0, 0.0, 0.0, 0.0), (1.8, 0.3, 0.0, 0.0), (0.0, 0.1, 0.0, 0.0)])
    worker.Navigation.follow(nav, planned, {"position": [0.0, 0.1, 0.0], "orientation": [0, 0, 0, 1]}, replan=True)
    assert followed == [[(0, 0), (2, 0)], [(2, 0), (0, 0.1)]]

    followed.clear()  # a long next piece absorbs the cusp error: no replan
    poses = iter([(0.0, 0.0, 0.0, 0.0), (-20.0, 0.0, 0.0, 0.0)])
    worker.Navigation.follow(nav, path_of((0, 0), (2, 0), (-20, 0)), {"position": [-20.0, 0.0, 0.0], "orientation": [0, 0, 0, 1]}, replan=True)
    assert followed == [[(0, 0), (2, 0)], [(2, 0), (-20, 0)]]


def test_arrival_is_judged_once_the_vehicle_stands_still():
    times, rolling = iter(range(0, 10_000, 100)), iter([0.0, 0.3, 0.5, 0.6, 0.6, 0.6, 0.6, 0.6, 0.6, 0.6, 0.6])  # every 100 ms
    clock = SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=next(times) * 1_000_000))
    nav = SimpleNamespace(node=SimpleNamespace(get_clock=lambda: clock), pose=lambda after: (next(rolling), 0.0, 0.0, 0.0))
    check = worker.Navigation.standstill(nav)
    polls = [check() for _ in range(9)]
    assert polls[:8] == [None] * 8 and polls[8] == (0.6, 0.0, 0.0, 0.0)


def test_a_vehicle_circling_a_point_it_cannot_reach_is_stopped():
    circle = iter((2 * math.cos(a / 10), 2 * math.sin(a / 10), 0.0, 0.0) for a in range(1000))
    check = worker.overrun_watch(lambda: next(circle), 1.5)
    with pytest.raises(worker.Overrun):
        for _ in range(100):  # 20 m around a 1.5 m piece
            check()
    line = iter([None] + [(x / 10, 0.01 * (x % 2), 0.0, 0.0) for x in range(16)] + [(1.5, 0.01 * (x % 2), 0.0, 0.0) for x in range(500)])
    check = worker.overrun_watch(lambda: next(line), 1.5)
    for _ in range(500):  # drives the piece, then stands at the end with pose jitter
        check()
