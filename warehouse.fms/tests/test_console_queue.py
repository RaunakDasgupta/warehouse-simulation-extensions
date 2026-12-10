import sys
from concurrent.futures import Future
from pathlib import Path
from queue import Queue
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest
from pxr import Usd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ext = SimpleNamespace(IExt=object)
with patch.dict(sys.modules, {"omni": SimpleNamespace(ext=ext), "omni.ext": ext, "carb": SimpleNamespace()}):
    import warehouse_fms.extension as console
    from warehouse_fms import fleet_scheduler as sch
    from warehouse_fms import route_network as rn
    from warehouse_fms.fleet_operations import FleetOperations


class Inline:
    def submit(self, fn, *args):
        future = Future()
        try:
            future.set_result(fn(*args))
        except Exception as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_):
        pass


class Conflict(RuntimeError):
    pass


Conflict.__name__ = "ConflictError"


class Wms:
    def __init__(self, reserve_error=None):
        self.calls, self.reserve_error, self.departure_error, self.mission_error = [], reserve_error, None, None

    def update_mission(self, mission_id, payload):
        self.calls.append(("mission", mission_id, payload["status"]))
        if self.mission_error:
            raise self.mission_error

    def slot_reserve(self, port, load, vehicle, epoch):
        self.calls.append(("reserve", port, load, vehicle, epoch))
        if self.reserve_error:
            raise self.reserve_error

    def slot_departure(self, port, load, vehicle, epoch):
        self.calls.append(("departure", port, load, vehicle, epoch))
        if self.departure_error:
            raise self.departure_error

    def slot_placement(self, port, load, vehicle, epoch):
        self.calls.append(("placement", port, load, vehicle, epoch))


class Worker:
    def __init__(self):
        self.sent, self.events = [], Queue()

    def send(self, command, **values):
        self.sent.append((command, values))

    def close(self):
        pass


PLAN = {"route": "/World/Fleet/Missions/RetailToPacking", "role": "carton",
        "vehicles": [{"vehicle_id": "AMR_01", "dispatch_ready": True, "namespace": "/amr_01"},
                     {"vehicle_id": "AMR_02", "dispatch_ready": True, "namespace": "/amr_02"}],
        "goals": [{"port": "/World/Fleet/Ports/AUTOSTORE_OUT", "position": (10.0, 0.0, 0.0)},
                  {"port": "/World/Fleet/Ports/PACKING_IN", "position": (30.0, 0.0, 0.0)}]}


@pytest.fixture
def console_ext(monkeypatch):
    forklift = ModuleType("forklift_nav2")
    control = ModuleType("forklift_nav2.fleet_control")
    control.commissioned_fleet_ids = lambda stage: {"AMR_01", "AMR_02"}
    monkeypatch.setitem(sys.modules, "forklift_nav2", forklift)
    monkeypatch.setitem(sys.modules, "forklift_nav2.fleet_control", control)
    worker = Worker()
    view = console.WarehouseFmsExtension()
    view.ops = FleetOperations(lambda _: worker)
    view.worker = worker
    view.executor, view.wms = Inline(), Wms()
    view.stage = Usd.Stage.CreateInMemory()
    view.carrying, view.slot_context, view.remote_data, view.cooldown = {}, None, {}, {}
    view.pack_started, view.missions, view.mission_sent, view.mission_future, view.mission_key = {}, {}, set(), None, None
    view.auto_busy, view.auto_at, view.auto_note = None, 0.0, ""
    view.demo_run = None
    view.mission_stage = None
    view.timeline = SimpleNamespace(is_playing=lambda: True)
    view.status = SimpleNamespace(text="")
    view.load = SimpleNamespace(model=SimpleNamespace(as_string="LOAD_1"))
    view.priority = SimpleNamespace(model=SimpleNamespace(as_int=5))
    view.zones, view.network, view.revision = (), None, None
    view.run_state = {"state": "running", "epoch": 3}
    view.policy = sch.Policy()
    view.queue, view.queue_notes, view.blocked_until, view.reserving = [], {}, {}, None
    view.slot_future, view.assign_at, view.selected = None, 0.0, None
    view._api_url = lambda: "http://api"
    view._route_id = lambda: "RetailToPacking"
    view._plan = lambda route: dict(PLAN, route="/World/Fleet/Missions/" + route)
    view._select = lambda vehicle, pin=True: setattr(view, "selected", vehicle)
    view.pinned, view.stack_seen = None, {}
    view.blocked_since, view.free_space = {}, None
    view.worker_at = 0.0
    view.vehicle_ids = ["AMR_01", "AMR_02"]
    view._vehicle_records = lambda: [{"id": v, "role": "carton", "approved": True, "battery": b}
                                     for v, b in (("AMR_01", 80.0), ("AMR_02", 20.0))]
    monkeypatch.setattr(console, "live_field", lambda stage: {"AMR_01": ((10.0, 0.0), 0.8), "AMR_02": ((12.0, 0.0), 0.8)})
    monkeypatch.setattr(console, "traffic_zones", lambda stage: ())
    return view


