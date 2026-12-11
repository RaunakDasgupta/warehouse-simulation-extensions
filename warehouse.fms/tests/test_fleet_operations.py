import sys
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ext = SimpleNamespace(IExt=object)
with patch.dict(sys.modules, {"omni": SimpleNamespace(ext=ext), "omni.ext": ext, "carb": SimpleNamespace()}):
    from warehouse_fms.fleet_operations import FleetOperations


class Worker:
    def __init__(self):
        self.sent, self.events = [], Queue()

    def send(self, command, **values):
        self.sent.append((command, values))

    def close(self):
        pass


def scenario():
    worker = Worker()
    ops = FleetOperations(lambda _: worker)
    field = {"AMR_01": ((0, 0), .65)}
    plan = {"vehicles": [dict(vehicle_id="AMR_01", dispatch_ready=True, namespace="/amr_01")],
            "goals": [dict(position=(2, 0, 0)), dict(position=(5, 0, 0))], "route": "/RetailToPacking"}
    return ops, worker, field, plan


def test_fms_grants_only_approved_path_and_requires_source_release_before_second_movement():
    ops, worker, field, plan = scenario()
    job = ops.start("AMR_01", "C-1", plan, field)
    def event(**data):
        worker.events.put(data)
        ops.poll(field, ())
    event(event="path", index=0, points=[[0, 0], [2, 0]])
    assert [cmd for cmd, _ in worker.sent] == ["plan", "grant"]
    field["AMR_01"] = ((2, 0), .65)
    event(event="arrived", index=0)
    event(event="path", index=1, points=[[2, 0], [5, 0]])
    assert len(worker.sent) == 2
    ops.release_source("AMR_01")
    ops.poll(field, ())
    assert worker.sent[-1][0] == "grant"
    field["AMR_01"] = ((5, 0), .65)
    event(event="arrived", index=1)
    event(event="done")
    event(event="exit", code=0)
    assert job.state == "Delivered to approach" and not ops.active


def test_a_one_goal_job_ends_at_its_only_goal():
    ops, worker, field, plan = scenario()
    plan["goals"] = plan["goals"][:1]
    job = ops.start("AMR_01", "YIELD_AMR_01", plan, field)
    worker.events.put(dict(event="path", index=0, points=[[0, 0], [2, 0]]))
    ops.poll(field, ())
    field["AMR_01"] = ((2, 0), .65)
    for data in (dict(event="arrived", index=0), dict(event="done"), dict(event="exit", code=0)):
        worker.events.put(data)
        ops.poll(field, ())
    assert job.state == "Delivered to approach" and not ops.active and not ops.traffic.grants


def test_one_worker_serves_job_after_job_and_is_kept_between_them():
    spawned, worker = [], Worker()
    closed = []
    worker.close = lambda: closed.append(True)
    ops = FleetOperations(lambda vehicle: spawned.append(vehicle) or worker)
    field = {"AMR_01": ((0, 0), .65)}
    plan = {"vehicles": [dict(vehicle_id="AMR_01", dispatch_ready=True, namespace="/amr_01")],
            "goals": [dict(position=(2, 0, 0))], "route": "/Yield"}
    job = ops.start("AMR_01", "C-1", plan, field)
    for data in (dict(event="ready"), dict(event="path", index=0, points=[[0, 0], [2, 0]])):
        worker.events.put(data)
        ops.poll(field, ())
    field["AMR_01"] = ((2, 0), .65)
    for data in (dict(event="arrived", index=0), dict(event="done"), dict(event="idle", code=0)):
        worker.events.put(data)
        ops.poll(field, ())
    assert job.state == "Delivered to approach" and not ops.active
    assert ops.workers == {"AMR_01": worker} and not closed
    ops.start("AMR_01", "C-2", plan, field)
    assert spawned == ["AMR_01"]  # no second process
    assert [cmd for cmd, _ in worker.sent].count("plan") == 2


