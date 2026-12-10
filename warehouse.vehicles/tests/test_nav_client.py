import importlib.util
from pathlib import Path
import unittest
from concurrent.futures import Future
import contextlib
import io
import json
import math
import queue
import sys
import types
from unittest.mock import Mock, patch

package = types.ModuleType("nav2_client_tests")
package.__path__ = [str(Path(__file__).parents[1] / "forklift_nav2")]
sys.modules[package.__name__] = package
spec = importlib.util.spec_from_file_location(
    "nav2_client_tests.nav_client", Path(__file__).parents[1] / "forklift_nav2" / "nav_client.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class GoalValidationTests(unittest.TestCase):
    def test_accepts_finite_planar_goals(self):
        goals = [[1, -2.0, 3.14], [0, 0, 0]]
        self.assertEqual(module.validate_goals(goals), goals)

    def test_rejects_malformed_nonfinite_and_non_numeric_goals(self):
        for goals in (None, [], "abc", [1], [[1, 2]], [[1, 2, float("inf")]],
                      [[1, 2, True]], [["1", 2, 3]], [[1, 2, None]], {"goal": [1, 2, 3]}):
            with self.subTest(goals=goals), self.assertRaises(ValueError):
                module.validate_goals(goals)

    def test_validates_backup_steps_and_rejects_invalid_distances(self):
        steps = [[1, 2, 0], {"backup": 2.0}, [3, 4, 0]]
        self.assertEqual(module.validate_goals(steps), steps)
        for value in (0, -1, True, float("inf"), "2", 10):
            with self.subTest(value=value), self.assertRaises(ValueError):
                module.validate_goals([{"backup": value}])

    def test_precision_steps_reject_nonfinite_and_ambiguous_commands(self):
        steps = [{"dock": [1, 2, 0]}, {"undock": 2}]
        self.assertEqual(module.validate_goals(steps), steps)
        for step in ({"dock": [1, 2]}, {"dock": [1, 2, float("nan")]},
                     {"dock": [1, 2, 0], "undock": 2}, {"undock": -1}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                module.validate_goals([step])

    def test_forward_arrivals_validate_pose_and_reject_mixed_commands(self):
        steps = [{"forward": [1, 2, 0]}]
        self.assertEqual(module.validate_goals(steps), steps)
        for step in ({"forward": [1, 2]}, {"forward": [1, 2, True]},
                     {"forward": [1, 2, float("inf")]},
                     {"forward": [1, 2, 0], "dock": [1, 2, 0]}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                module.validate_goals([step])

    def test_reverse_docking_departure_and_transit_candidates_are_validated(self):
        steps = [{"transit": [[-4, 0, 0], [-4, 2, 0]], "via": [0, 3, 0]},
                 {"rear_dock": [-2, 0, 0]}, {"depart": [-4, 0, 0]}]
        self.assertEqual(module.validate_goals(steps), steps)
        for step in ({"transit": [], "via": None},
                     {"transit": [{"dock": [1, 2, 0]}], "via": None},
                     {"transit": [[1, 2, 0]], "via": [0, True, 0]},
                     {"rear_dock": [1, 2, float("nan")]}, {"depart": [1, 2]}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                module.validate_goals([step])


class StopMonitorTests(unittest.TestCase):
    def test_requires_fresh_continuously_stationary_odometry(self):
        monitor = module.StopMonitor()
        monitor.update(0, 0, 0)
        monitor.update(0, 0, 0.3)
        monitor.update(0, 0, 0.6)
        self.assertTrue(monitor.stopped(0.6))
        self.assertFalse(monitor.stopped(1.2))
        monitor.update(0.1, 0, 1.3)
        monitor.update(0, 0, 1.4)
        self.assertFalse(monitor.stopped(1.8))
        monitor.update(0, 0, 1.7)
        monitor.update(0, 0, 2.0)
        self.assertTrue(monitor.stopped(2.0))
        monitor.update(float("nan"), 0, 2.1)
        self.assertFalse(monitor.stopped(2.1))

    def test_old_or_future_odometry_cannot_confirm_stop(self):
        monitor = module.StopMonitor()
        for now in (0, 0.3, 0.6):
            monitor.update(0, 0, now, stamp_age=1.0)
        self.assertFalse(monitor.stopped(0.6))
        monitor.update(0, 0, 0.7, stamp_age=-1.0)
        self.assertFalse(monitor.stopped(0.7))


class ActionClientTests(unittest.TestCase):
    def run_client(self, scenario, accepted=True, pending=False, odometry=True, backup_ready=True):
        inbox, results, responses = queue.Queue(), [], []
        action, backup, node, rclpy = Mock(), Mock(), Mock(), Mock()
        self.ros_node = node
        cancel_client = Mock()
        cancel_client.service_is_ready.return_value = True
        cancel_response = Future()
        cancel_response.set_result(types.SimpleNamespace(goals_canceling=[
            types.SimpleNamespace(goal_id=types.SimpleNamespace(uuid=[1] * 16))]))
        cancel_client.call_async.return_value = cancel_response
        action.server_is_ready.return_value = True
        backup.server_is_ready.return_value = backup_ready
        lifecycle = Mock()
        lifecycle.service_is_ready.return_value = True
        ready = Future()
        ready.set_result(types.SimpleNamespace(current_state=types.SimpleNamespace(id=3)))
        lifecycle.call_async.return_value = ready
        dock_lifecycle = Mock()
        dock_lifecycle.service_is_ready.return_value = True
        dock_ready = Future()
        dock_ready.set_result(types.SimpleNamespace(current_state=types.SimpleNamespace(id=3)))
        dock_lifecycle.call_async.return_value = dock_ready
        self.dock_lifecycle = dock_lifecycle
        self.lifecycle = lifecycle
        self.lifecycle_state = ready.result().current_state
        node.create_client.side_effect = [lifecycle, cancel_client, dock_lifecycle]
        status_callbacks = []
        clock = [0.0]
        self.odom_pose = [0.0, 0.0, 0.0]
        node.get_clock.return_value.now.side_effect = lambda: types.SimpleNamespace(
            nanoseconds=int(clock[0] * 1_000_000_000), to_msg=lambda: Mock())
        def subscribe(*args):
            status_callbacks.append(args[2])
            if len(status_callbacks) == 1:
                self.status_callback = args[2]
            return Mock()
        node.create_subscription.side_effect = subscribe
        rclpy.create_node.return_value = node
        rclpy.ok.return_value = True
        def send(goal, feedback_callback):
            handle = Mock(accepted=accepted)
            result = Future()
            handle.get_result_async.return_value = result
            cancel = Future()
            cancel.set_result(types.SimpleNamespace(goals_canceling=[1]))
            handle.cancel_goal_async.return_value = cancel
            results.append((handle, result, feedback_callback))
            response = Future()
            responses.append((response, handle))
            if not pending:
                response.set_result(handle)
            return response
        action.send_goal_async.side_effect = send
        backup.send_goal_async.side_effect = send
        steps = iter(scenario)
        def spin(*args, **kwargs):
            clock[0] += 0.25
            if odometry and getattr(self, "odom_enabled", True) and len(status_callbacks) > 1:
                vector = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)
                status_callbacks[1](types.SimpleNamespace(
                    header=types.SimpleNamespace(frame_id="forklift_agv/odom", stamp=types.SimpleNamespace(
                        sec=int(clock[0]), nanosec=int((clock[0] % 1) * 1_000_000_000))),
                    pose=types.SimpleNamespace(pose=types.SimpleNamespace(
                        position=types.SimpleNamespace(x=self.odom_pose[0], y=self.odom_pose[1], z=0.0),
                        orientation=types.SimpleNamespace(x=0.0, y=0.0,
                            z=math.sin(self.odom_pose[2] / 2), w=math.cos(self.odom_pose[2] / 2)))),
                    twist=types.SimpleNamespace(twist=types.SimpleNamespace(linear=vector, angular=vector))))
            try:
                next(steps)(inbox, results, responses)
            except StopIteration:
                inbox.put({"command": "shutdown"})
        rclpy.spin_once.side_effect = spin
        def goal():
            return types.SimpleNamespace(pose=types.SimpleNamespace(
                header=types.SimpleNamespace(), pose=types.SimpleNamespace(
                    position=types.SimpleNamespace(z=0.0),
                    orientation=types.SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0))))
        def backup_goal():
            return types.SimpleNamespace(target=types.SimpleNamespace(x=0.0, y=0.0, z=0.0),
                                         speed=0.0, time_allowance=types.SimpleNamespace(sec=0, nanosec=0))
        def follow_goal():
            return types.SimpleNamespace(path=None, controller_id="", goal_checker_id="")
        def pose_stamped():
            return goal().pose
        def cancel_request():
            return types.SimpleNamespace(goal_info=types.SimpleNamespace(
                goal_id=types.SimpleNamespace(uuid=[]),
                stamp=types.SimpleNamespace(sec=0, nanosec=0)))
        self.dock_action, self.undock_action = Mock(), Mock()
        self.dock_action.server_is_ready.return_value = True
        self.undock_action.server_is_ready.return_value = True
        self.dock_action.send_goal_async.side_effect = send
        self.undock_action.send_goal_async.side_effect = send
        self.transit_action, self.planner_action = Mock(), Mock()
        self.transit_action.server_is_ready.return_value = True
        self.planner_action.server_is_ready.return_value = True
        self.transit_action.send_goal_async.side_effect = send
        def plan(goal):
            handle = Mock(accepted=True)
            result = Future()
            result.set_result(types.SimpleNamespace(status=4, result=types.SimpleNamespace(
                error_code=0, error_msg="", path=types.SimpleNamespace(
                    header=types.SimpleNamespace(frame_id="forklift_agv/map"),
                    poses=[goal.start, *goal.goals]))))
            handle.get_result_async.return_value = result
            response = Future()
            response.set_result(handle)
            return response
        self.planner_action.send_goal_async.side_effect = plan
        modules = {"rclpy": rclpy, "rclpy.action": types.SimpleNamespace(
            ActionClient=Mock(side_effect=[action, backup, self.dock_action, self.undock_action,
                                          self.transit_action, self.planner_action])),
            "rclpy.parameter": types.SimpleNamespace(Parameter=Mock()),
            "action_msgs.msg": types.SimpleNamespace(GoalStatus=types.SimpleNamespace(
                STATUS_ACCEPTED=1, STATUS_EXECUTING=2, STATUS_CANCELING=3, STATUS_SUCCEEDED=4),
                GoalStatusArray=Mock()),
            "action_msgs.srv": types.SimpleNamespace(CancelGoal=types.SimpleNamespace(Request=cancel_request)),
            "nav2_msgs.action": types.SimpleNamespace(NavigateToPose=types.SimpleNamespace(Goal=goal),
                                                       ComputePathThroughPoses=types.SimpleNamespace(
                                                           Goal=lambda: types.SimpleNamespace()),
                                                       FollowPath=types.SimpleNamespace(Goal=follow_goal),
                                                       BackUp=types.SimpleNamespace(Goal=backup_goal)),
            "nav_msgs.msg": types.SimpleNamespace(Odometry=Mock(), Path=lambda: types.SimpleNamespace(
                header=types.SimpleNamespace(), poses=[])),
            "geometry_msgs.msg": types.SimpleNamespace(PoseStamped=pose_stamped),
            "lifecycle_msgs.srv": types.SimpleNamespace(GetState=types.SimpleNamespace(Request=Mock()))}
        output = io.StringIO()
        self.action_clients = modules["rclpy.action"].ActionClient
        with patch.dict(sys.modules, modules), patch.object(module.queue, "Queue", return_value=inbox), \
                patch.object(module.threading, "Thread"), patch.object(module.time, "monotonic", lambda: clock[0]), \
                contextlib.redirect_stdout(output):
            self.exit_code = module.main()
        action.cancel_client = cancel_client
        action.backup = backup
        action.status_callback = status_callbacks[0]
        return [json.loads(line) for line in output.getvalue().splitlines()], action, results

    @staticmethod
    def configure_external(inbox, *_):
        inbox.put({"command": "configure", "require_docking": False,
                   "require_odometry": True, "mission": 77})

    def test_external_robot_requires_fresh_valid_odometry_before_ready(self):
        for enabled, invalid in ((False, False), (True, True), (True, False)):
            with self.subTest(enabled=enabled, invalid=invalid):
                def configure(inbox, *_):
                    self.odom_pose[0] = float("nan") if invalid else 0
                    self.configure_external(inbox)
                events, _, _ = self.run_client(
                    [configure] + [lambda *_: None] * 8, odometry=enabled)
                ready = [event for event in events if event["event"] == "ready" and event["mission"] == 77]
                self.assertEqual(bool(ready), enabled and not invalid)

    def test_external_robot_losing_odometry_is_reported_unavailable(self):
        def lose_odometry(*_):
            self.odom_enabled = False
        events, _, _ = self.run_client(
            [self.configure_external] + [lambda *_: None] * 8 +
            [lose_odometry] + [lambda *_: None] * 12)
        self.assertIn("ready", [event["event"] for event in events if event["mission"] == 77])
        self.assertTrue(any(event["event"] == "unavailable" and "odometry" in event["message"]
                            for event in events))

    def test_external_namespace_applies_to_actions_lifecycle_cancel_and_odometry(self):
        with patch.dict("os.environ", {"FORKLIFT_NAV2_NAMESPACE": "/fleet/truck_2"}):
            self.run_client([self.configure_external] + [lambda *_: None] * 8)
        self.assertEqual([call.args[1] for call in self.ros_node.create_subscription.call_args_list],
                         ["/fleet/truck_2/navigate_to_pose/_action/status", "/fleet/truck_2/odom"])
        self.assertEqual([call.args[1] for call in self.ros_node.create_client.call_args_list], [
            "/fleet/truck_2/bt_navigator/get_state",
            "/fleet/truck_2/navigate_to_pose/_action/cancel_goal",
            "/fleet/truck_2/docking/controller_server/get_state"])
        self.assertEqual(self.action_clients.call_args_list[0].args[2], "/fleet/truck_2/navigate_to_pose")

    @staticmethod
    def navigate(inbox, *_):
        inbox.put({"command": "navigate", "goals": [[1, 2, 0], [3, 4, 0]], "mission": 7})

    def test_external_fms_transit_does_not_require_precision_servers(self):
        def configure(inbox, *_):
            self.dock_lifecycle.service_is_ready.return_value = False
            self.dock_action.server_is_ready.return_value = False
            self.undock_action.server_is_ready.return_value = False
            inbox.put({"command": "configure", "require_docking": False})
        def finish(_, results, __):
            if results:
                results[-1][1].set_result(types.SimpleNamespace(status=4))
        events, action, _ = self.run_client(
            [configure] + [lambda *_: None] * 8 + [self.navigate, finish, finish])
        self.assertIn("ready", [event["event"] for event in events])
        self.assertIn("complete", [event["event"] for event in events])
        self.assertNotIn("error", [event["event"] for event in events])
        self.assertEqual(action.send_goal_async.call_count, 2)

    def test_only_explicit_forward_arrival_selects_forward_navigation_tree(self):
        def navigate(inbox, *_):
            inbox.put({"command": "navigate", "goals": [
                {"forward": [1, 2, 0]}, [3, 4, 0]], "mission": 7})
        def finish(_, results, __):
            if results:
                results[-1][1].set_result(types.SimpleNamespace(status=4))
        events, action, _ = self.run_client(
            [lambda *_: None] * 8 + [navigate, finish] + [lambda *_: None] * 5 + [finish])
        self.assertNotIn("error", [event["event"] for event in events])
        self.assertEqual(action.send_goal_async.call_count, 2, events)
        forward, ordinary = [call.args[0] for call in action.send_goal_async.call_args_list]
        tree = Path(forward.behavior_tree)
        self.assertTrue(tree.is_file())
        from xml.etree import ElementTree
        self.assertEqual(ElementTree.parse(tree).find(".//ComputePathToPose").get("planner_id"), "ForwardOnly")
        self.assertEqual(ordinary.behavior_tree, "")

    @staticmethod
    def result(status):
        return lambda inbox, results, responses: results[-1][1].set_result(types.SimpleNamespace(status=status))

    def test_waits_until_lifecycle_active_and_runs_sequential_goals(self):
        def feedback(inbox, results, responses):
            results[-1][2](types.SimpleNamespace(feedback=types.SimpleNamespace(distance_remaining=1.5)))
        events, action, _ = self.run_client([
            lambda *_: None, self.navigate, feedback, self.result(4), self.result(4)])
        self.assertEqual([e["event"] for e in events], ["ready", "moving", "feedback", "moving", "complete"])
        self.assertEqual(action.send_goal_async.call_count, 2)
        self.assertEqual(events[-2]["mission"], 7)
        self.assertEqual(action.send_goal_async.call_args.args[0].pose.header.frame_id, "forklift_agv/map")

    def test_detects_navigator_deactivation_during_active_mission(self):
        def deactivate(*_):
            self.lifecycle_state.id = 2
        events, _, _ = self.run_client([
            lambda *_: None, self.navigate, deactivate, *([lambda *_: None] * 8)])
        self.assertEqual(sum(event["event"] == "unavailable" for event in events), 1)
        self.assertIn("inactive", next(event["message"] for event in events
                                       if event["event"] == "unavailable").lower())
        self.assertNotIn("complete", [event["event"] for event in events])

    def test_startup_timeout_is_reported_as_a_failure(self):
        def inactive(*_):
            self.lifecycle_state.id = 2
        events, _, _ = self.run_client([inactive, *([lambda *_: None] * 725)])
        self.assertEqual(events[-1]["event"], "startup_failed")
        self.assertIn("not active after 180 seconds", events[-1]["message"])
        self.assertEqual(self.exit_code, 1)

    def test_late_feedback_does_not_get_attributed_to_the_next_goal(self):
        def late_feedback(inbox, results, responses):
            results[0][2](types.SimpleNamespace(feedback=types.SimpleNamespace(distance_remaining=46.7)))
            results[1][2](types.SimpleNamespace(feedback=types.SimpleNamespace(distance_remaining=3.0)))
        events, _, _ = self.run_client([
            lambda *_: None, self.navigate, self.result(4), late_feedback, self.result(4)])
        feedback = [event for event in events if event["event"] == "feedback"]
        self.assertEqual([(event["index"], event["distance"]) for event in feedback], [(1, 3.0)])

    def test_unresponsive_lifecycle_check_reports_failure(self):
        def block_next_check(*_):
            self.lifecycle.call_async.return_value = Future()
        events, _, _ = self.run_client([
            lambda *_: None, self.navigate, block_next_check, *([lambda *_: None] * 30)])
        self.assertIn("timed out", next(event["message"] for event in events
                                       if event["event"] == "unavailable"))
        self.lifecycle.remove_pending_request.assert_called()

    def test_invalid_distance_feedback_is_reported_as_error(self):
        def invalid(inbox, results, responses):
            results[-1][2](types.SimpleNamespace(feedback=types.SimpleNamespace(distance_remaining=float("nan"))))
        events, _, _ = self.run_client([lambda *_: None, self.navigate, invalid])
        self.assertIn("invalid remaining distance", events[-1]["message"])
        self.assertNotIn("feedback", [event["event"] for event in events])

    def test_action_rejection_and_abort_are_errors_not_success(self):
        for accepted, steps, message in (
            (False, [], "rejected"), (True, [self.result(6)], "status 6"),
        ):
            with self.subTest(message=message):
                events, _, _ = self.run_client([lambda *_: None, self.navigate, *steps], accepted=accepted)
                self.assertTrue(any(message in e.get("message", "") for e in events))
                self.assertNotIn("complete", [e["event"] for e in events])

    def test_navigation_abort_reports_code_without_an_empty_message(self):
        def failure(inbox, results, responses):
            results[-1][1].set_result(types.SimpleNamespace(
                status=6, result=types.SimpleNamespace(error_code=204, error_msg="")))
        events, _, _ = self.run_client([lambda *_: None, self.navigate, failure])
        message = next(event["message"] for event in events if event["event"] == "error")
        self.assertIn("error code 204", message)
        self.assertFalse(message.endswith(": "))

    def test_controller_collision_abort_does_not_start_reverse_or_next_goal(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [[1, 2, 0], {"backup": 2.0}, [3, 4, 0]],
                       "mission": 8})
        def collision(inbox, results, responses):
            results[-1][1].set_result(types.SimpleNamespace(
                status=6, result=types.SimpleNamespace(error_code=106, error_msg="Collision ahead")))
        events, action, _ = self.run_client([lambda *_: None, mission, collision, *([lambda *_: None] * 4)])
        self.assertIn("error code 106: Collision ahead", events[-1]["message"])
        self.assertEqual(action.send_goal_async.call_count, 1)
        action.backup.send_goal_async.assert_not_called()
        self.assertNotIn("complete", [event["event"] for event in events])

    def test_cancel_before_acceptance_waits_for_terminal_result(self):
        def cancel(inbox, *_):
            inbox.put({"command": "cancel"})
        def accept(inbox, results, responses):
            future, handle = responses[-1]
            future.set_result(handle)
        events, _, results = self.run_client(
            [lambda *_: None, self.navigate, cancel, accept, self.result(5)], pending=True)
        results[0][0].cancel_goal_async.assert_called_once()
        self.assertNotIn("moving", [e["event"] for e in events])
        self.assertEqual(events[-1]["event"], "cancelled")

    def test_cancel_all_waits_until_external_fms_goal_is_terminal(self):
        def cancel_all(inbox, *_):
            inbox.put({"command": "cancel_all", "mission": 12})
        def active(inbox, _, __):
            self.status_callback(types.SimpleNamespace(status_list=[
                types.SimpleNamespace(status=2, goal_info=types.SimpleNamespace(
                    goal_id=types.SimpleNamespace(uuid=[1] * 16)))]))
        def terminal(inbox, _, __):
            self.status_callback(types.SimpleNamespace(status_list=[
                types.SimpleNamespace(status=5, goal_info=types.SimpleNamespace(
                    goal_id=types.SimpleNamespace(uuid=[1] * 16)))]))
        events, action, _ = self.run_client([
            lambda *_: None, cancel_all, active, terminal])
        self.assertEqual([event["event"] for event in events], ["ready", "cancelled"])
        self.assertEqual(events[-1]["mission"], 12)
        request = action.cancel_client.call_async.call_args.args[0]
        self.assertEqual(request.goal_info.goal_id.uuid, [0] * 16)

    def test_invalid_commands_and_overlapping_missions_are_explicit_errors(self):
        def invalid(inbox, *_):
            inbox.put({"command": "garbage"})
            inbox.put({"command": "navigate", "goals": [[1, 2]]})
        events, _, _ = self.run_client(
            [lambda *_: None, invalid, self.navigate, self.navigate, self.result(4), self.result(4)])
        errors = [e["message"] for e in events if e["event"] == "error"]
        self.assertEqual(len(errors), 3)
        self.assertIn("Cancel", errors[-1])

    def test_backup_steps_run_in_order_and_report_feedback(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [[1, 2, 0], {"backup": 2.0}, [3, 4, 0]],
                       "mission": 8})
        def feedback(inbox, results, responses):
            results[-1][2](types.SimpleNamespace(feedback=types.SimpleNamespace(distance_traveled=0.5)))
        events, action, _ = self.run_client([
            lambda *_: None, mission, self.result(4), lambda *_: None, lambda *_: None, lambda *_: None,
            feedback, self.result(4), lambda *_: None, lambda *_: None, lambda *_: None, self.result(4)])
        self.assertEqual(action.send_goal_async.call_count, 2)
        goal = action.backup.send_goal_async.call_args.args[0]
        self.assertEqual(goal.target.x, -2.0)
        self.assertGreater(goal.speed, 0)
        self.assertGreater(goal.time_allowance.sec, 0)
        self.assertIn("feedback", [event["event"] for event in events])
        self.assertEqual(events[-1]["event"], "complete")

    def test_invalid_backup_feedback_does_not_report_zero_remaining(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"backup": 2.0}], "mission": 8})
        def invalid(inbox, results, responses):
            feedback = types.SimpleNamespace(distance_traveled=float("nan"))
            results[-1][2](types.SimpleNamespace(feedback=feedback))
        events, _, _ = self.run_client([
            lambda *_: None, mission, lambda *_: None, lambda *_: None, lambda *_: None, invalid])
        self.assertIn("invalid remaining distance", events[-1]["message"])
        self.assertNotIn("feedback", [event["event"] for event in events])

    def test_backup_failure_and_cancellation_do_not_advance(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"backup": 2.0}, [3, 4, 0]], "mission": 8})
        def cancel(inbox, *_):
            inbox.put({"command": "cancel"})
        for steps, terminal in (([self.result(6)], "error"),
                                ([cancel, self.result(5)], "cancelled")):
            with self.subTest(terminal=terminal):
                events, action, _ = self.run_client(
                    [lambda *_: None, mission, lambda *_: None, lambda *_: None, lambda *_: None, *steps])
                self.assertEqual(events[-1]["event"], terminal)
                action.send_goal_async.assert_not_called()

    def test_backup_error_includes_nav2_diagnostic(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"backup": 2.0}], "mission": 8})
        def failure(inbox, results, responses):
            results[-1][1].set_result(types.SimpleNamespace(
                status=6, result=types.SimpleNamespace(error_code=714, error_msg="Collision ahead")))
        events, _, _ = self.run_client(
            [lambda *_: None, mission, lambda *_: None, lambda *_: None, lambda *_: None, failure])
        self.assertIn("714", events[-1]["message"])
        self.assertIn("Collision ahead", events[-1]["message"])

    def test_backup_requires_server_and_fresh_stopped_odometry(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"backup": 2.0}], "mission": 8})
        events, action, _ = self.run_client([lambda *_: None, mission], backup_ready=False)
        self.assertIn("backup action is not ready", events[-1]["message"])
        action.backup.send_goal_async.assert_not_called()
        events, action, _ = self.run_client(
            [lambda *_: None, mission, *([lambda *_: None] * 62)], odometry=False)
        self.assertIn("fresh odometry", events[-1]["message"])
        action.backup.send_goal_async.assert_not_called()

    def test_cancellation_while_waiting_to_reverse_prevents_the_backup(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"backup": 2.0}], "mission": 8})
        def cancel(inbox, *_):
            inbox.put({"command": "cancel"})
        events, action, _ = self.run_client([lambda *_: None, mission, cancel])
        self.assertEqual(events[-1]["event"], "cancelled")
        action.backup.send_goal_async.assert_not_called()

    def test_backup_cancellation_before_acceptance_waits_for_terminal_result(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"backup": 2.0}], "mission": 8})
        def cancel(inbox, *_):
            inbox.put({"command": "cancel"})
        def accept(inbox, results, responses):
            future, handle = responses[-1]
            future.set_result(handle)
        events, _, results = self.run_client(
            [lambda *_: None, mission, lambda *_: None, lambda *_: None, lambda *_: None,
             cancel, accept, self.result(5)], pending=True)
        results[0][0].cancel_goal_async.assert_called_once()
        self.assertEqual(events[-1]["event"], "cancelled")

    def test_precision_waits_for_guard_and_verifies_stopped_pose(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"dock": [1, 0, 0]}],
                       "guarded": True, "mission": 8})
        def ready(inbox, *_):
            inbox.put({"command": "command_ready", "mission": 8, "index": 0})
        def finish(inbox, results, responses):
            self.odom_pose = [1, 0, 0]
            self.result(4)(inbox, results, responses)
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 3),
            ready, finish, *([lambda *_: None] * 4)])
        self.assertEqual(self.dock_action.send_goal_async.call_count, 1)
        self.assertIn("command_request", [event["event"] for event in events])
        self.assertIn("docked", [event["event"] for event in events])
        self.assertEqual(events[-1]["event"], "complete")

    def test_rear_docking_tracks_backwards_then_verifies_stationary_rear_clearance(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"rear_dock": [-2, 0, 0]}],
                       "guarded": True, "mission": 8})
        def ready(inbox, *_):
            inbox.put({"command": "command_ready", "mission": 8, "index": 0})
        def finish(inbox, results, responses):
            self.odom_pose = [-2, 0, 0]
            self.result(4)(inbox, results, responses)
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 3),
            ready, finish, *([lambda *_: None] * 4)])
        goal = self.dock_action.send_goal_async.call_args.args[0]
        self.assertEqual(goal.controller_id, "ReverseDock")
        self.assertEqual(goal.goal_checker_id, "rear_goal_checker")
        self.assertLess(goal.path.poses[-1].pose.position.x, goal.path.poses[0].pose.position.x)
        self.assertTrue(next(event for event in events if event["event"] == "docked")["rear"])
        self.assertEqual(events[-1]["event"], "complete")

    def test_transit_compares_nav2_paths_and_executes_selected_path_without_an_h2_stop(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[6, 0, 0], [4, 0, 0]], "via": [0, 10, 0]}],
                "guarded": True, "mission": 8})
        def ready(inbox, *_):
            inbox.put({"command": "command_ready", "mission": 8, "index": 0})
        events, action, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 12),
            ready, self.result(4), *([lambda *_: None] * 4)])
        selected = next(event for event in events if event["event"] == "route_selected")
        self.assertEqual(selected["candidate"], 1)
        self.assertFalse(selected["via"])
        self.assertEqual(selected["distance"], 4)
        goal = self.transit_action.send_goal_async.call_args.args[0]
        self.assertEqual(goal.path.poses[-1].pose.position.x, 4)
        self.planner_action.send_goal_async.assert_called_once()
        request = self.planner_action.send_goal_async.call_args.args[0]
        self.assertEqual(request.planner_id, "ForwardOnly")
        self.assertTrue(request.use_start)
        action.send_goal_async.assert_not_called()
        self.assertEqual(events[-1]["event"], "complete")

    def test_cancel_during_route_search_cannot_start_transit(self):
        pending = Future()
        def mission(inbox, *_):
            self.planner_action.send_goal_async.side_effect = None
            self.planner_action.send_goal_async.return_value = pending
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[4, 0, 0]], "via": None}], "guarded": True, "mission": 8})
        def cancel(inbox, *_):
            inbox.put({"command": "cancel"})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 7), cancel])
        self.transit_action.send_goal_async.assert_not_called()
        self.assertEqual(events[-1]["event"], "cancelled")
        handle = Mock(accepted=True)
        pending.set_result(handle)
        handle.cancel_goal_async.assert_called_once()

    def test_midpoint_recovers_a_timed_out_direct_search_without_an_h2_stop(self):
        def mission(inbox, *_):
            original = self.planner_action.send_goal_async.side_effect
            def plan(goal):
                if len(goal.goals) > 1:
                    return original(goal)
                result = Future()
                result.set_result(types.SimpleNamespace(status=6, result=types.SimpleNamespace(
                    error_code=307, error_msg="bounded direct search timed out")))
                handle = Mock(accepted=True)
                handle.get_result_async.return_value = result
                response = Future()
                response.set_result(handle)
                return response
            self.planner_action.send_goal_async.side_effect = plan
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[40, 0, 0]], "via": [10, 10, 0]}],
                "guarded": True, "mission": 8})
        def ready(inbox, *_):
            inbox.put({"command": "command_ready", "mission": 8, "index": 0})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 16),
            ready, self.result(4), *([lambda *_: None] * 4)])
        selected = next(event for event in events if event["event"] == "route_selected")
        self.assertEqual(selected["route"], "midpoint")
        self.assertFalse(selected["via"])
        self.assertEqual(selected["distance"], 40)
        self.assertEqual(self.planner_action.send_goal_async.call_count, 2)
        self.transit_action.send_goal_async.assert_called_once()
        path = self.transit_action.send_goal_async.call_args.args[0].path
        self.assertEqual([p.pose.position.x for p in path.poses], [0, 20, 40])
        self.assertTrue(any(event["event"] == "log" and "307" in event["message"]
                            for event in events))
        self.assertEqual(events[-1]["event"], "complete")

    def test_infeasible_direct_path_can_select_a_continuous_h2_path(self):
        def mission(inbox, *_):
            ordinary = self.planner_action.send_goal_async.side_effect
            def plan(goal):
                future = ordinary(goal)
                if len(goal.goals) == 1:
                    result = future.result().get_result_async().result()
                    result.status, result.result.error_code = 6, 208
                return future
            self.planner_action.send_goal_async.side_effect = plan
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[4, 0, 0]], "via": [0, 4, 0]}],
                "guarded": True, "mission": 8})
        def ready(inbox, *_):
            inbox.put({"command": "command_ready", "mission": 8, "index": 0})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 14),
            ready, self.result(4), *([lambda *_: None] * 4)])
        self.assertTrue(next(event for event in events if event["event"] == "route_selected")["via"])
        self.assertEqual(len(self.transit_action.send_goal_async.call_args.args[0].path.poses), 3)
        self.transit_action.send_goal_async.assert_called_once()
        self.assertTrue(any(event["event"] == "log" and "208" in event["message"] for event in events))

    def test_all_rejected_routes_fail_explicitly_without_authorizing_motion(self):
        def mission(inbox, *_):
            rejected = Future()
            rejected.set_result(types.SimpleNamespace(accepted=False))
            self.planner_action.send_goal_async.side_effect = None
            self.planner_action.send_goal_async.return_value = rejected
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[4, 0, 0]], "via": None}],
                "guarded": True, "mission": 8})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 10)])
        self.transit_action.send_goal_async.assert_not_called()
        self.assertFalse(any(event["event"] == "command_request" for event in events))
        self.assertIn("No feasible Nav2 transit route", events[-1]["message"])

    def test_already_at_staging_does_not_create_a_loop_or_send_a_zero_length_path(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[0, 0, 0]], "via": [0, 10, 0]}],
                "guarded": True, "mission": 8})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 12)])
        self.planner_action.send_goal_async.assert_not_called()
        self.transit_action.send_goal_async.assert_not_called()
        self.assertEqual(events[-1]["event"], "complete")

    def test_movement_during_route_search_invalidates_the_selected_path(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[4, 0, 0]], "via": None}],
                "guarded": True, "mission": 8})
        def drift(*_):
            self.odom_pose = [0.2, 0, 0]
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 3), drift, *([lambda *_: None] * 10)])
        self.transit_action.send_goal_async.assert_not_called()
        self.assertIn("moved during", events[-1]["message"])

    def test_route_timeout_cancels_the_pending_planner_without_moving(self):
        pending = Future()
        def mission(inbox, *_):
            self.planner_action.send_goal_async.side_effect = None
            self.planner_action.send_goal_async.return_value = pending
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[4, 0, 0]], "via": None}],
                "guarded": True, "mission": 8})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 80)])
        self.assertTrue(any(event["event"] == "error" and "timed out" in event["message"]
                            for event in events))
        self.transit_action.send_goal_async.assert_not_called()
        handle = Mock(accepted=True)
        pending.set_result(handle)
        handle.cancel_goal_async.assert_called_once()

    def test_selected_bay_updates_the_following_reverse_goal(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [
                {"transit": [[4, 0, 0], [3, 0, 0]], "via": None},
                {"rear_dock": [2, 0, 0]}], "guarded": True, "mission": 8})
        def ready(index):
            return lambda inbox, *_: inbox.put({"command": "command_ready", "mission": 8, "index": index})
        def arrive(pose):
            def finish(inbox, results, responses):
                self.odom_pose = pose
                self.result(4)(inbox, results, responses)
            return finish
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 12),
            ready(0), arrive([3, 0, 0]), *([lambda *_: None] * 5),
            ready(1), arrive([1, 0, 0]), *([lambda *_: None] * 5)])
        goal = self.dock_action.send_goal_async.call_args.args[0]
        self.assertEqual(goal.path.poses[-1].pose.position.x, 1)
        self.assertTrue(next(event for event in events if event["event"] == "docked")["rear"])
        self.assertEqual(events[-1]["event"], "complete")

    def test_precision_outside_alignment_tolerance_cannot_succeed(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"dock": [1, 0, 0]}],
                       "guarded": True, "mission": 8})
        def ready(inbox, *_):
            self.odom_pose = [1, 0.1, 0]
            inbox.put({"command": "command_ready", "mission": 8, "index": 0})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 3),
            ready, self.result(4), *([lambda *_: None] * 4)])
        self.assertNotIn("complete", [event["event"] for event in events])
        self.assertIn("alignment", events[-1]["message"])

    def test_precision_cancel_while_waiting_for_guard_cannot_start_action(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"dock": [0, 0, 0]}],
                       "guarded": True, "mission": 8})
        def cancel(inbox, *_):
            inbox.put({"command": "cancel"})
            inbox.put({"command": "command_ready", "mission": 8, "index": 0})
        events, _, _ = self.run_client([
            lambda *_: None, mission, *([lambda *_: None] * 3), cancel])
        self.dock_action.send_goal_async.assert_not_called()
        self.assertEqual(events[-1]["event"], "cancelled")

    def test_precision_lifecycle_timeout_stops_mission_availability(self):
        def block(*_):
            self.dock_lifecycle.call_async.return_value = Future()
        events, _, _ = self.run_client([
            lambda *_: None, self.navigate, block, *([lambda *_: None] * 30)])
        self.assertTrue(any(event["event"] == "unavailable" and "Docking" in event["message"]
                            for event in events))

    def test_precision_without_clearance_handshake_is_rejected(self):
        def mission(inbox, *_):
            inbox.put({"command": "navigate", "goals": [{"dock": [0, 0, 0]}], "mission": 8})
        events, _, _ = self.run_client([lambda *_: None, mission])
        self.dock_action.send_goal_async.assert_not_called()
        self.assertIn("clearance guard", events[-1]["message"])