def run_assign(view, now=10.0):
    view._assign(now)  # starts the reservation
    view._assign(now + 0.1)  # collects it


def test_a_dispatch_is_queued_with_its_priority_and_a_duplicate_load_is_refused(console_ext):
    view = console_ext
    view.priority.model.as_int = 7
    view._dispatch()
    assert [(r.load, r.priority, r.source, r.destination) for r in view.queue] == [("LOAD_1", 7.0, "AUTOSTORE_OUT", "PACKING_IN")]
    with pytest.raises(ValueError, match="already queued"):
        view._dispatch()


def test_workers_start_one_by_one_when_a_stack_is_active_and_close_when_it_goes(console_ext):
    view = console_ext
    spawned = []
    view.ops.spawn = lambda vehicle: spawned.append(vehicle) or Worker()
    status = {"AMR_01": "running", "AMR_02": "running"}
    view._stack_status = lambda: status
    view._manage_workers(10.0)
    assert spawned == ["AMR_01"]  # one per call, a few seconds apart
    view._manage_workers(11.0)
    assert spawned == ["AMR_01"]
    view._manage_workers(10.0 + console.WORKER_STAGGER_SECONDS)
    assert spawned == ["AMR_01", "AMR_02"]
    status["AMR_01"] = "failed: Nav2 exited"
    view._manage_workers(30.0)
    assert sorted(view.ops.workers) == ["AMR_02"]
    status.clear()  # stacks that are not managed here: nothing is started or closed
    view._manage_workers(60.0)
    assert sorted(view.ops.workers) == ["AMR_02"] and spawned == ["AMR_01", "AMR_02"]


def test_an_idle_vehicle_blocking_a_waiting_path_steps_aside_once(console_ext):
    view = console_ext
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    view._free_space_map = lambda: (lambda x, y, radius: True)
    field = console.live_field(view.stage)
    job = view.ops.start("AMR_01", "LOAD_1", PLAN, field)
    job.state, job.detail = "Waiting", "Waiting for AMR_02 to clear the path"
    job.points = [[float(x), 0.0] for x in range(10, 31)]
    view._yield_idle(100.0, field)
    assert "AMR_02" not in view.ops.jobs  # not blocked for long enough yet
    view._yield_idle(100.0 + console.YIELD_AFTER_SECONDS, field)
    step = view.ops.jobs["AMR_02"]
    assert step.load == "YIELD_AMR_02" and len(step.plan["goals"]) == 1 and "AMR_02 steps aside" in view.auto_note
    x, y = step.plan["goals"][0]["position"][:2]
    assert min(((x - px) ** 2 + (y - py) ** 2) ** 0.5 for px, py in job.points) > 0.8 + 0.8
    assert view.worker.sent[-1][0] == "plan" and len(view.worker.sent[-1][1]["goals"]) == 1
    sent = len(view.worker.sent)
    view._yield_idle(200.0, field)  # one step-aside at a time, and a cooldown after it
    assert len(view.worker.sent) == sent and not view._handoffs(200.0)