def test_idle_workers_are_warmed_dropped_when_they_die_and_closed_on_request():
    spawned, workers = [], {}

    def spawn(vehicle):
        spawned.append(vehicle)
        workers[vehicle] = Worker()
        workers[vehicle].closed = False
        workers[vehicle].close = lambda v=vehicle: setattr(workers[v], "closed", True)
        return workers[vehicle]
    ops = FleetOperations(spawn)
    ops.warm("AMR_01")
    ops.warm("AMR_01")
    ops.warm("AGV_01")
    assert spawned == ["AMR_01", "AGV_01"]
    workers["AGV_01"].events.put(dict(event="ready"))
    workers["AMR_01"].events.put(dict(event="exit", code=3))
    ops.poll({}, ())
    assert sorted(ops.workers) == ["AGV_01"] and workers["AMR_01"].closed  # a dead idle worker is forgotten
    ops.close_worker("AGV_01")
    assert not ops.workers and workers["AGV_01"].closed
    ops.warm("AMR_01")
    ops.close_all()
    assert not ops.workers and spawned == ["AMR_01", "AGV_01", "AMR_01"]


def test_a_worker_with_a_job_is_not_closed_as_idle():
    ops, worker, field, plan = scenario()
    ops.start("AMR_01", "C-1", plan, field)
    ops.close_worker("AMR_01")
    assert ops.workers == {"AMR_01": worker}


def test_readiness_and_wrong_namespace_refused_before_worker_start():
    ops, worker, field, plan = scenario()
    for candidate in (dict(dispatch_ready=False, namespace="/amr_01"),
                      dict(dispatch_ready=True, namespace="/other")):
        plan["vehicles"][0].update(candidate)
        with pytest.raises(ValueError):
            ops.start("AMR_01", "C-1", plan, field)
        assert not worker.sent


def test_authored_routes_reach_the_worker_and_free_planning_sends_none():
    ops, worker, field, plan = scenario()
    ops.start("AMR_01", "C-1", plan, field, routes=[[(0.0, 0.0), (2.0, 0.0)], [(2.0, 0.0), (5.0, 0.0)]])
    command, values = worker.sent[0]
    assert command == "plan" and values["routes"] == [[[0.0, 0.0], [2.0, 0.0]], [[2.0, 0.0], [5.0, 0.0]]]
    free_ops, free_worker, free_field, free_plan = scenario()
    free_ops.start("AMR_01", "C-1", free_plan, free_field)
    assert "routes" not in free_worker.sent[0][1]


def test_unexpected_exit_after_grant_holds_corridor_and_blocks_new_work():
    ops, worker, field, plan = scenario()
    job = ops.start("AMR_01", "C-1", plan, field)
    worker.events.put(dict(event="path", index=0, points=[[0, 0], [2, 0]]))
    ops.poll(field, ())
    worker.events.put(dict(event="exit", code=2))
    ops.poll(field, ())
    assert job.state == "Interlocked" and "AMR_01" in ops.traffic.grants
    with pytest.raises(ValueError):
        ops.start("AMR_01", "C-1", plan, field)


def test_blocked_plan_replans_then_requires_a_new_grant_and_monitors_parked_peers():
    ops, worker, field, plan = scenario()
    now = [0]
    ops.clock = lambda: now[0]
    field["AGV_02"] = ((2, 0), .4)
    job = ops.start("AMR_01", "C-1", plan, field)
    path = dict(event="path", index=0, points=[[0, 0], [2, 0]])
    worker.events.put(path)
    ops.poll(field, ())
    assert job.state == "Waiting" and "AGV_02" in job.detail
    now[0] = 11
    ops.poll(field, ())
    assert worker.sent[-1][0] == "replan" and not ops.traffic.grants
    field["AGV_02"] = ((10, 0), .4)
    worker.events.put(path)
    ops.poll(field, ())
    assert job.state == "Moving" and worker.sent[-1][0] == "grant"
    field["AGV_02"] = ((2, 0), .4)
    ops.poll(field, ())
    assert job.state == "Interlocked" and worker.sent[-1][0] == "cancel"


def test_faults_and_ros_warnings_reach_the_logs_tab():
    reported = []
    ops = FleetOperations(lambda _: None, report=lambda source, text, level=None: reported.append((source, text, level)))
    job = SimpleNamespace(vehicle="AMR_01", worker=None, state="Moving", detail="")
    ops.interlock(job, "Nav2 arrival disagrees with the live PhysX chassis position")
    assert reported == [("FMS AMR_01", "Nav2 arrival disagrees with the live PhysX chassis position", "error")]
    job.state = "Planning"
    ops._event(job, {"event": "log", "message": "[WARN] costmap timed out"}, {}, ())
    ops._event(job, {"event": "failed", "message": "planner failed"}, {}, ())
    assert reported[1:] == [("FMS AMR_01", "[WARN] costmap timed out", None), ("FMS AMR_01", "planner failed", "error")]
    assert job.state == "Stopped"