def test_a_vehicle_that_is_itself_moving_is_not_asked_to_step_aside(console_ext):
    view = console_ext
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    view._free_space_map = lambda: (lambda x, y, radius: True)
    field = console.live_field(view.stage)
    first = view.ops.start("AMR_01", "LOAD_1", PLAN, field)
    first.state, first.detail, first.points = "Waiting", "Waiting for AMR_02 to clear the path", [[10.0, 0.0], [30.0, 0.0]]
    view.ops.jobs["AMR_02"] = SimpleNamespace(vehicle="AMR_02", load="LOAD_2", worker=object(), state="Moving", detail="", points=None, radius=0.8)
    view._yield_idle(100.0, field)
    view._yield_idle(200.0, field)
    assert view.ops.jobs["AMR_02"].load == "LOAD_2" and len(view.worker.sent) == 1


def test_the_destination_is_reserved_before_the_vehicle_starts_and_only_an_eligible_vehicle_is_chosen(console_ext):
    view = console_ext
    view._dispatch()
    run_assign(view)
    assert view.wms.calls == [("reserve", "PACKING_IN", "LOAD_1", "AMR_01", 3)]  # AMR_02's battery is too low
    assert view.queue == [] and view.worker.sent[0][0] == "plan" and "routes" not in view.worker.sent[0][1]
    assert "free Nav2 planning" in view.status.text and view.ops.jobs["AMR_01"].load == "LOAD_1"


def test_an_occupied_destination_keeps_the_request_queued_and_retries_later(console_ext):
    view = console_ext
    view.wms = Wms(reserve_error=Conflict("PACKING_IN is held for CARTON_9."))
    view._dispatch()
    run_assign(view, 10.0)
    request = view.queue[0]
    assert not view.worker.sent and "held for CARTON_9" in view.queue_notes[request.id]
    assert view.blocked_until[request.id] == pytest.approx(15.1)
    view._assign(12.0)  # still blocked: nothing is attempted
    assert len(view.wms.calls) == 1
    view.wms = Wms()
    run_assign(view, 16.0)
    assert not view.queue and view.worker.sent


def test_a_load_that_is_not_in_the_ledger_is_dispatched_without_a_reservation(console_ext):
    view = console_ext
    view.wms = Wms(reserve_error=RuntimeError("WMS POST /simulation/slots/PACKING_IN/reserve: HTTP 404"))
    view._dispatch()
    run_assign(view)
    assert view.worker.sent and "not in the load ledger" in view.status.text


def test_the_scheduler_decides_which_waiting_request_goes_first(console_ext):
    view = console_ext
    view.priority.model.as_int = 1
    view.load.model.as_string = "LOW"
    view._dispatch()
    view.priority.model.as_int = 9
    view.load.model.as_string = "HIGH"
    view._dispatch()
    run_assign(view)
    assert view.wms.calls[0][2] == "HIGH"  # one eligible vehicle, so only the higher priority is served now
    assert [r.load for r in view.queue] == ["LOW"] and "assigned to a higher-priority request" in view.queue_notes[view.queue[0].id]


def test_handoffs_are_posted_to_the_slot_ledger_with_the_run_epoch(console_ext):
    view = console_ext
    view._dispatch()
    run_assign(view)
    job = view.ops.jobs["AMR_01"]
    job.index, job.state = 1, "Waiting"
    view.selected = "AMR_01"
    view._release()
    view._poll_slot()
    assert view.wms.calls[-1] == ("departure", "AUTOSTORE_OUT", "LOAD_1", "AMR_01", 3) and "Departure of LOAD_1" in view.status.text
    with pytest.raises(ValueError, match="not reached"):
        view._placed()
    job.state = "At destination"
    view._placed()
    view._poll_slot()
    assert view.wms.calls[-1] == ("placement", "PACKING_IN", "LOAD_1", "AMR_01", 3)


def test_the_run_serves_a_load_that_waits_at_its_source_by_itself(console_ext):
    view = console_ext
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    view.remote_data = {"loads": [{"id": "LOAD_1", "orderId": "ORD_1001", "state": "placed", "location": "AUTOSTORE_OUT"}], "slots": [], "transports": []}
    view._auto(10.0)
    assert view.queue == []  # the ledger has no load in the slot yet
    view.remote_data["slots"] = [{"port": "AUTOSTORE_OUT", "state": "occupied", "loadId": "LOAD_1"}]
    view._auto(10.0)
    assert view.queue == [] and view.auto_note == ""  # LOAD_1 is not a CARTON_/PALLET_ code: the automatic operation leaves it to the operator
    view.remote_data["loads"][0]["id"] = view.remote_data["slots"][0]["loadId"] = "CARTON_1001"
    view._auto(12.0)
    assert [(r.load, r.route) for r in view.queue] == [("CARTON_1001", "RetailToPacking")]
    view.run_state = {"state": "paused", "epoch": 3}  # a paused run hands out no work
    view.queue.clear()
    view._auto(14.0)
    assert view.queue == []


def test_pickup_and_placement_need_no_operator_but_check_the_load_and_ride_with_the_vehicle(console_ext):
    view = console_ext
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    view._dispatch()
    run_assign(view)
    job = view.ops.jobs["AMR_01"]
    job.index, job.state = 1, "Waiting"
    view.remote_data = {"slots": [{"port": "AUTOSTORE_OUT", "state": "empty"}], "loads": [], "transports": []}
    view._handoffs(10.0)
    assert not job.released and view.wms.calls[-1][0] == "reserve"  # the ledger does not show LOAD_1 in the source slot: no pickup
    view.remote_data["slots"] = [{"port": "AUTOSTORE_OUT", "state": "occupied", "loadId": "LOAD_1"}]
    view._handoffs(11.0)
    view._poll_slot()
    assert job.released and view.carrying == {"LOAD_1": "AMR_01"} and view.wms.calls[-1] == ("departure", "AUTOSTORE_OUT", "LOAD_1", "AMR_01", 3)
    job.state = "At destination"
    view._handoffs(30.0)
    view._poll_slot()
    assert view.wms.calls[-1] == ("placement", "PACKING_IN", "LOAD_1", "AMR_01", 3) and view.carrying == {}


def test_the_emulated_packing_step_moves_the_carton_between_slots_with_the_packing_name(console_ext):
    view = console_ext
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    view.remote_data = {"loads": [{"id": "CARTON_1001", "orderId": "ORD_1001", "state": "placed", "location": "PACKING_IN"}],
                        "slots": [{"port": "PACKING_IN", "state": "occupied", "loadId": "CARTON_1001"}], "transports": []}
    view._auto(10.0)
    assert view.pack_started == {"CARTON_1001": 10.0}
    view._auto(12.0)
    assert view.wms.calls == []
    view._auto(17.0)
    view._auto(18.5)
    assert [c[:3] for c in view.wms.calls] == [("reserve", "PACKING_OUT", "CARTON_1001"), ("departure", "PACKING_IN", "CARTON_1001"), ("placement", "PACKING_OUT", "CARTON_1001")]
    assert {c[3] for c in view.wms.calls} == {"PACKING"} and view.pack_started == {}


def test_a_run_with_no_work_gets_demo_orders_once_and_a_run_with_work_is_left_alone(console_ext):
    view = console_ext
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    seeded = []
    view.run_state = {"state": "running", "epoch": 3, "runId": "RUN_1"}
    view.wms.seed_demo = lambda *counts: seeded.append(counts) or {"orders": ["ORD_1001"], "skipped": []}
    view.remote_data = {"loads": [], "slots": [], "transports": []}
    view._auto(10.0)
    view._auto(12.0)  # the seed step finishes; the ledger is read again before anything is planned
    view.remote_data = {"loads": [], "slots": [], "transports": []}
    view._auto(14.0)
    assert len(seeded) == 1  # once per run
    view.run_state = {"state": "running", "epoch": 3, "runId": "RUN_2"}
    view.remote_data = {"loads": [{"id": "CARTON_1", "orderId": "ORD_1", "state": "planned"}], "slots": [], "transports": []}
    view._auto(30.0)
    assert len(seeded) == 1  # the storefront already has work for this run


def test_a_replenishment_pallet_is_made_in_the_scene_before_its_run_is_queued(console_ext):
    view = console_ext
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    view.demo_run = view.run_state.get("runId")
    made = []
    simulator = SimpleNamespace(spawn_scene_object=lambda port, code: made.append((port, code)) or len(made) > 1)
    view._simulator = staticmethod(lambda: simulator)
    view.remote_data = {"loads": [], "slots": [], "transports": [{"id": "RPL_0001", "kind": "replenishment", "state": "requested", "source": "INBOUND_OUT"}]}
    view._plan = lambda route: dict(PLAN, route="/World/Fleet/Missions/" + route, role="carton")
    view._auto(10.0)
    assert made == [("INBOUND_OUT", "RPL_0001")] and view.queue == [] and "waits" in view.auto_note
    view._auto(14.0)  # the spot is free now
    assert [r.load for r in view.queue] == ["RPL_0001"]


def test_the_active_revision_supplies_zones_and_authored_routes_and_is_not_swapped_under_a_job(console_ext):
    view = console_ext
    nodes = [{"id": "AUTOSTORE_OUT", "kind": "port", "x": 10.0, "y": 0.0, "port": "AUTOSTORE_OUT"},
             {"id": "PACKING_IN", "kind": "port", "x": 30.0, "y": 0.0, "port": "PACKING_IN"}]
    edge = {"id": "E1", "a": "AUTOSTORE_OUT", "b": "PACKING_IN", "points": [[10.0, 0.0], [30.0, 0.0]]}
    revision = {"number": 4, "networkHash": "h" * 64, "nodes": 2, "edges": 1,
                "network": {"nodes": nodes, "edges": [edge], "resources": [
                    {"name": "J1", "kind": "junction", "bounds": [18.0, -3.0, 24.0, 3.0]}]}}
    view._adopt_revision(revision)
    assert view.revision["number"] == 4 and [z.name for z in view.zones] == ["J1"]
    view._dispatch()
    run_assign(view)
    routes = view.worker.sent[0][1]["routes"]
    assert routes[1][0] == [10.0, 0.0] and routes[1][-1] == [30.0, 0.0] and "revision 4" in view.status.text
    newer = dict(revision, number=5, networkHash="g" * 64)
    view._adopt_revision(newer)  # a job is running: keep revision 4 until the fleet is idle
    assert view.revision["number"] == 4
    view.ops.jobs["AMR_01"].worker = None
    view._adopt_revision(newer)
    assert view.revision["number"] == 5
    view._adopt_revision(None)
    assert view.network is None and view.revision is None


def test_the_newest_validated_draft_is_activated_with_the_fleets_real_clearance(console_ext):
    view = console_ext
    view.wms.activations = []
    view.wms.activate_route = lambda number, held, jobs: (view.wms.activations.append((number, held, jobs)), {"number": number})[1]
    view.route_drafts = []
    with pytest.raises(ValueError, match="No validated draft"):
        view._activate_draft()
    view.route_drafts = [{"number": 6, "status": "draft"}, {"number": 5, "status": "draft"}]
    view.ops.traffic.grants = {"AMR_01": ({(0, 0)}, {"J2", "J1"})}
    view.ops.jobs["AMR_01"] = SimpleNamespace(worker=object(), vehicle="AMR_01")
    view._activate_draft()
    view._poll_slot()
    assert view.wms.activations == [(6, ["J1", "J2"], 1)] and "Revision 6 is now active" in view.status.text
    assert view.remote_at == 0.0  # read the new active revision at once


def test_a_refused_activation_says_why(console_ext):
    view = console_ext

    def refuse(number, held, jobs):
        raise Conflict("Activation waits for the traffic to clear: traffic still holds J1.")

    view.wms.activate_route = refuse
    view.route_drafts = [{"number": 2, "status": "draft"}]
    view._activate_draft()
    view._poll_slot()
    assert "traffic still holds J1" in view.status.text and view.route_drafts


def at_source(view):
    view.usd = SimpleNamespace(get_stage=lambda: view.stage)
    view._dispatch()
    run_assign(view)
    job = view.ops.jobs["AMR_01"]
    job.index, job.state = 1, "Waiting"
    view.remote_data = {"slots": [{"port": "AUTOSTORE_OUT", "state": "occupied", "loadId": "LOAD_1"}], "loads": [], "transports": []}
    return job


def test_placement_is_posted_once_after_the_worker_sends_arrived_done_and_idle_in_one_poll(console_ext):
    view = console_ext
    job = at_source(view)
    view._handoffs(10.0)
    view._poll_slot()
    job.state = "Moving"
    for event in ({"event": "arrived", "index": 1}, {"event": "done"}, {"event": "idle", "code": 0}):  # the real order, one poll
        view.worker.events.put(event)
    view.ops.poll({"AMR_01": ((30.0, 0.0), 0.8)}, ())
    assert job.state == "Delivered to approach" and job not in view.ops.active
    view._handoffs(30.0)
    view._poll_slot()
    view._handoffs(40.0)
    view._poll_slot()
    assert [c[:2] for c in view.wms.calls].count(("placement", "PACKING_IN")) == 1 and job.placed and view.carrying == {}


def test_a_refused_departure_keeps_the_vehicle_at_the_source_and_is_retried_after_the_cooldown(console_ext, monkeypatch):
    view = console_ext
    monkeypatch.setattr(console.time, "monotonic", lambda: 10.0)  # _tick passes time.monotonic() as now
    job = at_source(view)
    view.wms.departure_error = Conflict("slot busy")
    view._handoffs(10.0)
    view._poll_slot()
    assert not job.released and view.carrying == {} and "Refused" in view.status.text
    view._handoffs(10.5)
    assert view.slot_future is None  # still cooling down
    view.wms.departure_error = None
    view._handoffs(10.0 + console.RETRY_SECONDS + 1)
    view._poll_slot()
    assert job.released and view.carrying == {"LOAD_1": "AMR_01"}
    assert [c[0] for c in view.wms.calls].count("departure") == 2


def test_a_failed_mission_update_is_sent_again_after_the_cooldown(console_ext):
    view = console_ext
    job = at_source(view)
    view.remote_data["loads"] = [{"id": "LOAD_1", "orderId": "ORD_1001"}]
    view.missions = {"ORD_1001": {"missionId": 7}}
    view.wms.mission_error = RuntimeError("HTTP 503")
    view._mission_progress(10.0)  # sends nav2_arrived (index 1 reached), fails
    view._mission_progress(10.5)  # collects the failure
    assert "mission update failed" in view.auto_note and (job.load, "nav2_arrived") not in view.mission_sent
    view.wms.mission_error = None
    view._mission_progress(10.0 + console.RETRY_SECONDS + 1)
    assert [c for c in view.wms.calls if c[0] == "mission"] == [("mission", 7, "nav2_arrived")] * 2


def test_a_second_handoff_is_refused_while_a_ledger_call_is_in_flight(console_ext):
    view = console_ext
    job = at_source(view)
    view.slot_future = Future()  # not done
    view.selected = "AMR_01"
    with pytest.raises(ValueError, match="in progress"):
        view._release()
    assert not job.released and view.slot_context is None
