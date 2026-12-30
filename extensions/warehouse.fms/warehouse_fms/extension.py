"""Kit operator console. ROS action clients run outside Kit, one per active unit."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import dataclasses
import math
from pathlib import Path
import time
import uuid

import carb
import omni.ext

from warehouse_stations.operations.charging import Charger

from . import fleet_console
from . import fleet_scheduler as sch
from . import route_network as rn
from . import auto_dispatch, disruptions, fleet_status, load_carry, route_activation, transfers, wait_graph, yield_spot
from .battery import BatteryBank, Rates
from .fleet_operations import FleetOperations
from .fleet_scene import RouteMap, chassis_floor, chassis_heading, chassis_position, live_field, traffic_zones
from .fleet_traffic import CELL, CREEP_MARGIN, TRACKING_MARGIN, Zone
from .run_results import RunResults
from .station_phase import Phases
from .route_preflight import FLEET, MISSIONS, ROUTES, VEHICLES, VEHICLE_ROLES, preflight_route


TITLE = "Warehouse Fleet Management"
LEGEND = "Blue: two-way lane   Green: one-way / granted   Amber: junction or waiting"
REMOTE_SECONDS = 2.0
ASSIGN_SECONDS = 1.0
AUTO_SECONDS = 1.0
STACK_WARMUP_SECONDS = 3.0  # a stack reports 'running' only once its lifecycle manager says every Nav2 server is active
ROLE_WAIT_SECONDS = 60.0  # after the first stack is up, how long a job waits for the other vehicles of its role to start
WORKER_STAGGER_SECONDS = 3.0  # between starting one vehicle's worker and the next
RETRY_SECONDS = 8.0
YIELD = "YIELD_"  # the load ID of a vehicle stepping aside
TEST = "ROUTETEST_"  # the load ID of an empty guided route test (wireframe R08)
TEST_ROUTES = {"pallet": "BulkToOutbound", "carton": "RetailToPacking", "trolley": "TrolleyToStaging"}  # the mission a test button drives, empty
HOME = "HOME_"  # the load ID of an empty vehicle going back to its holding position (H1 / H2, V8 slides 07 and 08)
CHARGE = "CHARGE_"  # the load ID of an empty vehicle driving to a charger (RB.8)
REST = "#rest"  # the route ID suffix of a job that goes on to its destination after a fault (RB.9)
STUCK_SECONDS = 10.0  # a vehicle with a free path that has stood for so long (simulation time) does not drive
STILL_SECONDS, STILL_METRES = 2.0, 0.05  # a vehicle that moved less than this for so long (simulation time) stands still
CONNECT_NEAR = 1.0  # m: this close to a charging position, with no movement open, a vehicle is docked
SEED_SECONDS = 30.0  # before another pallet is asked for: the last request is in the ledger by then, and an empty store is not asked all the time
HOME_AFTER_SECONDS = 15.0  # simulation seconds without a job before it goes: longer than the packing step, so it can take the next leg
HOME_NEAR = 1.5  # m: this close to its dock node a vehicle is on its holding position (the forklifts stand 0.8 m from theirs)
# what a robot reports when none of its ROS messages come through (fleet_worker's waits, and a command refused for want of a pose)
UNHEARD = ("waiting for fresh map", "waiting for an obstacle scan", "needs localization", "command gate on cmd_vel", "lifecycle service",
           "costmap parameters")
ON_MAP = 0.2  # m from an occupied map cell within which a solid thing counts as part of the building
APPROACH_ROOM = {"pallet": 2.9, "trolley": 2.5, "carton": 1.9}  # m: loaded radius (V8 slide 16) and both margins of a grant
YIELD_AFTER_SECONDS = 8.0  # how long a path must stay blocked by a parked vehicle before that vehicle is asked to step aside
YIELD_COOLDOWN_SECONDS = 60.0
HAND_BACK_HOLD_SECONDS = 15.0  # a handed-back load waits at least this long (W1.15; was 60 s), and until the vehicle it gave way for
# has its grant, at most YIELD_COOLDOWN_SECONDS: sent back sooner, its vehicle stood in the same way again (Mac fleet run e2e-30)


def _spawn(vehicle):
    from forklift_nav2.process import RosProcess

    return RosProcess(Path(__file__).with_name("fleet_worker.py"), [vehicle], messages=True)


def _wms_client(url):
    try:
        from warehouse_wms import service
    except ImportError:  # the WMS extension is not enabled: no route revisions, queue or slot ledger
        return None
    return service.require(url)  # the extensions' own ledger (WAREHOUSE_LEDGER_URL); without it every call says what to set


class WarehouseFmsExtension(omni.ext.IExt):
    def on_startup(self, ext_id):
        import omni.kit.app
        import omni.timeline
        import omni.ui as ui
        import omni.usd

        self.ui = ui
        self.usd = omni.usd.get_context()
        self.timeline = omni.timeline.get_timeline_interface()
        try:
            from warehouse_ui import logs as warehouse_logs  # the Simulator's Logs tab
            self._report = warehouse_logs.report
        except ImportError:
            self._report = None
        self.ops = FleetOperations(_spawn, report=self._report)
        self.ops.detection = self._vehicles_flag("obstacleDetection")
        self.decisions = deque(maxlen=2000)  # recorded, not yet in the ledger
        self.ops.record = self._record
        self.sensed_at, self._raycast = None, None  # the last obstacle scan (simulation time), and the PhysX ray cast it uses
        self.stage = self.map = self.mission_stage = None
        self.clearance = None  # map clearance for pallet legs, built on first use
        self.zones = ()
        self.selected = None
        self.next_update = 0
        self.rows = {}
        self.routes = sorted(ROUTES)
        # route revision, run and queue state; network calls run on the worker thread, never in the Kit update
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="warehouse-fms")
        self.view_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="warehouse-fms-view")  # a hanging shop must not silence the view
        self.wms = _wms_client(self._api_url)
        self.network = self.revision = None
        self.run_state = None
        self.remote_error = None
        self.remote_future, self.remote_at, self.stale = None, 0.0, False
        from forklift_nav2.baseline import values

        self.policy = sch.Policy.from_baseline(values())  # slide 17 thresholds
        self.battery, self.battery_time = BatteryBank(self._battery_rates(values())), None
        self.results, self.phases = RunResults(), Phases()
        self.closures, self.out, self.still, self.disrupted_at = {}, set(), {}, 0.0  # area -> Closure; vehicles out of service; vehicle ->
        # (where, since when it stands there); when the closures were last looked at
        self.chargers, self.charge_since = {}, {}  # dock -> Charger (Stations); vehicle -> since when it needs a charge
        self.queue, self.queue_notes, self.blocked_until = [], {}, {}
        self.route_drafts = []
        self.activation = None  # the route revision waiting for its affected areas to clear (wireframe R07)
        self.activated = None  # (number, gates) of the last revision this FMS switched to through the gates (R08)
        self.route_tests = {}  # test load -> {number, route, vehicle, result}: guided route tests and their outcome (R08)
        self.drives = {}  # role -> {vehicle, load, note, result}: the operator's test buttons, one robot of a type at a time
        self.driven = []  # the robots already tested, the latest last: the next test takes another one
        self.orders_held = False  # the run was started to test robots: no order work until the operator starts it
        self.free_since = {}  # vehicle -> since when (simulation time) nothing but itself keeps it from driving
        self.stack_lanes, self.stacks_checked = {}, None  # AMR -> the corridor its Nav2 was started with; the network they were last compared with
        self.pace_from, self.pace, self.view_at = None, None, 0.0  # (wall, simulation) seconds of the last measurement, its result; see view_status
        self.failures = {}  # vehicle -> why its last job failed, until it drives again
        self.reserving = None  # (request, vehicle, future) while the destination slot is being reserved
        self.slot_future = None
        self.assign_at = 0.0
        self.vehicle_ids = list(VEHICLE_ROLES)
        self.built = self.visible = False
        # automatic operation while a run is running: ledger rows, the one background step in flight, packing clock, carried loads
        self.remote_data = {}
        self.auto_busy, self.auto_at, self.auto_note = None, 0.0, ""
        self.demo_run = None
        self.timers, self.cooldown, self.carrying = {}, {}, {}
        self.last_spawn = {}  # load kind -> the source port its last load was created at (pallets take turns between conveyors)
        self.missions, self.mission_sent, self.mission_future, self.mission_key = {}, set(), None, None
        self.slot_context = None
        self.stack_seen, self.pinned, self.waking = {}, None, {}
        self.blocked_since, self.free_space, self.hand_back_since, self.gave_back = {}, None, {}, {}
        self.homes, self.idle_since = {}, {}  # vehicle -> (x, y, heading) on its holding position; -> sim time it last had a job
        self.worker_at = 0.0
        from warehouse_ui import hub

        hub.register("FMS", self)
        self.update = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
            self._tick, name="warehouse.fms.fleet_console")

    def build_page(self):
        """Draw the FMS tab into the current container. The Simulator window calls this once and tells us when the tab is showing."""
        from . import window

        window.build_page(self, TITLE, LEGEND)
        self.built = True
        self.next_update = 0

    def set_visible(self, visible):
        self.visible = bool(visible)
        self.next_update = 0

    def vehicle_states(self):
        """The Simulator's fleet table (wireframe S00): one line per vehicle. Kit thread: reads the chassis positions from the stage."""
        if self.stage is None:
            return {}
        zones = [{"name": z.name, "bounds": z.bounds} for z in self.zones]
        charging = {c.vehicle: c.state for c in self.chargers.values() if c.in_use}
        jobs = {j.vehicle: j for j in [*self._open_jobs(), *(j for j in self.ops.jobs.values() if j.state == "Interlocked")]}
        states, stacks = {}, self._stack_status()
        for vehicle in VEHICLE_ROLES:
            record = self.stage.GetPrimAtPath(f"{VEHICLES}/{vehicle}")
            xy = chassis_position(record) if record else None
            states[vehicle] = fleet_status.vehicle_state(jobs.get(vehicle), xy, zones, charging.get(vehicle), vehicle in self.charge_since,
                                                         vehicle in self.out, stacks.get(vehicle, ""))
            if states[vehicle] == "Available" and vehicle in self.failures:
                states[vehicle] = f"Its last job stopped: {fleet_status.plain(self.failures[vehicle])}"
        return states

    def view_status(self, now):
        """The Overview's words for the fleet RViz view, which hides the Overview: {line, fine, vehicles}. `now`: wall seconds; the simulation
        runs slower than real time, and a robot that drives at a fifth of its speed looks as if it stood."""
        sim, (before, sim_before) = self.timeline.get_current_time(), self.pace_from or (now, self.timeline.get_current_time())
        if self.pace_from is None or now - before >= 5.0 or sim < sim_before:
            self.pace = (sim - sim_before) / (now - before) if now > before and sim > sim_before else None
            self.pace_from = (now, sim)
        states = self.vehicle_states()
        if not self._running():
            return {"line": "The robots stand still: the simulation is not running. See the Warehouse Simulator tab, Setup > Overview", "fine": False,
                    "vehicles": states}
        held, driving = self.holdup(), sum(j.state == "Moving" for j in self.ops.active)
        line, fine = held or (f"{driving} robot{' is' if driving == 1 else 's are'} driving", True)
        if self.pace is not None and self.pace < 0.7:
            line += f". Isaac runs at {self.pace:.1f}x real time, so everything moves that much slower"
        return {"line": line, "fine": fine, "vehicles": states}

    def holdup(self):
        """Why no robot drives, for the Overview: (one line, whether that is normal); None while one drives or the clock stands."""
        if not self._running():
            return None
        going, now = [j for j in self.ops.active if j.state == "Moving"], self.timeline.get_current_time()
        stuck = [j for j in going if now - max(self.free_since.get(j.vehicle, now), self.still.get(j.vehicle, (None, now))[1]) >= STUCK_SECONDS]
        if any(j not in stuck and self._free(j) for j in going):
            return None
        if self.remote_error:
            return f"The warehouse ledger does not answer: {self.remote_error}", False
        for job in self.ops.jobs.values():
            if job.state == "Interlocked":
                return (f"{job.vehicle} stopped for safety: {fleet_status.plain(job.detail)}. Look at it, then press Inspected: go on below", False)
        for load, (vehicle, port) in self.left_loads().items():
            return f"{load} was on {vehicle} when the last run ended, and {port} is still kept for it. Press Put down there, below: it goes on from that place", False
        stacks = self._stack_status()
        for vehicle, state in stacks.items():
            if state.startswith("failed"):
                return f"{vehicle}: its navigation failed{state.removeprefix('failed')}. Press Stop, then Start simulation, to try again", False
        for vehicle, why in self.failures.items():
            if any(words in why for words in UNHEARD):
                why = "no ROS messages reach it. Is the ROS router running (pixi run zenoh, terminal A)?"
            return f"{vehicle}: {fleet_status.plain(why)}", False
        for job in stuck:
            if self._free(job):
                return f"{job.vehicle} has a free path but does not move: {self._wheels(job.vehicle)}", False
        for job in self.ops.active:
            return f"{job.vehicle}: {job.detail or job.state}", True
        for request in self.queue:
            return f"{request.load}: {self.queue_notes.get(request.id) or 'waiting for a robot'}", True
        for vehicle, state in stacks.items():
            if state == "starting":
                return f"{vehicle}: starting its navigation", True
        if self.orders_held:
            return None
        if not self._auto_on():
            return "Automatic work is switched off under Fleet > Dispatch & traffic", False
        if not self._work_exists():
            return "No order is waiting. Place one in the shop", True
        return self.auto_note or "Preparing the next order", True

    def _visits(self):
        """[(port, vehicle, load, does it stand there?)] for every vehicle with a job: where it goes, or hands its load over."""
        visits = []
        for job in self._open_jobs():
            if self._is_drive(job):
                continue
            placing, picking = self._awaits_placement(job), job.index == 1 and not job.released and job.state != "Moving"
            goal = job.plan["goals"][-1 if placing else 0 if picking else min(job.index, len(job.plan["goals"]) - 1)]
            visits.append((goal["port"].rsplit("/", 1)[-1], job.vehicle, job.load, placing or picking))
        return visits

    def station_operations(self):
        """Stations: port -> (phase, detail, seconds in it), arch slide 98."""
        return self.phases.rows(self.timeline.get_current_time())

    def run_results(self):
        """Run & results: what this run measured, each (measured, slide 16) pair beside the other."""
        from forklift_nav2.baseline import robot_class, values

        slide, robots = values(), []
        for vehicle, robot in sorted(self.results.vehicles.items()):
            of = lambda name: slide[f"motion.{robot_class(VEHICLE_ROLES[vehicle])}.{name}"]
            robots.append((vehicle, round(robot.metres), (robot.top[False], of("speed_unloaded")), (robot.top[True], of("speed_loaded")),
                           (robot.gain, of("acceleration")), self.results.busy(vehicle)))
        return {"run": self.results.run, "seconds": self.results.now - self.results.began, "deliveries": self.results.deliveries(),
                "robots": robots, "test": bool(self._vehicles_flag("testMotion"))}

    def battery_levels(self):
        """vehicle -> percent, for the operator's fleet table."""
        return {v: level for v, level in self.battery.level.items()}

    def charger_rows(self):
        """Setup > Traffic profiles: [(charger, role, state, vehicle, enabled)]."""
        return [(name, c.role, c.state, c.vehicle or "", c.state != "disabled") for name, c in sorted(self.chargers.items())]

    def enable_charger(self, name, on):
        """The operator takes a charger out of use, or back (V8 slide 19: one charger disabled)."""
        self.chargers[name].enable(on, self.timeline.get_current_time())

    def _battery_rates(self, values):
        from forklift_nav2.baseline import robot_class

        scale = carb.settings.get_settings().get_as_float("/exts/warehouse.fms/batteryScale") or 1.0
        return {vehicle: Rates.from_baseline(values, robot_class(role), scale) for vehicle, role in VEHICLE_ROLES.items()}

    def _act(self, action):
        try:
            action()
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, ImportError) as error:
            self.status.text = str(error)
            carb.log_warn(f"[warehouse.fms] {error}")
        self.next_update = 0

    def _select(self, vehicle, pin=True):
        self.selected = vehicle
        if pin:
            self.pinned = vehicle  # a click on a vehicle button restricts new assignments to it; a launch only selects it for display
        self.selection.text = "Assignment: " + (vehicle or "nearest compatible idle robot")
        self.verified.model.set_value(False)
        self.next_update = 0

    def _select_rig(self):
        if not self.selected or not self.stage:
            raise ValueError("Select a fleet robot first")
        record = self.stage.GetPrimAtPath(f"{VEHICLES}/{self.selected}")
        targets = record.GetRelationship("warehouse:robot").GetTargets() if record else []
        if len(targets) != 1:
            raise ValueError("Unresolved vehicle prim")
        self.usd.get_selection().set_selected_prim_paths([str(targets[0])], True)

    def _discover(self):
        self.stage = self.usd.get_stage()
        self.map = None
        fleet = self.stage.GetPrimAtPath(FLEET) if self.stage else None
        if not fleet:
            self.zones = ()
            self.status.text = "Open the Phase 1 fleet scene. No movement is available."
            self.provider.set_bytes_data([35, 35, 35, 255], [1, 1])
            return
        zones = self._zones(self.stage)
        if self.ops.active and zones != self.zones:
            raise ValueError("Traffic zones changed with active movements")
        self.zones = zones
        asset = fleet.GetAttribute("warehouse:map").Get()
        if not asset or not asset.resolvedPath:
            raise ValueError("Fleet occupancy map is missing or unresolved")
        self.map = RouteMap(asset.resolvedPath)
        self.map_path, self.clearance = asset.resolvedPath, None
        self.status.text = "Fleet discovered. Check the selected route for docking or dispatch blockers."

    def _api_url(self):
        return carb.settings.get_settings().get_as_string("/exts/warehouse.wms/apiUrl").rstrip("/")

    def _zones(self, stage):
        """Capacity-one areas for traffic grants: the active route revision's junctions and lanes, else the authored zones."""
        if self.network is not None:
            return tuple(Zone(z["name"], tuple(z["bounds"]), tuple(z["direction"]) if z["direction"] else None)
                         for z in self.network.zones())
        return traffic_zones(stage)

    def _epoch(self):
        run = self.run_state or {}
        return run.get("epoch") if run.get("state") in ("running", "paused") else None

    def _route_id(self):
        return self.routes[self.route.model.get_item_value_model().as_int]

    def _plan(self, route):
        if not self.stage or self.stage != self.usd.get_stage():
            raise ValueError("Refresh the fleet scene")
        return preflight_route(self.stage, route, time_code=self.timeline.get_current_time()
                               * self.stage.GetTimeCodesPerSecond(), map_frame="map")

    def _check(self):
        plan = self._plan(self._route_id())
        self.status.text = "Ports validated. Eligible: " + ", ".join(
            c["vehicle_id"] + (" (dispatch approved)" if c["dispatch_ready"] else " (not approved)") for c in plan["vehicles"])

    def _vehicle_records(self):
        records = []
        for vehicle, role in VEHICLE_ROLES.items():
            record = self.stage.GetPrimAtPath(f"{VEHICLES}/{vehicle}") if self.stage else None
            if not record:
                continue
            battery = record.GetAttribute("warehouse:batteryPercent").Get()
            self.battery.seed(vehicle, battery)  # the authored level is only the starting point
            level = self.battery.level.get(vehicle)
            records.append({"id": vehicle, "role": role, "approved": record.GetAttribute("warehouse:dispatchReady").Get() is True,
                            "battery": level})
        return records

    def _advance_battery(self, field):
        """Use and charge on the simulation clock, never while paused. A level rises only on a confirmed connection (arch slide 31)."""
        now = self.timeline.get_current_time()
        last, self.battery_time = self.battery_time, now
        if last is not None and now < last:  # the timeline went back to zero
            self.battery.restart()
            self.chargers.clear()
            self.charge_since.clear()
            self.still.clear()
            self._start_over()
            self.closures = {name: c for name, c in self.closures.items() if c.kind != "crossing"}
        if last is None or now <= last or not self.timeline.is_playing() or not self.stage:
            return
        charging, loaded = {c.vehicle for c in self.chargers.values() if c.charging}, set(self.carrying.values())
        field = field or live_field(self.stage)  # it is empty while nothing is driving
        self.results.observe((self.run_state or {}).get("runId"), now, {v: xy for v, (xy, _) in field.items()}, loaded,
                             {j.vehicle: (j.load, j.placed) for j in self.ops.jobs.values() if not self._is_drive(j)})
        self.phases.update(now, self.remote_data.get("slots") or [], self._visits(), self.timers)
        for vehicle, (xy, _) in field.items():
            level = self.battery.advance(vehicle, xy, now - last, vehicle in loaded, vehicle in charging)
            if vehicle not in self.still or math.dist(self.still[vehicle][0], xy) > STILL_METRES:
                self.still[vehicle] = xy, now
            job = self.ops.jobs.get(vehicle)
            if level == 0 and job and job.worker and job.state not in ("Interlocked", "Finishing"):
                self.ops.interlock(job, "Battery empty")  # arch slide 31: it stops, and keeps its load and its place

    def _open_jobs(self):
        """Jobs being driven, or delivered but not accepted by the ledger yet: the vehicle holds the only record and the load is not free."""
        ledger = self.wms is not None and self._api_url()
        return [j for j in self.ops.jobs.values() if j.worker or ledger and self._awaits_placement(j) and not self._is_drive(j)]

    def _states(self, field):
        from forklift_nav2.fleet_control import commissioned_fleet_ids

        busy = {j.vehicle for j in self._open_jobs()} | set(self.carrying.values())  # one that still carries a load takes no other job
        busy |= {d["vehicle"] for d in self.drives.values() if d["vehicle"] and not d["load"]}  # picked for a test, its navigation is starting
        faulted = self._faulted()
        charging = {c.vehicle for c in self.chargers.values() if c.in_use}
        return fleet_console.vehicle_states(self._vehicle_records(), commissioned_fleet_ids(self.stage), busy, field, faulted, charging)

    def _faulted(self):
        """Vehicles nobody may send anywhere: a fault not cleared yet, or taken out of service by the operator."""
        return {j.vehicle for j in self.ops.jobs.values() if j.state == "Interlocked"} | self.out

    def _dispatch(self):
        """Check the request now and queue it; the queue gives it a robot by priority, oldest first."""
        self._enqueue(self._route_id(), self.load.model.as_string, float(self.priority.model.as_int))

    def _enqueue(self, route, load, priority):
        plan = self._plan(route)
        if not self.timeline.is_playing():
            raise ValueError("Commission selected drives on a stopped timeline, then play the simulator")
        in_use = {r.load for r in self.queue} | {j.load for j in self.ops.jobs.values() if j.worker}
        error = fleet_console.new_load_error(load, in_use)
        if error:
            raise ValueError(error)
        source, destination = fleet_console.endpoints(plan)
        request = sch.Request(uuid.uuid4().hex[:8], plan["route"].rsplit("/", 1)[-1], plan["role"],
                              float(priority), time.monotonic(), source, destination,
                              load.strip(), tuple(plan["goals"][0]["position"][:2]))
        self.queue.append(request)
        self.assign_at = 0.0
        self.status.text = f"Queued {request.load} ({request.route}, priority {request.priority:g})."

    def _record(self, job, event, **detail):
        """The decision history (TR-24): in the ledger's journey of the load, beside what happened to it."""
        run = getattr(self, "run_state", None) or {}
        self.decisions.append((job.load, "fms_" + event, {"vehicle": job.vehicle, "t": round(self.timeline.get_current_time(), 1),
                                                          "run": run.get("runId"), "routes": (self.revision or {}).get("number"), **detail}))

    def _write_decisions(self):
        # Worker thread. What the ledger does not take now stays for the next time.
        while self.decisions:
            code, event, detail = self.decisions[0]
            try:
                self.wms.note(code, event, **detail)
            except RuntimeError:
                return
            self.decisions.popleft()

    def _remote_call(self):
        # Worker thread: the run (for the epoch), the active route revision and history, and the ledger rows the automatic operation reads.
        data = {"run": self.wms.current_run(), "route": self.wms.active_route(), "history": self.wms.route_history()}
        for name in ("loads", "slots", "transports"):
            try:
                data[name] = getattr(self.wms, name)() or []
            except RuntimeError as error:
                data[name] = []
                data.setdefault("ledger_error", str(error))
        self._write_decisions()
        return data

    def _reread(self):
        """The ledger just changed: read it again at once and plan nothing until those rows arrive. A read already under way is too old."""
        self.remote_future, self.remote_at, self.stale = None, 0.0, True

    def _poll_remote(self, now):
        future = self.remote_future
        if future is not None:
            if not future.done():
                return
            self.remote_future, self.remote_at = None, now
            try:
                data = future.result()
                self.run_state, self.remote_error = data["run"], None
                self.remote_data = {name: data.get(name) or [] for name in ("loads", "slots", "transports")}
                self.stale = False
                self.route_drafts = sorted((h for h in data.get("history") or []
                                            if h["status"] == "draft" and (h.get("validation") or {}).get("passed")),
                                           key=lambda h: -h["number"])
                self._adopt_revision(data["route"])
            except Exception as error:
                self.remote_error = str(error)
        elif self.wms is not None and self._api_url() and now - self.remote_at >= REMOTE_SECONDS:
            self.remote_at = now
            self.remote_future = self.executor.submit(self._remote_call)

    def _adopt_revision(self, revision):
        """Use the active revision, but never swap the network under a running job."""
        number = revision["number"] if revision else None
        if number == (self.revision or {}).get("number") and (revision or {}).get("networkHash") == (self.revision or {}).get("networkHash"):
            return
        if self.ops.active and not (revision and self.activated and self.activated[0] == number):
            return  # not switched through the activation gates here: picked up once the fleet is idle
        self.revision = revision
        self.network = rn.Network.from_dict(revision["network"]) if revision else None
        self.ops.keep_clear = self._approaches()
        self.ops.onward, self.lanes = self._onward if self.network else None, {}
        if self.stage:
            self.zones = self._zones(self.stage)

    def _onward(self, vehicle, places):
        """The lanes from the first place through the others and to the vehicle's own dock: what it still has to drive (stretches.stuck)."""
        role = VEHICLE_ROLES[vehicle]
        nodes = [rn.nearest_node(self.network, xy, HOME_NEAR, role) for xy in places] + [f"DOCK_{vehicle}"]
        result = []
        for start, goal in zip(nodes, nodes[1:]):
            if (role, start, goal) not in self.lanes:
                found = rn.route(self.network, start, goal, role, rn.DEFAULT_MAX_TURN[role]) if start and start != goal else None
                self.lanes[role, start, goal] = tuple(map(tuple, found.points)) if found else None
            if self.lanes[role, start, goal]:
                result.append(self.lanes[role, start, goal])
        return result

    def _approaches(self):
        """The lanes that end at a port or parking place, with the room a vehicle on them needs: nobody waits for a grant there (TR-13)."""
        if self.network is None:
            return []
        ends = {n.id for n in self.network.nodes.values() if n.kind in ("port", "dock")}
        return [(e.points, max(APPROACH_ROOM[role] for role in e.roles)) for e in self.network.edges.values() if {e.a, e.b} & ends and e.roles]

    def _slot_call(self, kind, port, load, vehicle, epoch, transport=False):
        # Worker thread: confirm a handoff in the slot ledger. A replenishment or trolley run has no load row: its delivery is accepted instead.
        if transport:
            if kind == "placement":
                self.wms.accept_transport(load, port)
            else:
                self.wms.transport_departure(load)  # a trolley's orders are committed before it leaves the sorter
            return f"{kind.title()} of {load} confirmed at {port}"
        if kind == "departure":
            self.wms.slot_departure(port, load, vehicle, epoch)
        else:
            self.wms.slot_placement(port, load, vehicle, epoch)
        return f"{kind.title()} of {load} confirmed at {port}"

    def _reserve_destination(self, port, load, vehicle, epoch):
        # Worker thread: the destination slot is reserved for this load and vehicle before the vehicle goes to pick it up.
        try:
            self.wms.slot_reserve(port, load, vehicle, epoch)
            return True, f"{port} reserved for {load}"
        except RuntimeError as error:
            if type(error).__name__ == "ConflictError":
                return False, str(error)
            if "HTTP 404" in str(error) or type(error).__name__ == "LedgerError":  # not in the ledger (storefront 404 or our own ledger)
                return True, f"{load} is not in the load ledger; {port} was not reserved"
            return False, f"slot ledger unavailable: {error}"

    def _pickup_user(self, request, field):
        """The vehicle that is still heading for this request's pickup or standing on it. A second vehicle sent there can be parked on the
        first one's destination, and then neither can ever move."""
        for j in self.ops.active:
            xy, radius = field.get(j.vehicle, (None, 0))
            heading = not j.released and not self._is_yield(j) and math.dist(j.plan["goals"][0]["position"][:2], request.source_xy) < 0.5
            if heading or xy and math.dist(xy, request.source_xy) < 2 * radius:
                return j.vehicle
        return None

    def _assign(self, now):
        if self.reserving is not None:
            request, vehicle, future = self.reserving
            if not future.done():
                return
            self.reserving = None
            try:
                ok, message = future.result()
            except Exception as error:
                ok, message = False, str(error)
            if ok:
                self._launch(request, vehicle, message)
            else:
                self.queue_notes[request.id], self.blocked_until[request.id] = message, now + 5.0
                report = getattr(self, "_report", None)  # tests build the console without its startup
                if report:
                    report("FMS queue", f"{request.id}: {message}", "warning")
            return
        if not self.queue or now < self.assign_at or not self.stage or not self.timeline.is_playing():
            return
        if self.activation:  # new work uses the new graph (R08); handed out now it would stand before the held lanes and hold the switch back
            return self.queue_notes.update({r.id: "waiting for the new lanes to take effect" for r in self.queue})
        self.assign_at = now + ASSIGN_SECONDS
        field = live_field(self.stage)
        ready = [r for r in self.queue if self.blocked_until.get(r.id, 0) <= now]
        states = [s for s in self._states(field) if self.pinned in (None, s.id)]
        held_back = self._stacks_not_ready(now)
        status = self._stack_status()
        standby = {v for v, state in status.items() if state == "standby"}
        self.waking = {r: v for r, v in self.waking.items() if status.get(v) == "starting"}  # failed or up: planned afresh
        self.queue_notes.update({r: f"waiting for {v}'s Nav2 to start" for r, v in self.waking.items()})
        ready = [r for r in ready if r.id not in self.waking]  # kept for the vehicle that was started for it, not the first one up
        states = [s for s in states if s.id not in held_back or s.id in standby]
        starting = self._roles_starting(now, held_back)
        self.queue_notes.update({r.id: f"waiting for every {r.role} vehicle that is starting" for r in ready if r.role in starting})
        blocked = self._blocked_ports()
        shut = {r.id: port for r in ready for port in (r.source, r.destination) if port in blocked}
        self.queue_notes.update({r: f"{port} is out of service: {blocked[port]}" for r, port in shut.items()})
        ready = [r for r in ready if r.id not in shut]  # held upstream: nothing is picked up for a station that cannot take it (V8 slide 18)
        users = {r.id: self._pickup_user(r, field) for r in ready}
        self.queue_notes.update({r.id: f"waiting for {users[r.id]} to leave {r.source}" for r in ready if users[r.id]})
        ready = [r for r in ready if r.role not in starting and not users[r.id]]
        # ranked by what the stations need now, not when the request came in (V8 slide 15)
        slots = self.remote_data.get("slots")
        ranked = [dataclasses.replace(r, priority=r.priority + auto_dispatch.urgency(r.source, r.destination, slots)[0]) for r in ready]
        outcome = sch.plan_assignments(ranked, states, now, self.policy, math.dist, lambda v, r: self._travel(v, r, field))
        self.queue_notes.update(outcome.notes)
        if not outcome.assignments:
            return
        request, vehicle = outcome.assignments[0].request, outcome.assignments[0].vehicle
        if vehicle in standby:
            self.waking[request.id] = vehicle
            self.queue_notes[request.id] = f"waiting for {vehicle}'s Nav2 to start"
            self._wake(vehicle)
            return
        self.queue_notes.pop(request.id, None)
        if self.wms is None or not self._api_url():
            self._launch(request, vehicle, "slot ledger not configured; destination not reserved")
            return
        future = self.executor.submit(self._reserve_destination, request.destination, request.load, vehicle, self._epoch())
        self.reserving = (request, vehicle, future)

    def _stack_status(self):
        """The Simulator's per-vehicle Nav2 stack state ('starting', 'running', 'failed: ...'); empty when no stacks are managed here."""
        try:
            from warehouse_ui import hub
        except ImportError:
            return {}

        owner = hub.get("Vehicles")
        return owner.stack_status() if owner is not None and hasattr(owner, "stack_status") else {}

    def _start_stack(self, vehicle):
        from warehouse_ui import hub

        corridors = self._corridor(vehicle)
        hub.get("Vehicles").start_stacks([vehicle], corridors=corridors)
        if VEHICLE_ROLES.get(vehicle) != "pallet":
            self.stack_lanes[vehicle] = corridors

    def _corridor(self, vehicle):
        """{vehicle: the floor its Nav2 may plan on}; empty for a guided AGV and without a route revision."""
        role = VEHICLE_ROLES.get(vehicle)
        return {vehicle: rn.corridor(self.network, role)} if self.network and role != "pallet" else {}

    def _renew_stacks(self):
        """An AMR's Nav2 plans on a map of the lanes it was started with. Where a new revision moved them, stop it once the vehicle is free;
        the next job starts it again with the new ones."""
        if not self.stack_lanes or self.network is self.stacks_checked:
            return
        busy = {j.vehicle for j in self._open_jobs()} | ({self.reserving[1]} if self.reserving else set())
        old = [v for v, lanes in self.stack_lanes.items() if lanes != self._corridor(v)]
        for vehicle in old:
            if vehicle not in busy:
                from warehouse_ui import hub

                hub.get("Vehicles").stop_stack(vehicle)
                del self.stack_lanes[vehicle]
        if not set(old) & busy:
            self.stacks_checked = self.network

    def _wake(self, vehicle):
        """Start one vehicle's Nav2 stack: on standby only the vehicles the FMS needs run one (dry run 6: five stacks starved the PC)."""
        try:
            self._start_stack(vehicle)
        except Exception as error:
            self.auto_note = f"Could not start {vehicle}'s Nav2: {error}"

    def _stacks_not_ready(self, now):
        """Vehicles whose Nav2 stack the Simulator is managing but that is still starting or only just came up: a goal sent too early fails
        with 'timed out waiting for local_costmap'. Without managed stacks (the operator runs Nav2 themselves) nothing is held back."""
        status = self._stack_status()
        if not any(state in ("standby", "starting", "running") for state in status.values()):
            return set()
        for vehicle, state in status.items():
            if state == "running":
                self.stack_seen.setdefault(vehicle, now)
            else:
                self.stack_seen.pop(vehicle, None)
        return {v for v in status if v not in self.stack_seen or now - self.stack_seen[v] < STACK_WARMUP_SECONDS}

    def _roles_starting(self, now, held_back):
        """Roles with a vehicle still starting. Without this the first stack up takes a job meant for its neighbour, and two parked forklifts
        sent past each other block each other for good."""
        if not self.stack_seen or now - min(self.stack_seen.values()) >= ROLE_WAIT_SECONDS:
            return set()
        status = self._stack_status()
        return {VEHICLE_ROLES[v] for v in held_back if status.get(v) in ("starting", "running")}

    def _manage_workers(self, now):
        """One long-lived ROS worker per vehicle while its Nav2 stack is active, started a few seconds apart so each finds its stack's
        services before any job waits on them; closed again when the stack goes away. Without managed stacks the worker starts with the
        vehicle's first job."""
        status = self._stack_status()
        for vehicle in self.vehicle_ids:
            if status and status.get(vehicle) != "running" and vehicle in self.ops.workers:
                self.ops.close_worker(vehicle)
        if now < self.worker_at:
            return
        for vehicle in self.vehicle_ids:
            if status.get(vehicle) == "running" and vehicle not in self.ops.workers:
                self.worker_at = now + WORKER_STAGGER_SECONDS
                self.ops.warm(vehicle)
                return

    def _launch(self, request, vehicle, note):
        from forklift_nav2.fleet_control import commissioned_fleet_ids

        plan = self._plan(request.route)
        field = live_field(self.stage)
        if vehicle not in commissioned_fleet_ids(self.stage):
            raise ValueError(f"{vehicle} controls are no longer commissioned")
        self._adopt_scene()
        routes = self._legs(plan, vehicle, field)
        limit = self.network and rn.loaded_speed(self.network, *fleet_console.endpoints(plan), plan["role"])
        job = self.ops.start(vehicle, request.load, plan, field, routes, self._vehicles_flag("testMotion"), max_speed=limit)
        job.transfer = transfers.open_transfer((self.run_state or {}).get("runId", ""), request.load, *fleet_console.endpoints(plan), vehicle,
                                               self.timeline.get_current_time(),
                                               transfers.cartons(self.remote_data.get("loads", []), request.load))
        self.queue = [r for r in self.queue if r.id != request.id]
        self._select(vehicle, pin=False)
        how = "authored lanes of revision %s" % self.revision["number"] if routes else "free Nav2 planning (no active route revision)"
        self.status.text = f"{vehicle} assigned {request.load}: {how}. {note}. No movement before an FMS grant."

    def _adopt_scene(self):
        """Before a job starts: the tick follows jobs only on the stage and with the traffic zones they were started on."""
        zones = self._zones(self.stage)
        if self.ops.active and (self.stage != self.mission_stage or self.zones != zones):
            raise ValueError("Scene or traffic rules changed during active dispatch")
        self.zones, self.mission_stage = zones, self.stage

    @staticmethod
    def _vehicles_flag(name):
        try:
            return bool(carb.settings.get_settings().get_as_bool(f"/exts/warehouse.vehicles/{name}"))
        except AttributeError:  # no settings service (unit tests)
            return False

    def _travel(self, vehicle, request, field):
        """Metres the vehicle drives to the request's source over its own lanes; ValueError when it has no permitted route for the job."""
        routes = self._legs(self._plan(request.route), vehicle.id, field)
        if not routes:
            return math.dist(vehicle.xy, request.source_xy)
        empty, loaded = (sum(math.dist(a[:2], b[:2]) for a, b in zip(leg, leg[1:])) for leg in routes)
        need = self.battery.need(vehicle.id, empty + self._to_charger(request.destination, vehicle.role, empty), loaded) + self.policy.reserve
        if vehicle.battery < need:  # arch slide 31: available >= mission + travel to a charger + reserve
            self.charge_since.setdefault(vehicle.id, self.timeline.get_current_time())
            raise ValueError(f"battery {vehicle.battery:.0f}% does not cover the job, the way to a charger and the reserve ({need:.0f}%)")
        return empty

    def _to_charger(self, port, role, otherwise):
        """Metres from a port to the nearest charger of this role; `otherwise` when the graph has no such way."""
        ways = [rn.route(self.network, port, name, role, None) for name, c in self.chargers.items() if c.role == role and c.state != "disabled"]
        return min((way.length for way in ways if way), default=otherwise)

    def _charge(self, now):
        """Charging between transport jobs (V8 slide 17, arch slide 31): FMS decides who goes to which charger, Stations confirms the
        connection, and the vehicle is out of service from the reservation until it is disconnected."""
        if self.network is None or not self._auto_live():
            return
        field, sim_now = live_field(self.stage), self.timeline.get_current_time()
        busy = {j.vehicle for j in self._open_jobs()} | ({self.reserving[1]} if self.reserving else set())
        docks, away = {}, []
        for name, node in self.network.nodes.items():
            owner = name.removeprefix("DOCK_")
            if node.kind != "dock" or owner not in VEHICLE_ROLES:
                continue
            charger = self.chargers.setdefault(name, Charger(name, VEHICLE_ROLES[owner]))
            if owner not in self.homes:
                continue  # its exact pose is known once a vehicle has stood there (_go_home)
            place = self.homes[owner][:2]
            there = {v for v, (xy, _) in field.items() if math.dist(xy, place) <= CONNECT_NEAR}
            charger.update(sim_now, charger.vehicle in there - busy)
            if charger.state == "reserved" and charger.vehicle not in there | busy:
                away.append((charger.vehicle, owner))
            if charger.state != "disabled":
                docks[name] = (place, charger.role, charger.vehicle or next(iter(there), None))
        states = [s for s in self._states(field) if s.id not in busy]
        for state in states:
            if state.state == "idle" and state.battery is not None and state.battery < self.policy.charge_below:
                self.charge_since.setdefault(state.id, sim_now)
        for order in sch.charge_orders(states, docks, self.policy, math.dist, self.charge_since):
            charger = self.chargers[order.dock]
            if order.action == "release":
                charger.finish(sim_now)
                self.charge_since.pop(order.vehicle, None)
            else:
                charger.reserve(order.vehicle, VEHICLE_ROLES[order.vehicle], sim_now)
                carb.log_info(f"[warehouse.fms] {order.vehicle} reserved charger {order.dock}")
        if not away or self.reserving or any(j.state == "Waiting" for j in self.ops.jobs.values()):
            return
        from forklift_nav2.fleet_control import commissioned_fleet_ids

        controls, held, status = commissioned_fleet_ids(self.stage), self._stacks_not_ready(now), self._stack_status()
        for vehicle, owner in [(v, o) for v, o in away if v not in self._faulted()]:
            if status.get(vehicle) == "standby":
                self._wake(vehicle)
            elif vehicle in controls and vehicle not in held and self.cooldown.get(("charge", vehicle), 0) <= now:
                self._hold(("charge", vehicle), now, YIELD_COOLDOWN_SECONDS)
                try:
                    self._drive_to_dock(vehicle, owner, CHARGE, field)
                except ValueError as error:
                    self.auto_note = f"{vehicle} cannot reach its charger: {error}"
                    continue
                self.auto_note = f"{vehicle} goes to charger DOCK_{owner}"
                return

    def _legs(self, plan, vehicle, field):
        """The job's two legs: guided legs on the route graph for a pallet AGV (it never free-plans), the authored lanes for an AMR."""
        if plan["role"] != "pallet":
            return fleet_console.plan_routes(self._lanes(field[vehicle][0]), plan, field[vehicle][0], rn.DEFAULT_MAX_TURN)
        from .router import agv_legs

        if self.network is None:
            raise ValueError("A pallet AGV drives only on the route graph: activate a route revision in Setup > Routes")
        xy, radius = field[vehicle]
        start = (*xy, self._heading(vehicle))
        return agv_legs.job_legs(self._lanes(xy), start, plan["goals"], agv_legs.clearance_check(self._map_clearance(), radius))

    def _lanes(self, xy):
        """The active graph without its closed lanes; all of it for a vehicle that stands in a closed area and has to leave."""
        closures = list(self.closures.values())
        if self.network is None or any(z.intersects(xy, xy, 0.0) for c in closures for z in c.zones()):
            return self.network
        return disruptions.open_lanes(self.network, closures)

    def _place_aside(self, vehicle, waiting, field, avoid, free):
        """(place, routes) for a step-aside: the nearest free place with a clear way to it that does not cross the floor held by the vehicle
        it makes way for: that one keeps its grant while it waits. ValueError when there is none."""
        (xy, radius), problem = field[vehicle], None
        others = [(position, size) for v, (position, size) in field.items() if v != vehicle]
        held = self.ops.traffic.grants.get(waiting)
        for spot in yield_spot.aside_spots(xy, radius, avoid, others, free, steer=self._step_aside_heading(vehicle)):
            try:
                routes = self._aside_routes(vehicle, spot, field)
                if held and routes and self.ops.traffic.conflict(self.ops.traffic.proposal(routes[0], radius, self.zones), held):
                    raise ValueError(f"every way aside crosses the path {waiting} holds")
                return spot, routes
            except ValueError as error:
                problem = problem or error
        raise problem or ValueError("no free place was found")

    def _aside_routes(self, vehicle, spot, field):
        """A step-aside's route: one guided curve for a pallet AGV, None (Nav2 plans) for an AMR."""
        if VEHICLE_ROLES[vehicle] != "pallet":
            return None
        from .router import agv_legs

        xy, radius = field[vehicle]
        clearance, skip = self._map_clearance(), int(agv_legs.DOCK_ZONE / agv_legs.STEP)  # it may stand close to equipment now
        return [agv_legs.aside_leg((*xy, self._heading(vehicle)), spot, clear=lambda points: clearance(points[skip:]) >= radius)]

    def _heading(self, vehicle):
        heading = chassis_heading(self.stage, vehicle)
        if heading is None:
            raise ValueError(f"{vehicle}: no live chassis heading")
        return heading

    def _map_clearance(self):
        from .route_generator import Clearance, Grid

        if self.clearance is None:  # shortcut: built on the Kit thread once (about a second); move to the executor if it shows
            self.clearance = Clearance(Grid.from_map(self.map_path, 5))
        return self.clearance

    def _confirm(self, kind, job):
        if self.wms is None or not self._api_url():
            self.status.text = "Slot ledger not configured; handoff not recorded."
            return
        if self.slot_future is not None:
            raise ValueError("Another ledger request is in progress; try again when it finishes")
        source, destination = fleet_console.endpoints(job.plan)
        port = source if kind == "departure" else destination
        transport = job.load in {t.get("id") for t in self.remote_data.get("transports", [])}
        self.slot_future = self.executor.submit(self._slot_call, kind, port, job.load, job.vehicle, self._epoch(), transport)
        self.slot_context = (kind, job, port)
        self.status.text = f"Recording {kind} of {job.load} at {port}…"

    def _poll_slot(self):
        future = self.slot_future
        if future is not None and future.done():
            self.slot_future = None
            kind, job, port = self.slot_context or (None, None, None)
            try:
                self.status.text = future.result()
            except Exception as error:
                self.status.text = f"Refused: {error}"
                if job is not None:
                    self.cooldown[(kind, job.load)] = time.monotonic() + RETRY_SECONDS
                return
            self._reread()
            if kind == "departure" and job is not None:
                # released only now: until the ledger accepts the departure, the vehicle waits at the source
                if not job.released:
                    self.ops.release_source(job.vehicle)
                self.carrying[job.load] = job.vehicle
            if kind == "placement" and job is not None:
                job.placed = True
                self.carrying.pop(job.load, None)
                marker = self._marker(port)
                if marker and self.stage:
                    load_carry.snap_to(self.stage, job.load, marker)  # the same object is set down on the destination's marker
                if self.stage and self._transport_kind(job.load) == "replenishment":
                    for old in self.remote_data["transports"]:  # the store has taken in the pallet that stood here
                        if old["kind"] == "replenishment" and old["state"] == "accepted" and old["destination"] == port and old["id"] != job.load:
                            load_carry.remove(self.stage, old["id"])
                if self.stage and self._transport_kind(job.load) == "empty_trolley":
                    load_carry.remove(self.stage, job.load)  # the sorter fills it again; the next full trolley is made at this place

    def _transport_kind(self, code):
        return next((t.get("kind") for t in self.remote_data.get("transports", []) if t.get("id") == code), None)

    # ---- route revision activation (wireframes R06-R08) ---------------------------------------------------------------------

    def _activate_draft(self):
        """The FMS console's button: request activation of the newest validated draft, or cancel the request that waits."""
        if self.activation is not None:
            return self.cancel_activation()
        if not self.route_drafts:
            raise ValueError("No validated draft revision to activate. Validate and save one in the Simulator first.")
        self.request_activation(self.route_drafts[0]["number"])

    def request_activation(self, number):
        """R07: hold new grants into the areas revision `number` changes, and switch to it once all three gates pass. Existing traffic
        continues meanwhile; nothing is released because of a timeout or a pause."""
        if self.wms is None or not self._api_url():
            raise ValueError("Route revisions live in the warehouse ledger: set the storefront API URL and the ledger first")
        if self.activation is not None:
            raise ValueError(f"Revision {self.activation['number']} is already waiting for activation")
        self.activation = {"number": int(number), "areas": None, "gates": [], "reconciled": (False, "Not checked yet"), "checked": 0.0,
                           "future": self.executor.submit(self._activation_load, int(number)), "step": "load", "error": ""}
        self.status.text = f"Revision {number}: activation requested"

    def _activation_load(self, number):
        # Worker thread: the candidate and the active network, to find what changes.
        candidate = self.wms.route_revision(number)
        if candidate["status"] != "draft" or not (candidate.get("validation") or {}).get("passed"):
            raise ValueError(f"Revision {number} is {candidate['status']}; only a saved, validated revision can be activated")
        self.wms.route_event(number, "activation requested")
        return candidate, self.wms.active_route()

    def _activation_record(self, number, gates, areas):
        # Worker thread: the ledger switches the active graph on this evidence and records the event.
        return self.wms.activate_route(number, gates, areas)

    def cancel_activation(self):
        """Cancel the request: saved revision kept, the active one stays (R07)."""
        pending = self.activation
        if pending is None:
            return
        if pending["step"] == "record" and not pending["future"].done():
            raise ValueError("The activation is being recorded; it cannot be cancelled now")
        self.activation = None
        self.executor.submit(self.wms.route_event, pending["number"], "activation cancelled")
        self.status.text = f"Revision {pending['number']}: activation cancelled, the active revision is unchanged"

    def _poll_activation(self, now):
        pending = self.activation
        if pending is None:
            return
        future = pending["future"]
        if future is not None and not future.done():
            return
        if future is not None:
            pending["future"] = None
            try:
                result = future.result()
            except Exception as error:  # noqa: BLE001 - shown to the operator; the request keeps waiting or ends
                pending["error"] = str(error)
                if pending["step"] == "load":
                    self.activation = None
                    self.status.text = f"Revision {pending['number']}: {error}"
                    return
                pending["step"] = "wait"  # a refused record or a failed check: keep holding and checking
            else:
                if pending["step"] == "load":
                    candidate, active = result
                    pending["candidate"] = candidate
                    pending["areas"] = route_activation.affected_areas(active and active["network"], candidate["network"])
                    pending["docks"] = route_activation.own_places(candidate["network"])
                elif pending["step"] == "reconcile":
                    pending["reconciled"] = (bool(result.get("ok")), "; ".join(result.get("issues") or [])[:200])
                elif pending["step"] == "record":
                    self.activated = (pending["number"], pending["gates"])
                    self.activation = None
                    # Use it from this moment on, not from the next read of the ledger: a job handed out in between would be planned on the old
                    # lanes. A read made before the switch would bring those back
                    self._adopt_revision({**pending["candidate"], "status": "active"})
                    self.remote_future, self.remote_at = None, 0.0
                    self.status.text = f"Revision {pending['number']} is active"
                    return
                pending["step"] = "wait"
        self._check_gates(pending, now)

    def _check_gates(self, pending, now):
        try:
            field = live_field(self.stage) if self.stage else {}
        except (ValueError, KeyError, TypeError) as error:
            pending["gates"] = [route_activation.Gate("Full footprint clear", False,
                                                      f"The vehicles are not set up yet: press Start simulation, it sets them up ({error})")]
            return
        grants = dict(self.ops.traffic.grants)
        for job in [j for j in self.ops.active if self.ops.gives_back(j) and not self._is_drive(j)]:  # not started: it is planned on the new lanes
            for kind in ("dispatch", "dispatch_transport"):
                self._hold((kind, job.load), now)
            self.ops.note(job, "gives_way", to=f"route revision {pending['number']}")
            self.ops.cancel(job.vehicle)
        # the leg it drives, and the ones after it: they were planned on the lanes of today
        paths = {j.vehicle: (list(j.granted[j.passed:]) if j.granted else list(j.points or [])) + [p for leg in j.routes[j.index + 1:] for p in leg]
                 for j in self._open_jobs()}
        pending["gates"] = route_activation.gates(pending["areas"], field, grants, paths, pending["reconciled"], pending.get("docks"))
        first_two = all(g.ok for g in pending["gates"][:2])
        if first_two and now - pending["checked"] > 5.0:  # the ledger's own check, every few seconds while the area is clear
            pending["checked"], pending["step"] = now, "reconcile"
            pending["future"] = self.executor.submit(self.wms.reconciliation)
        elif all(g.ok for g in pending["gates"]):
            gates = [{"name": g.name, "ok": g.ok, "detail": g.detail} for g in pending["gates"]]
            pending["step"], pending["gates_sent"] = "record", gates
            pending["future"] = self.executor.submit(self._activation_record, pending["number"], gates, [a["name"] for a in pending["areas"]])

    def guided_test(self, number, route):
        """R08: every idle, dispatch-ready vehicle of the route's profile drives it empty, source to destination, under normal traffic
        rules; each outcome is kept with the revision. `route` is the named route of the active revision."""
        if not self.revision or self.revision["number"] != number:
            raise ValueError(f"Revision {number} is not the active graph yet")
        field = live_field(self.stage)
        busy = {j.vehicle for j in self._open_jobs()}
        label = f"{FLEET}/Routes/Test/{route['name']}"
        plan = preflight_route(self.stage, None, time_code=self.timeline.get_current_time() * self.stage.GetTimeCodesPerSecond(),
                               map_frame="map", endpoints=(label, route["role"], route["source"], route["destination"]))
        started = []
        for candidate in plan["vehicles"]:
            vehicle = candidate["vehicle_id"]
            if not candidate["dispatch_ready"] or vehicle in busy:
                continue
            self._drive_empty(vehicle, number, route["name"], plan, field, route.get("max_speed"))
            started.append(vehicle)
        if not started:
            raise ValueError(f"No idle, dispatch-ready {route['role']} vehicle to test {route['name']} with")
        self.status.text = f"Guided test of {route['name']}: {', '.join(started)}"
        return started

    def _drive_empty(self, vehicle, number, name, plan, field, max_speed=None):
        load = f"{TEST}r{number}_{vehicle}"
        routes = self._legs(plan, vehicle, field)
        self._adopt_scene()
        self.ops.start(vehicle, load, plan, field, routes, self._vehicles_flag("testMotion"), max_speed=max_speed)
        self.route_tests[load] = {"number": number, "route": name, "vehicle": vehicle, "result": None}
        self.driven = [v for v in self.driven if v != vehicle] + [vehicle]
        return load

    def test_robot(self, role):
        """The operator's test button: one robot of this type drives a journey empty, then goes back to its place. It may be pressed at
        any time: the drive starts once the run is running, the lanes are active and a robot of the type is free."""
        drive = self.drives.get(role)
        if drive is None or drive["result"]:
            self.drives[role] = {"vehicle": None, "load": None, "note": "Waits for the simulation to run", "result": None}

    def cancel_robot_tests(self, stopped=False):
        """Forget the tests that have not started to drive; `stopped`: the run ends, so the others end here too."""
        self.drives = {role: d for role, d in self.drives.items() if d["load"] or d["result"]}
        for drive in self.drives.values() if stopped else ():
            drive["result"] = drive["result"] or (False, "stopped before it got there")

    def robot_tests(self):
        """What the test cards show: role -> (busy | ok | bad, one line)."""
        rows = {}
        for role, drive in self.drives.items():
            vehicle, job = drive["vehicle"], self.ops.jobs.get(drive["vehicle"])
            if drive["result"]:
                rows[role] = ("ok" if drive["result"][0] else "bad", f"{vehicle}: {drive['result'][1]}")
            elif drive["load"]:
                rows[role] = ("busy", f"{vehicle} drives: {(job.detail or job.state) if job else 'starting'}")
            else:
                rows[role] = ("busy", drive["note"])
        return rows

    def _advance_drives(self, now):
        waiting = {role: d for role, d in self.drives.items() if not d["load"] and not d["result"]}
        if not waiting:
            return
        if not self._running() or self.network is None or self.activation:
            for drive in waiting.values():
                drive["note"] = "Waits for the simulation to run" if not self._running() else "Waits for the lanes to become active"
            return
        if self.cooldown.get(("test", ""), 0) > now:
            return
        self._hold(("test", ""), now, ASSIGN_SECONDS)
        field, status, held = live_field(self.stage), self._stack_status(), self._stacks_not_ready(now)
        driving = {j.vehicle for j in self._open_jobs()} | ({self.reserving[1]} if self.reserving else set())
        for role, drive in waiting.items():
            vehicle = drive["vehicle"]
            if vehicle is None:
                free = [s.id for s in self._states(field) if s.role == role and s.state == "idle" and s.approved and s.commissioned
                        and s.id not in driving]
                if not free:
                    drive["note"] = "Waits for a robot of this type to be free"
                    continue
                vehicle = drive["vehicle"] = min(free, key=lambda v: (self.driven.index(v) if v in self.driven else -1, v))  # longest not tested
            state = status.get(vehicle, "")
            if state.startswith("failed"):
                drive["result"] = (False, "its navigation failed" + state.removeprefix("failed"))
            elif vehicle in held:
                if state == "standby":
                    self._wake(vehicle)
                drive["note"] = f"{vehicle}: starting its navigation"
            elif vehicle in driving:
                drive["note"] = f"{vehicle}: finishes its drive first"
            else:
                try:
                    plan = self._plan(TEST_ROUTES[role])
                    drive["load"] = self._drive_empty(vehicle, self.revision["number"], TEST_ROUTES[role], plan, field)
                except (ValueError, KeyError, RuntimeError, OSError) as error:
                    drive["result"] = (False, f"could not start: {error}")

    def _poll_route_tests(self):
        for load, test in self.route_tests.items():
            job = next((j for j in self.ops.jobs.values() if j.load == load), None)
            if test["result"] is not None:
                continue
            if job is None:
                test["result"] = (False, "its drive ended before it got there")
            elif job.state in ("At destination", "Finishing", "Delivered to approach"):
                test["result"] = (True, "reached the destination")
            elif job.state in ("Interlocked", "Stopped", "Cancelled"):
                test["result"] = (False, job.detail or job.state)
            else:
                continue
            for drive in self.drives.values():
                if drive["load"] == load:
                    drive["result"] = test["result"]
            self.executor.submit(self.wms.route_event, test["number"], "guided test", route=test["route"], vehicle=test["vehicle"],
                                 passed=test["result"][0], detail=test["result"][1])

    def route_test_results(self, number):
        """(route, vehicle, result) of this revision's guided tests; result is None while it drives."""
        return [(t["route"], t["vehicle"], t["result"]) for t in self.route_tests.values() if t["number"] == number]

    def area_users(self, network, edges, resource=None):
        """Who occupies, holds or is planned through a route's own lanes and conflict resource now: a route in use is not deleted (R01)."""
        lanes = {e["id"]: e for e in network["edges"]}
        areas = route_activation.affected_areas({}, {"edges": [lanes[e] for e in edges if e in lanes],
                                                     "resources": [r for r in network["resources"] if r["name"] == resource]})
        if not areas or not self.stage:
            return []
        try:
            field = live_field(self.stage)
        except (ValueError, KeyError, TypeError):
            field = {}
        paths = {j.vehicle: list(j.granted[j.passed:]) if j.granted else list(j.points or []) for j in self._open_jobs()}
        return [g.detail for g in route_activation.gates(areas, field, dict(self.ops.traffic.grants), paths)[:3] if not g.ok]

    def traffic_profile(self):
        """Setup > Traffic profiles: the rules in force, as (rule, value, what it does)."""
        policy = self.policy
        return [("Corridor cell", f"{CELL:g} m", "capacity-one grid a granted path reserves"),
                ("Tracking margin", f"{TRACKING_MARGIN:g} m", "added to the loaded radius around a granted path"),
                ("Creep margin", f"{CREEP_MARGIN:g} m", "a parked vehicle may creep this far before it trips a grant"),
                ("Step aside after", f"{YIELD_AFTER_SECONDS:g} s", "a parked idle vehicle blocking a waiting one moves aside"),
                ("Step-aside cooldown", f"{YIELD_COOLDOWN_SECONDS:g} s", "before the same vehicle is asked again"),
                ("Hold after a hand-back", f"{HAND_BACK_HOLD_SECONDS:g} s", "and until the vehicle given way to has its grant"),
                ("Waiting priority", f"+{policy.aging_per_minute:g}/min, at most +{policy.aging_cap:g}", "the longest wait is served first"),
                ("Battery to accept a job", f"{policy.min_battery:g} %", "energy-infeasible work stays queued"),
                ("Battery reserve", f"{policy.reserve:g} %", "left over after a job and the way to a charger"),
                ("Charge below / leave at", f"{policy.charge_below:g} % / {policy.charge_to:g} %", "one vehicle per charging position")]

    def activation_status(self):
        """What the Simulator's route pages show (R06-R08); None when nothing waits and nothing was activated here."""
        pending = self.activation
        if pending is not None:
            return {"number": pending["number"], "state": "recording" if pending["step"] == "record" else "waiting",
                    "areas": [a["name"] for a in pending["areas"] or []],
                    "gates": [(g.name, g.ok, g.detail) for g in pending["gates"]],
                    "waiting": route_activation.waiting_for(pending["gates"]), "error": pending["error"]}
        if self.activated:
            return {"number": self.activated[0], "state": "active", "areas": [], "gates": [], "waiting": None, "error": ""}
        return None

    def _release(self, vehicle=None):
        job = self.ops.jobs[vehicle or self.selected]
        if job.index != 1 or job.state not in ("Planning", "Waiting") or job.released:
            raise ValueError("No source handoff is waiting on this robot")
        self._confirm("departure", job)  # _poll_slot releases the vehicle once the ledger accepts

    def _placed(self, vehicle=None):
        job = self.ops.jobs.get(vehicle or self.selected)
        if not job or not self._awaits_placement(job):
            raise ValueError("The robot has not reached the destination")
        self._confirm("placement", job)

    @staticmethod
    def _awaits_placement(job):
        """Reached the destination and not yet placed. The worker sends arrived, done and idle together, so by the next tick the job
        may already be Finishing or Delivered to approach (no longer active): those still need their placement."""
        return job.state in ("At destination", "Finishing", "Delivered to approach") and not job.placed

    def _marker(self, port):
        """The placement marker prim of a port, where a load is set down."""
        prim = self.stage.GetPrimAtPath(f"{FLEET}/Ports/{port}") if self.stage else None
        rel = prim.GetRelationship("warehouse:placementXform") if prim else None
        targets = rel.GetTargets() if rel else []
        return str(targets[0]) if len(targets) == 1 else None

    # ---- automatic operation: runs only while the run is running and the timeline plays ----------------------------------------
    def _auto_on(self):
        box = getattr(self, "auto_box", None)
        return box is None or box.model.as_bool

    def _running(self):
        return ((self.run_state or {}).get("state") == "running" and self.timeline.is_playing() and self.stage is not None
                and self.stage == self.usd.get_stage())

    def _auto_live(self):
        return self._auto_on() and self._running()

    def _hold(self, key, now, seconds=RETRY_SECONDS):
        self.cooldown[key] = now + seconds

    def _identity_ok(self, job, port):
        """Vehicle and load identity at a handoff: the ledger has this load in the slot, and its scene object (if any) is at the port."""
        rows = {s.get("port"): s for s in self.remote_data.get("slots", [])}
        ledger = {t.get("id") for t in self.remote_data.get("transports", [])}
        if job.load in ledger:
            return True  # a replenishment or trolley run has no load row to check
        if rows.get(port, {}).get("loadId") != job.load:
            return False
        marker = self._marker(port)
        prim = self.stage.GetPrimAtPath(marker) if marker else None
        if load_carry.load_prim(self.stage, job.load) is None or prim is None:
            return True
        from pxr import UsdGeom

        centre = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
        return load_carry.near(self.stage, job.load, (centre[0], centre[1]), 1.5)

    def _handoffs(self, now):
        """Pickup and placement without an operator: the vehicle has arrived (checked against the live chassis), and the load is the right one."""
        if self._running():
            for job in list(self.ops.jobs.values()):
                if job.load.startswith(TEST) and job.index == 1 and job.state in ("Planning", "Waiting") and not job.released:
                    self.ops.release_source(job.vehicle)  # an empty test run: nothing to pick up at the source
        if not self._auto_live() or self.slot_future is not None:
            return
        for job in list(self.ops.jobs.values()):
            if self._is_drive(job):
                continue
            source, _ = fleet_console.endpoints(job.plan)
            if job.index == 1 and job.state in ("Planning", "Waiting") and not job.released:
                key, ok = ("departure", job.load), self._identity_ok(job, source)
                if ok and self.cooldown.get(key, 0) <= now:
                    self._hold(key, now)
                    self._release(job.vehicle)
                    return
            elif self._awaits_placement(job):
                key = ("placement", job.load)
                if self.cooldown.get(key, 0) <= now:
                    self._hold(key, now)
                    self._placed(job.vehicle)
                    return

    @staticmethod
    def _is_yield(job):
        return job.load.startswith(YIELD)

    @staticmethod
    def _is_drive(job):
        """A movement with no load and no ledger: stepping aside, going home or to a charger, or a guided route test."""
        return job.load.startswith((YIELD, TEST, HOME, CHARGE))

    def _free_space_map(self):
        """The Nav2 occupancy map as free-space lookups, read once (None when the scene has no map)."""
        if self.free_space is None and self.stage:
            fleet = self.stage.GetPrimAtPath(FLEET)
            asset = fleet.GetAttribute("warehouse:map").Get() if fleet else None
            path = Path(getattr(asset, "resolvedPath", "") or getattr(asset, "path", "") or "") if asset else None
            if path and path.is_file():
                self.free_space = yield_spot.FreeSpace(path)
        return self.free_space

    def _yield_plan(self, vehicle, spot):
        x, y, heading = spot
        goal = {"port": f"{FLEET}/Ports/YIELD", "frame_id": "map", "position": [x, y, 0.0],
                "orientation": [0.0, 0.0, math.sin(heading / 2), math.cos(heading / 2)]}
        return {"route": f"{FLEET}/Routes/Yield", "role": VEHICLE_ROLES[vehicle], "goals": [goal],
                "vehicles": [{"vehicle_id": vehicle, "dispatch_ready": True, "namespace": "/" + vehicle.lower()}]}

    def _yield_idle(self, now, field):
        """A parked, idle vehicle that blocks a waiting vehicle's path steps aside (one at a time); the waiting path is then granted."""
        # not read from job.detail: that names one reason, and passing traffic would hide the parked vehicle (and restart its timer) for good
        busy = {j.vehicle for j in self._open_jobs()}
        busy |= self._faulted()  # it cannot step aside
        waiting = {(job.vehicle, other): job for job in self.ops.active
                   if field and job.proposal and (job.state == "Moving" or job.state == "Waiting" and (job.released or job.index != 1))
                   for other in {*self.ops._in_the_way(job, field, self.zones), *job.yields} if other not in busy}  # its cells and the areas it
        # crosses, and an idle one that has to go first (stretches.stuck) but has no reason to
        self.blocked_since = {key: self.blocked_since.get(key, now) for key in waiting}
        # a vehicle that just gave its job back already blocked long enough: it steps aside as soon as it is idle, whatever its step-aside
        # cooldown, or its load comes back to it where it stands (Mac fleet run e2e-29: handed back twice, then held 39 s)
        giving = {vehicle for vehicle, (at, _, _) in self.gave_back.items() if now - at < HAND_BACK_HOLD_SECONDS}
        open_jobs = {j.vehicle for j in self.ops.active}
        for vehicle, (at, beneficiary, load) in list(self.gave_back.items()):
            if now - at >= YIELD_COOLDOWN_SECONDS or beneficiary not in open_jobs or beneficiary in self.ops.traffic.grants:
                del self.gave_back[vehicle]  # the load goes once its hold ends
                continue
            for kind in ("dispatch", "dispatch_transport"):
                self.cooldown[(kind, load)] = max(self.cooldown.get((kind, load), 0), now + 1.0)
        for key in waiting:
            if key[1] in giving:
                self.blocked_since[key] = min(self.blocked_since[key], now - YIELD_AFTER_SECONDS)
        self._hand_back(now, field)
        if any(self._is_yield(j) for j in self.ops.active):  # one step-aside at a time, unless that one waits for a parked vehicle
            waiting = {key: job for key, job in waiting.items() if self._is_yield(job)}
        if not waiting or not field or not self._auto_live():
            return
        from forklift_nav2.fleet_control import commissioned_fleet_ids

        controls, held, status = commissioned_fleet_ids(self.stage), self._stacks_not_ready(now), self._stack_status()
        for (_, blocker), job in waiting.items():
            if now - self.blocked_since[(job.vehicle, blocker)] >= YIELD_AFTER_SECONDS and status.get(blocker) == "standby":
                self._wake(blocker)  # it steps aside once its stack is up
                continue
            if (now - self.blocked_since[(job.vehicle, blocker)] < YIELD_AFTER_SECONDS
                    or blocker not in controls or blocker in held or (self.cooldown.get(("yield", blocker), 0) > now
                                                                       and blocker not in giving)):
                continue
            self._hold(("yield", blocker), now, YIELD_COOLDOWN_SECONDS)
            # home is in nobody's way, and the grants keep the way there open (stretches.stuck); a place nearby may lie behind the very
            # vehicle it steps aside for (run e2e_five, 2026-12-22)
            if self.ops.way_home_past(blocker, job.vehicle, field, self.zones):
                try:
                    if self._send_home(blocker, field):
                        self.auto_note = f"{blocker} goes home to clear the way for {job.vehicle}"
                        return
                except ValueError:
                    pass  # no way home from here: a place nearby then
            space = self._free_space_map()
            if space is None:
                self.auto_note = f"{blocker} blocks {job.vehicle} but the scene has no Nav2 map to find a place to step aside"
                return
            xy, radius = field[blocker]
            avoid = [(other.points, other.radius) for other in self.ops.active if other.points]
            others = [(position, size) for vehicle, (position, size) in field.items() if vehicle != blocker]
            role = VEHICLE_ROLES.get(blocker)

            off_all = self.ops.clear_of_all(blocker, field, self.zones)

            def clear(x, y):
                """The traffic rules' own answer: from this place it stands in no open job's way, now or later on."""
                there = {**field, blocker: ((x, y), radius)}
                return off_all(x, y) and not any(blocker in self.ops._in_the_way(j, there, self.zones) for j in self.ops.active if j.proposal and j.vehicle in field)

            if self.network and role != "pallet":  # its Nav2 plans only inside the corridor
                lanes = {end for e in self.network.edges.values() if role in e.roles for end in (e.a, e.b)}
                holding = [(n.x, n.y) for n in self.network.nodes.values() if n.id in lanes and n.kind == "holding" and clear(n.x, n.y)]
                spot, routes = yield_spot.aside_node(xy, radius, avoid, others, holding), None
                if spot is None:
                    self.auto_note = f"{blocker} blocks {job.vehicle} but no free place was found to step aside to"
                    return
            try:
                if not self.network or role == "pallet":
                    spot, routes = self._place_aside(blocker, job.vehicle, field, avoid, lambda x, y, size: space(x, y, size) and clear(x, y))
            except ValueError as error:
                self.auto_note = f"{blocker} blocks {job.vehicle} but cannot step aside: {error}"
                return
            self.ops.start(blocker, YIELD + blocker, self._yield_plan(blocker, spot), field, routes, self._vehicles_flag("testMotion"))
            self.auto_note = f"{blocker} steps aside for {job.vehicle}"
            return

    def _go_home(self, now):
        """A vehicle with nothing to do goes back to the holding position it started on, so the ports and lanes stay free.
        shortcut: it takes no job on the way (90 s at most in this building); make the drive interruptible if vehicles run short."""
        if now < self.cooldown.get(("home", ""), 0) or self.network is None or not self._auto_live():
            return
        self._hold(("home", ""), now, ASSIGN_SECONDS)
        from forklift_nav2.fleet_control import commissioned_fleet_ids

        field, sim_now = live_field(self.stage), self.timeline.get_current_time()
        busy = {j.vehicle for j in self._open_jobs()}
        for vehicle, (xy, _) in field.items():
            dock = self.network.nodes.get(f"DOCK_{vehicle}")
            if dock and vehicle not in self.homes and vehicle not in busy and math.dist(xy, (dock.x, dock.y)) <= HOME_NEAR:
                self.homes[vehicle] = (*xy, self._heading(vehicle))
            if vehicle in busy or sim_now < self.idle_since.get(vehicle, 0):  # working, or the timeline went back to zero
                self.idle_since[vehicle] = sim_now
            self.idle_since.setdefault(vehicle, sim_now)
        if self.reserving or any(j.state == "Waiting" for j in self.ops.jobs.values()):
            return
        # While new lanes wait to take effect the queue is not served, and the robots clear the lanes by going home
        wanted = set() if self.activation else {request.role for request in self.queue}
        controls, held = commissioned_fleet_ids(self.stage), self._stacks_not_ready(now)
        standby = {v for v, state in self._stack_status().items() if state == "standby"}
        charging = {c.vehicle for c in self.chargers.values() if c.in_use}
        for vehicle in self.homes:
            if (vehicle not in field or vehicle in busy or vehicle in charging or vehicle in self._faulted() or vehicle not in controls or vehicle in held or vehicle in standby
                    or VEHICLE_ROLES[vehicle] in wanted or self.cooldown.get(("home", vehicle), 0) > now
                    or sim_now - self.idle_since[vehicle] < HOME_AFTER_SECONDS):
                continue
            try:
                if not self._send_home(vehicle, field):
                    continue
                self._hold(("home", vehicle), now, YIELD_COOLDOWN_SECONDS)
            except ValueError as error:
                self._hold(("home", vehicle), now, YIELD_COOLDOWN_SECONDS)
                self.auto_note = f"{vehicle} cannot return to its holding position: {error}"
                continue
            self.auto_note = f"{vehicle} returns to its holding position"
            return

    def _send_home(self, vehicle, field):
        """Start the drive to its holding position; False when it is there, has none, or another vehicle stands on it."""
        (xy, radius), home = field[vehicle], self.homes.get(vehicle)
        if self.network is None or home is None or math.dist(xy, home[:2]) <= HOME_NEAR or any(
                math.dist(other, home[:2]) < radius + size for v, (other, size) in field.items() if v != vehicle):
            return False
        self._drive_to_dock(vehicle, vehicle, HOME, field)
        return True

    def _drive_to_dock(self, vehicle, owner, kind, field):
        """Start an empty drive to the holding position of `owner`, which is also a charging position."""
        spot, routes = self._home_leg(vehicle, self.homes[owner], field, f"DOCK_{owner}")
        self._adopt_scene()
        self.ops.start(vehicle, kind + vehicle, self._yield_plan(vehicle, spot), field, routes, self._vehicles_flag("testMotion"))

    def _home_leg(self, vehicle, home, field, dock=None, either=True):
        """(pose, [route]) back to the holding position. An AGV cannot turn on the spot, so it may park facing either way: it takes the
        shortest way that is clear of the other vehicles, or the shortest if none is."""
        (xy, radius), dock = field[vehicle], dock or f"DOCK_{vehicle}"
        role, network = VEHICLE_ROLES[vehicle], self._lanes(field[vehicle][0])
        if role != "pallet":
            here = rn.nearest_node(network, xy, 3.0, role)
            if here is None and math.dist(xy, home[:2]) > HOME_NEAR:
                network, here = rn.joined(network, xy, role), rn.HERE  # it stopped in the middle of a lane
            route = here and rn.route(network, here, dock, role, rn.DEFAULT_MAX_TURN[role])
            if not route:
                raise ValueError(f"no {role} route to {dock}")
            points = [tuple(xy), *map(tuple, route.points), tuple(home[:2])]
            return home, [[p for i, p in enumerate(points) if i == 0 or math.dist(p, points[i - 1]) > 0.05]]
        from .router import agv_legs

        start, clear = (*xy, self._heading(vehicle)), agv_legs.clearance_check(self._map_clearance(), radius)
        ways, problem = [], None
        for heading in (home[2], home[2] + math.pi) if either else (home[2],):
            pose = (*home[:2], heading)
            tries = [lambda: agv_legs.first_leg(network, start, pose, dock, clear)]
            if math.dist(xy, home[:2]) <= yield_spot.RINGS[-1] + HOME_NEAR:  # it stepped aside: straight back, off the graph
                tries.append(lambda: agv_legs.aside_leg(start, pose, clear=clear))
            if math.dist(xy, home[:2]) > agv_legs.SNAP:  # it stopped in the middle of a lane
                tries.append(lambda: agv_legs.first_leg(rn.joined(network, xy, role), start, pose, dock, clear))
            for way in tries:
                try:
                    points = way()
                except ValueError as error:
                    problem = problem or error
                    continue
                cells, _ = self.ops.traffic.proposal(points, radius, ())
                ways.append((bool(self.ops.traffic.standing_on(vehicle, cells, field, points=points)), agv_legs.length(points), pose, points))
        if not ways:
            raise problem
        _, _, pose, points = min(ways, key=lambda way: way[:2])
        return pose, [points]

    def _step_aside_heading(self, vehicle):
        """Which way a forklift (it cannot turn on the spot) really faces, for a step-aside it reaches in one arc. From PhysX; failing
        that, its last goal if it got there. A job handed back or stopped never reached its goal (Mac fleet run 2026-12-17: AGV_01 was
        sent the wrong way, looped and stalled). None for vehicles that turn on the spot, or when it is not known."""
        if VEHICLE_ROLES.get(vehicle) != "pallet":
            return None
        heading = chassis_heading(self.stage, vehicle)
        if heading is not None:
            return heading
        last = self.ops.jobs.get(vehicle)
        if last is None or last.state not in ("Delivered to approach", "Finishing", "At destination"):
            return None
        q = last.plan["goals"][-1]["orientation"]
        return 2 * math.atan2(q[2], q[3])

    def _hand_back(self, now, field):
        """Vehicles that wait for each other in a circle, two or more, would wait for good (dry run 2026-12-16; architecture slide 100). The
        one whose turn comes last, of those still on their way to a source with no grant, gives its job back, so it is idle and steps
        aside; the dispatcher sends the load again once the vehicle it gave way for has its grant (HAND_BACK_HOLD_SECONDS at least). A
        step-aside caught like that is called off and chosen again."""
        if not field or not self._auto_live() or len(self.ops.active) < 2:
            self.hand_back_since = {}
            return
        circles = {frozenset(circle): circle for circle in wait_graph.circles(self.ops.standstill(field, self.zones))}
        self.hand_back_since = {key: self.hand_back_since.get(key, now) for key in circles}
        order = self.ops._turns(field, self.zones)
        for key, circle in circles.items():
            if self.hand_back_since[key] is None or now - self.hand_back_since[key] < YIELD_AFTER_SECONDS:
                continue
            givers = [j for j in order if j.vehicle in key and self.ops.gives_back(j)]
            waits = self.ops.waits(field, self.zones)
            if not givers and not all(circle[(i + 1) % len(circle)] in waits.get(v, ()) for i, v in enumerate(circle)):
                continue  # somebody only lets another one through, which still drives
            if not givers:  # loaded, or stopped on a granted path: no validated retreat, so the operator decides (slide 32)
                self.hand_back_since[key] = None  # told once
                text = ", ".join(f"{v} waits for {circle[(i + 1) % len(circle)]}" for i, v in enumerate(circle))
                self.auto_note = f"Deadlock: {text}. Operator action needed"
                self.ops.tell(self.ops.jobs[circle[0]], self.auto_note, "error")
                self.ops.note(self.ops.jobs[circle[0]], "deadlock", vehicles=circle)
                continue
            other = givers[-1]  # the one whose turn comes last gives way, to the one that waits for it
            first = circle[circle.index(other.vehicle) - 1]
            for kind in ("dispatch", "dispatch_transport"):
                self._hold((kind, other.load), now, HAND_BACK_HOLD_SECONDS)
            self.gave_back[other.vehicle] = (now, first, other.load)
            self.ops.note(other, "gives_way", to=first, vehicles=circle)
            self.ops.cancel(other.vehicle)  # a step-aside has nothing to give back: it is only called off, and chosen again later
            self.auto_note = f"{other.vehicle} gives {other.load} back to step aside for {first}"
            return

    @staticmethod
    def _free(job):
        """It has its go-ahead and waits for nobody: it has to drive."""
        return job.state == "Moving" and "waiting for" not in job.detail and not job.detail.startswith("Stopped for")

    @staticmethod
    def _wheels(vehicle):
        """What reaches the wheels of a vehicle that should drive: it tells a silent ROS side from a chassis that does not answer."""
        from forklift_nav2.fleet_control import last_command

        command = last_command(vehicle)
        if command is None:
            return "no speed command has reached it (its navigation or the ROS router)"
        if command == (0.0, 0.0):
            return "the last speed command it got is zero, or none came: its navigation holds it or is silent"
        return f"it gets {command[0]:.2f} m/s and {command[1]:.2f} rad/s, but its wheels do not turn or slip (Isaac's physics)"

    def _start_over(self):
        """The timeline went back to zero, so every vehicle stands at its parking place again: no job, grant or fault of the run before is
        left. What the ledger says about the loads stays."""
        self.ops.close_all()
        for old in (self.ops.jobs, self.ops.traffic.grants, self.carrying, self.timers, self.failures, self.free_since, self.idle_since, self.blocked_since,
                    self.hand_back_since, self.gave_back):
            old.clear()

    def _halted(self):
        """The scene is the same and only its clock stands: nobody moves, so nobody has lost anything (Pause, or Isaac's own pause)."""
        return self.stage is not None and self.stage == self.mission_stage == self.usd.get_stage() and not self.timeline.is_playing()

    def _carry_loads(self):
        """Every frame a picked-up load rides on its vehicle; the ledger and the scene object keep the same load ID."""
        if not self.carrying or not self.stage or not self.timeline.is_playing():
            return
        for load, vehicle in list(self.carrying.items()):
            record = self.stage.GetPrimAtPath(f"{VEHICLES}/{vehicle}")
            xy = chassis_position(record) if record else None
            if xy is not None:
                load_carry.carry(self.stage, load, xy)

    def _auto_job(self, name, call, action):
        self.auto_busy = (name, self.executor.submit(call), action)

    def _prep_call(self, action):
        # Worker thread: claim the order's retail mission so its stages follow the vehicle (bulk orders have none).
        if action.load.startswith("CARTON_"):
            mission = self.wms.claim_order(action.order)
            if mission:
                self.missions[action.order] = mission
                run = self.run_state or {}
                self.wms.update_mission(mission["missionId"], {"status": "carton_ready", "runId": run.get("runId"), "epoch": run.get("epoch")})
        return True

    def _pack_call(self, action):
        # Worker thread: the emulated packing step moves the carton from PACKING_IN to PACKING_OUT in the slot ledger.
        epoch = self._epoch()
        self.wms.slot_reserve("PACKING_OUT", action.load, auto_dispatch.PACKING_STATION, epoch)
        self.wms.slot_departure("PACKING_IN", action.load, auto_dispatch.PACKING_STATION, epoch)
        self.wms.slot_placement("PACKING_OUT", action.load, auto_dispatch.PACKING_STATION, epoch)
        return True

    def _receipt_call(self, action):
        run = self.run_state or {}
        self.wms.load_receipt(action.load, action.port, run.get("runId"), run.get("epoch"))
        return True

    def _ship_call(self, action):
        # Worker thread: the simulated dispatch. The load was received (its order is ready for dispatch); the truck takes it and the slot is free.
        self.wms.slot_departure(action.port, action.load, auto_dispatch.DISPATCH, self._epoch())
        return True

    def _auto_poll(self, now):
        if self.auto_busy is None or not self.auto_busy[1].done():
            return
        name, future, action = self.auto_busy
        self.auto_busy = None
        self._reread()
        try:
            future.result()
        except Exception as error:
            self.auto_note = f"{name} {action.load} failed: {error}"
            self._hold((action.kind, action.load), now)
            if name == "seed":
                self.demo_run = None  # try again after the hold
            return
        self.auto_note = f"{name} {action.load} done"
        if name == "prepare":
            simulator = self._simulator()
            if simulator is None or not simulator.request_spawn(action.port, action.load):
                self.auto_note = f"Creating {action.load} at {action.port} waits for the Simulator"
                self._hold(("spawn", action.load), now, 3.0)
            else:
                self._hold(("spawn", action.load), now, 20.0)
        elif name in ("pack", "put_down"):
            self.timers.pop(action.load, None)
            marker = self._marker("PACKING_OUT" if name == "pack" else action.port)
            if marker and self.stage:
                load_carry.snap_to(self.stage, action.load, marker)
        elif name in ("ship", "trolley_release", "trolley_dispatch"):
            self.timers.pop(action.load, None)
            if self.stage and name != "trolley_release":  # a truck took it; a released trolley only goes on to the dock
                load_carry.remove(self.stage, action.load)

    @staticmethod
    def _simulator():
        from warehouse_ui import hub

        return hub.get("Simulator")

    @staticmethod
    def _setting(name, default):
        try:
            value = carb.settings.get_settings().get(f"/exts/warehouse.fms/{name}")
        except AttributeError:  # no settings service (unit tests)
            value = None
        return default if value is None else int(value)

    def _seed_call(self):
        # Worker thread: place the demo orders and replenishment requests (counts can be set with /exts/warehouse.fms/demoRetail, demoBulk, demoReplenish).
        result = self.wms.seed_demo(*[self._setting(name, default) for name, default in
                                      (("demoRetail", 0), ("demoBulk", 0), ("demoReplenish", 1))])
        if result and result.get("skipped"):
            self.auto_note = "demo: " + "; ".join(result["skipped"])
        return result

    def _work_exists(self, kind=None):
        """Whether a load or trip is open: any, a "carton" for an AMR, or a "pallet" for an AGV."""
        data, live = self.remote_data, {"planned", "placed", "in_transit"}
        return (any(row.get("state") in live and kind in (None, auto_dispatch.kind_of(row["id"])) for row in data.get("loads", []))
                or any(row.get("state") == "requested" and (kind is None or (kind, row.get("kind")) == ("pallet", "replenishment"))
                       or kind is None and auto_dispatch.in_buffer_or_dock(row) for row in data.get("transports", [])))

    def _agv_wants_work(self, run_code):
        """Once at the start of a run, then as long as cartons move: an AGV and an AMR drive together (owner, 2026-12-30)."""
        return run_code != self.demo_run or self._work_exists("carton") and not self._work_exists("pallet")

    def _auto(self, now):
        self._auto_poll(now)
        if (self.orders_held or not self._auto_live() or self.auto_busy is not None or now < self.auto_at or self.stale
                or not self.remote_data):
            return
        self.auto_at = now + AUTO_SECONDS
        run_code = (self.run_state or {}).get("runId")
        if self._agv_wants_work(run_code) and self.cooldown.get(("seed", "demo"), 0) <= now:
            self.demo_run = run_code
            if self._setting("demoReplenish", 1) > 0 and not self._work_exists("pallet"):
                self._hold(("seed", "demo"), now, SEED_SECONDS)
                self._auto_job("seed", self._seed_call, auto_dispatch.Action("seed", "demo"))
                return
        busy = {r.load for r in self.queue} | {j.load for j in self._open_jobs()} | set(self.carrying)  # also on a vehicle that broke down
        data, sim_now = self.remote_data, self.timeline.get_current_time()
        self._restore_loads(data.get("loads"), now)
        for action in auto_dispatch.plan_actions(data.get("loads"), data.get("slots"), busy, sim_now, self.timers, data.get("transports"),
                                                 self._setting("dispatchSeconds", auto_dispatch.DISPATCH_SECONDS), self.last_spawn):
            if self.cooldown.get((action.kind, action.load), 0) > now:
                continue
            try:
                if action.kind == "spawn":
                    self.last_spawn[auto_dispatch.kind_of(action.load)] = action.port
                    self._auto_job("prepare", lambda a=action: self._prep_call(a), action)
                    return
                if action.kind in ("dispatch", "dispatch_transport"):
                    # shortcut: a trolley waiting in the buffer when Isaac restarts travels on without its scene object
                    if action.kind == "dispatch_transport" and action.port != "TROLLEY_STAGING":
                        simulator = self._simulator()  # a replenishment has no load row: its pallet is a scene object made here
                        if simulator is None or not simulator.spawn_scene_object(action.port, action.load):
                            self.auto_note = f"{action.load} waits for {action.port} to be free"
                            self._hold((action.kind, action.load), now, 3.0)
                            continue
                    self._enqueue(action.route, action.load, 6.0 if action.route == "RetailToShipping" else 5.0)
                elif action.kind in ("pack_start", "ship_start"):
                    self.timers[action.load] = sim_now
                    continue
                elif action.kind == "pack_done":
                    self._auto_job("pack", lambda a=action: self._pack_call(a), action)
                    return
                elif action.kind == "ship":
                    self._auto_job("ship", lambda a=action: self._ship_call(a), action)
                    return
                elif action.kind in ("trolley_release", "trolley_dispatch"):
                    call = getattr(self.wms, {"trolley_release": "release_trolley", "trolley_dispatch": "dispatch_trolley"}[action.kind])
                    self._auto_job(action.kind, lambda load=action.load: call(load), action)
                    return
                elif action.kind == "receipt":
                    self._auto_job("receipt", lambda a=action: self._receipt_call(a), action)
                    return
            except (ValueError, KeyError, TypeError, RuntimeError, OSError) as error:
                self.auto_note = f"{action.kind} {action.load}: {error}"
                self._hold((action.kind, action.load), now)

    def _mission_progress(self, now):
        """Retail missions follow leg one: arrived at AutoStore, then picked up (the pickup commits the order). One update at a time."""
        future = self.mission_future
        if future is not None:
            if not future.done():
                return
            self.mission_future, key = None, self.mission_key
            try:
                future.result()
            except Exception as error:
                self.auto_note = f"mission update failed: {error}"
                self.mission_sent.discard(key)  # sent again after the cooldown
                self._hold(("mission",) + key, now)
        if not self._auto_live():
            return
        by_load = {row.get("id"): row for row in self.remote_data.get("loads", [])}
        run = self.run_state or {}
        for job in self.ops.active:
            order = str(by_load.get(job.load, {}).get("orderId", ""))
            mission = self.missions.get(order)
            if not mission or not job.plan["route"].removesuffix(REST).endswith("/RetailToPacking"):
                continue
            for step, reached, status in (("arrived", job.index >= 1, "nav2_arrived"), ("pickup", job.released, "pickup_complete")):
                key = (job.load, status)
                if reached and key not in self.mission_sent and self.cooldown.get(("mission",) + key, 0) <= now:
                    self.mission_sent.add(key)
                    self.mission_key = key
                    payload = {"status": status, "runId": run.get("runId"), "epoch": run.get("epoch")}
                    self.mission_future = self.executor.submit(self.wms.update_mission, mission["missionId"], payload)
                    return

    def _plan_of(self, job):
        """What the scene says now about a job's route; compared with the plan it was given."""
        name = job.plan["route"].rsplit("/", 1)[-1]
        if self._is_drive(job):
            return job.plan
        return self._rest(self._plan(name.removesuffix(REST))) if name.endswith(REST) else self._plan(name)

    @staticmethod
    def _rest(plan):
        return plan if plan["route"].endswith(REST) else {
            **plan, "route": plan["route"] + REST, "goals": plan["goals"][-1:], "from": fleet_console.endpoints(plan)[0]}

    def _stands_still(self, vehicle):
        _, since = self.still.get(vehicle, (None, math.inf))
        return self.timeline.is_stopped() or self.timeline.get_current_time() - since >= STILL_SECONDS

    def _clear(self, vehicle=None, inspected=False):
        """The operator inspected a vehicle at fault. It must be measured standing still; its reservations go back. One that carries a load
        goes on with that load, from where it stands (V8 slide 18: vehicle and load location reconciled first)."""
        vehicle = vehicle or self.selected
        job = self.ops.jobs.get(vehicle)
        if not (inspected or self.verified.model.as_bool):
            raise ValueError("Look at the vehicle first: tick that it stands still and that its load is as shown")
        if not self._stands_still(vehicle):
            raise ValueError(f"{vehicle} still moves")
        rest = None
        if job and self._loaded(job) and self.timeline.is_playing():
            rest = self._rest_of(job)  # raises when there is no way on: the fault and its reservations then stay
        self.ops.clear(vehicle)
        self.out.discard(vehicle)
        from forklift_nav2.fleet_control import rearm

        rearm(vehicle)  # a forklift's command gate that timed out stays shut until somebody looked
        if not inspected:
            self.verified.model.set_value(False)
        self.status.text = f"{vehicle} is back in service"
        if rest:
            rest()
            self.status.text += f" and goes on with {job.load}"

    def _loaded(self, job):
        return job.released and not job.placed and self.carrying.get(job.load) == job.vehicle

    def _rest_of(self, job):
        """The way on for a loaded vehicle, as a call that starts it."""
        field, plan = live_field(self.stage), self._rest(job.plan)
        goal, (source, port) = plan["goals"][0], fleet_console.endpoints(plan)
        (x, y), q = goal["position"][:2], goal.get("orientation") or (0.0, 0.0, 0.0, 1.0)
        transfer = transfers.open_transfer((self.run_state or {}).get("runId", ""), job.load, source, port, job.vehicle,
                                           self.timeline.get_current_time(), job.transfer.cartons if job.transfer else ())
        if math.dist(field[job.vehicle][0], (x, y)) <= 0.35:  # it had arrived: only the placement is open

            def placed():
                job.state, job.detail, job.transfer = "Delivered to approach", "Navigation only", transfer
            return placed
        routes = None if self.network is None else self._home_leg(
            job.vehicle, (x, y, 2 * math.atan2(q[2], q[3])), field, port, either=False)[1]

        def start():
            limit = self.network and rn.loaded_speed(self.network, source, port, plan["role"])
            again = self.ops.start(job.vehicle, job.load, plan, field, routes, self._vehicles_flag("testMotion"), max_speed=limit, loaded=True)
            again.released, again.transfer = True, transfer
        return start

    # ---- disruptions (RB.9): closures, crossings, stations and vehicles out of service -------------------------------------------
    def _blocked_ports(self):
        """port -> why, for the stations the ledger keeps out of service."""
        return {s["port"]: s.get("note") or "no reason given" for s in self.remote_data.get("slots") or [] if s.get("blocked")}

    def closable_areas(self):
        """What the operator can close: the active graph's controlled areas, stations and lanes."""
        if self.network is None:
            return []
        return [*sorted(self.network.resources), *sorted(n.id for n in self.network.nodes.values() if n.kind == "port"), *sorted(self.network.edges)]

    def closure_rows(self):
        return [(name, c.kind, c.state, c.detail) for name, c in sorted(self.closures.items())]

    def close_area(self, name, kind="maintenance"):
        if self.network is None:
            raise ValueError("Areas can be closed once a route graph is active")
        if name in self.closures:
            raise ValueError(f"{name} is closed already")
        self.closures[name] = disruptions.Closure(name, kind, disruptions.boxes(self.network, name), self.timeline.get_current_time())
        self._say(f"{name}: {disruptions.KINDS[kind]} asked for; nobody new may enter")

    def open_area(self, name):
        """Release after checks (V8 slide 10): not while a vehicle stands in a closed area."""
        closure = self.closures[name]
        problem = closure.obstructed(live_field(self.stage)) if closure.state == "closed" and self.stage else ""
        if problem:
            raise ValueError(f"{problem}: move it out first")
        del self.closures[name]
        self._say(f"{name} is open again")

    def set_station(self, port, on, reason="operator"):
        """A station out of service, or back in service; the ledger keeps it, so it survives a reload."""
        def call():
            try:
                self.wms.slot_block(port, not on, "" if on else reason)
                self._say(f"{port} is {'back in' if on else 'out of'} service")
            except Exception as error:  # noqa: BLE001 - e.g. what stands there is not reconciled yet
                self._say(f"{port}: {error}")
            self.remote_at = 0.0
        self.executor.submit(call)

    def take_out(self, vehicle):
        """A vehicle fault the operator reports, or injects in a scenario (arch slide 39): it stops and keeps its load and its place."""
        job = self.ops.jobs.get(vehicle)
        if job and job.worker and job.state != "Interlocked":
            self.ops.interlock(job, "Taken out of service by the operator")
        self.out.add(vehicle)

    def bring_back(self, vehicle, inspected=False):
        job = self.ops.jobs.get(vehicle)
        if job and job.state in ("Interlocked", "Stopped"):
            self._clear(vehicle, inspected)
        self.out.discard(vehicle)

    def out_of_service(self):
        """vehicle -> why: at fault, taken out by the operator, or stopped with a load it did not deliver."""
        stopped = {j.vehicle: fleet_status.plain(j.detail) for j in self.ops.jobs.values()
                   if j.state == "Interlocked" or j.state == "Stopped" and self.carrying.get(j.load) == j.vehicle}
        return {**{v: "taken out of service by the operator" for v in self.out}, **stopped}

    def left_loads(self):
        """load -> (vehicle, port): what the last run left on a vehicle. Nobody carries it in this run and its destination stays reserved, so
        that line stands still until the operator says that it was put down there."""
        if self.stale or (self.run_state or {}).get("state") != "running":
            return {}
        ours = {j.load for j in self._open_jobs()} | set(self.carrying) | ({self.auto_busy[2].load} if self.auto_busy else set())
        kept = {s.get("loadId"): s["port"] for s in self.remote_data.get("slots") or [] if s.get("state") == "reserved"}
        return {l["id"]: (l.get("vehicle"), kept[l["id"]]) for l in self.remote_data.get("loads") or []
                if l.get("state") == "in_transit" and l["id"] in kept and l["id"] not in ours}

    def put_down(self, load):
        """The operator's button for a left load: it stands at its destination now, in the ledger and in the scene."""
        left = self.left_loads()
        if load not in left:
            raise ValueError(f"{load} is not waiting to be put down any more")
        if self.auto_busy is not None:
            raise ValueError("Another ledger request is in progress; try again when it finishes")
        vehicle, port = left[load]
        self._auto_job("put_down", lambda: self.wms.slot_placement(port, load, vehicle, self._epoch()), auto_dispatch.Action("put_down", load, port=port))

    def _restore_loads(self, loads, now):
        """A load that waits at a port keeps its place in the ledger when Isaac is closed, but not its object: make that again."""
        for load in loads or []:
            code, port = load.get("id", ""), load.get("location")
            kind = auto_dispatch.kind_of(code)
            if (load.get("state") not in ("placed", "at_shipping") or not port or kind is None or load_carry.load_prim(self.stage, code)
                    or self.cooldown.get(("restore", code), 0) > now):
                continue
            simulator, marker = self._simulator(), self._marker(port)
            if simulator is None:
                return
            try:
                simulator.restore_load(auto_dispatch.SOURCES[kind][0], code, load.get("contents") or [])
                if marker:
                    load_carry.snap_to(self.stage, code, marker)
            except (ValueError, RuntimeError) as error:
                self.auto_note = f"{code} has no object in the scene: {error}"
                self._hold(("restore", code), now)

    @staticmethod
    def closure_kind(kind):
        return disruptions.KINDS[kind]

    def _say(self, text):
        self.auto_note = text
        report = getattr(self, "_report", None)
        if report:
            report("FMS traffic", text, "info")

    def _disruptions(self, now):
        """Bring closures and outages up to date, bar their areas for new grants, and send unloaded vehicles that wait at one back to the
        dispatcher: their job is planned again over the open lanes, or stays queued with the reason. A loaded one goes round with its load, or
        waits for the area when there is no way round."""
        sim_now, blocked = self.timeline.get_current_time(), self._blocked_ports()
        elapsed, self.disrupted_at = max(0.0, sim_now - self.disrupted_at), sim_now
        self._go_round()
        for slot in self.remote_data.get("slots") or []:
            if slot["port"] in blocked and slot.get("loadId") in self.timers:
                self.timers[slot["loadId"]] += elapsed  # a fault pauses the station's timer (arch slide 39)
        if self.network is None or not (self.closures or blocked or self.ops.traffic.closed):
            return
        field, bars = live_field(self.stage) if self.stage else {}, []
        for name, closure in list(self.closures.items()):
            change = closure.update(sim_now, field, self.ops.traffic.grants)
            if change == "reopened":
                del self.closures[name]
            if change:
                self._say(f"{name} is {'open again' if change == 'reopened' else 'clear and closed'}: {disruptions.KINDS[closure.kind]}")
        bars += [(zone, None) for c in self.closures.values() for zone in c.zones()]
        for port in blocked:  # stop entry (V8 slide 18): only the vehicles on their way to that station are concerned
            heading = frozenset(j.vehicle for j in self.ops.active if not self._is_drive(j) and j.index < len(j.plan["goals"])
                                and j.plan["goals"][j.index]["port"].rsplit("/", 1)[-1] == port)
            if port in self.network.nodes and heading:
                bars += [(Zone(f"{port} (out of service)", box), heading) for box in disruptions.boxes(self.network, port)]
        self.ops.traffic.closed = tuple(bars)
        for job in [j for j in self.ops.active if j.detail.endswith("which is closed") and disruptions.KINDS["crossing"] not in j.detail
                    or self._leads_into_closed(j)]:
            if self.ops.gives_back(job):
                for kind in ("dispatch", "dispatch_transport"):
                    self._hold((kind, job.load), now)
                self.ops.note(job, "gives_way", to=job.detail)
                self.ops.cancel(job.vehicle)
            elif "(out of service)" in job.detail:
                continue  # the station it is going to: no way leads round that
            elif self._loaded(job) and (job.state == "Moving" or self._stands_still(job.vehicle)) and self.cooldown.get(("reroute", job.vehicle), 0) <= now:
                self._hold(("reroute", job.vehicle), now, YIELD_COOLDOWN_SECONDS)
                try:
                    self._rest_of(job)
                except ValueError:
                    continue  # no way round
                self.ops.note(job, "reroutes", reason=job.detail)
                self.ops.cancel(job.vehicle)
                job.rerouting = True
                self._say(f"{job.vehicle} takes the way round a closed area with {job.load}")

    def _leads_into_closed(self, job):
        """Whether a vehicle under way has a lane closed for maintenance ahead, beyond what it is already granted."""
        if job.state != "Moving" or job.stretch is None:
            return False
        rest = job.stretch.at[max(job.until - 1, 0):]
        return any(zone.intersects(a, b, job.radius) for c in self.closures.values() if c.kind == "maintenance"
                   for zone in c.zones() if not zone.intersects(rest[0], rest[0], job.radius)  # in it already: it drives out
                   for a, b in zip(rest, rest[1:]))

    def _go_round(self):
        """The worker confirmed the stop of a loaded vehicle that takes another way: it goes on from where it stands."""
        for job in [j for j in self.ops.jobs.values() if j.rerouting and j.state == "Cancelled" and not j.worker]:
            job.rerouting = False
            try:
                self._rest_of(job)()
            except ValueError as error:  # the lanes changed meanwhile: the operator sends it on (Disruptions > Inspected: go on)
                job.state, job.detail = "Stopped", str(error)

    def _sense(self):
        """Every tenth of a second of simulation time, tell each vehicle with a job what stands around it: anything solid that is not on
        the map, and the other vehicles. One that gets no scan stops by itself (`obstacles.Watch`)."""
        jobs = [j for j in self.ops.active if j.state not in ("Interlocked", "Finishing", "Stopped")]
        if not self.ops.detection or not jobs or not self.stage or not self.timeline.is_playing():
            self.ops.sensing = set()
            return
        from forklift_nav2 import obstacles

        now = self.timeline.get_current_time()
        if self.sensed_at is not None and 0 <= now - self.sensed_at < 1 / obstacles.Limits.from_baseline().scan_rate - 1e-6:
            return
        self.sensed_at, sensing = now, set()
        try:
            field, space = live_field(self.stage), self._free_space_map()
            robots = {str(target): record.GetName() for record in self.stage.GetPrimAtPath(VEHICLES).GetChildren()
                      for target in record.GetRelationship("warehouse:robot").GetTargets()}
            self._raycast = self._raycast or obstacles.physx_raycast()
            for j in jobs:
                heading = chassis_heading(self.stage, j.vehicle)
                if heading is None or j.vehicle not in field:
                    continue
                pose = [*field[j.vehicle][0], heading]
                hits = obstacles.scan(pose, j.radius, {v: at for v, at in field.items() if v != j.vehicle}, self._raycast,
                                      lambda x, y: space is not None and not space(x, y, ON_MAP), robots, j.vehicle, floor=chassis_floor(self.stage, j.vehicle))
                j.worker.send("scan", pose=pose, hits=[[beam, round(metres, 3), name] for beam, metres, name in hits])
                sensing.add(j.vehicle)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError, AttributeError) as error:
            self.auto_note = f"obstacle scan: {error}"
        self.ops.sensing = sensing

    def _tick(self, _event):
        if not self.built:
            return
        self._carry_loads()
        self._sense()
        now = time.monotonic()
        if now < self.next_update:
            return
        self.next_update = now + .3
        field, unavailable, lost = {}, "Stage changed or simulation clock stopped", []
        try:
            self._poll_remote(now)
            self._poll_slot()
            stage = self.usd.get_stage()
            if stage != self.stage:
                self._discover()
            if self.ops.active and self.stage == self.mission_stage and self.timeline.is_playing():
                from forklift_nav2.fleet_control import commissioned_fleet_ids

                zones = self._zones(stage)
                if zones != self.zones:
                    raise ValueError("Traffic zones changed during dispatch")
                controls = commissioned_fleet_ids(stage)
                field = live_field(stage)
                for j in self.ops.active:
                    if j.state in ("Interlocked", "Finishing", "Stopped"):
                        continue
                    if j.vehicle not in controls:
                        lost.append((j, "Its controls are off: no command reached its wheels for a while, or they were removed"))
                    elif j.vehicle not in field:
                        lost.append((j, "The scene no longer says where it is"))
                    elif field[j.vehicle][1] != j.radius:
                        lost.append((j, f"Its loaded radius changed from {j.radius} to {field[j.vehicle][1]} during the job"))
                    elif self._plan_of(j) != j.plan:
                        lost.append((j, "Its route or commissioning data changed in the scene"))
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            field, unavailable = {}, str(error)
            self.status.text = unavailable
        for j, why in lost:  # the vehicle at fault stops, the others go on (architecture slide 32)
            self.ops.interlock(j, why)
        if not self._halted():  # else the jobs wait as they are: Resume goes on with them, a clock set back to zero ends them
            self.ops.poll(field, self.zones, unavailable)
        for job in self.ops.jobs.values():
            if job.state == "Stopped":
                self.failures[job.vehicle] = job.detail
            elif job.state == "Moving":
                self.failures.pop(job.vehicle, None)
            if self._free(job):
                self.free_since.setdefault(job.vehicle, self.timeline.get_current_time())
            else:
                self.free_since.pop(job.vehicle, None)
            for status in transfers.follow(job, self.timeline.get_current_time()):  # the slide 14 record, one Kit log line per step
                carb.log_info(f"[warehouse.fms] transfer {job.transfer.label()} {status}")
                if status == "held":
                    self.ops.tell(job, f"transfer {job.transfer.id} held: {job.transfer.reason}", "error")
        try:
            self._manage_workers(now)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.worker_at = now + 30.0
            self.auto_note = f"worker start: {error}"
        self._advance_battery(field)
        try:
            self._poll_route_tests()
            self._poll_activation(now)
            self._renew_stacks()
            self._advance_drives(now)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.status.text = f"Route activation: {error}"
        try:
            self._disruptions(now)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.auto_note = f"Closures: {error}"
        try:
            self._charge(now)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.auto_note = f"Charging: {error}"
        try:
            self._assign(now)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.status.text = f"Queue: {error}"
        try:
            self._yield_idle(now, field)
            self._go_home(now)
            self._auto(now)
            self._handoffs(now)
            self._mission_progress(now)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.auto_note = str(error)
        try:
            if now >= self.view_at and self.stage is not None:
                from forklift_nav2.fleet_view import write_status

                self.view_at = now + 1.0
                self.view_executor.submit(write_status, self.view_status(now))
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.auto_note = f"Fleet view: {error}"
        try:
            self._display(field)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, ImportError) as error:
            self.status.text = f"Fleet display unavailable: {error}"

    def _display(self, field):
        from pxr import UsdGeom

        poses = {v: item[0] for v, item in field.items()}
        stage = self.stage
        ready_roles = set()
        stops = []
        for vehicle, role in VEHICLE_ROLES.items():
            record = stage.GetPrimAtPath(f"{VEHICLES}/{vehicle}") if stage else None
            approved = record and record.GetAttribute("warehouse:dispatchReady").Get() is True
            job = self.ops.jobs.get(vehicle)
            if approved and self.selected in (None, vehicle) and not (job and job.worker):
                ready_roles.add(role)
            self.rows[vehicle].text = f"{role}  |  " + (f"{job.load}: {job.state}" if job else
                "Not in scene" if not record else "Dispatch approved" if approved else "Not commissioned")
            if record and vehicle not in poses and self.timeline.is_stopped():
                targets = record.GetRelationship("warehouse:robot").GetTargets()
                rig = stage.GetPrimAtPath(targets[0]) if len(targets) == 1 else None
                if rig:
                    poses[vehicle] = tuple(UsdGeom.XformCache().GetLocalToWorldTransform(rig).ExtractTranslation())[:2]
            elif record and vehicle not in poses and self.timeline.is_playing() and self.visible:
                xy = chassis_position(record)
                if xy is not None:
                    poses[vehicle] = xy
        mission = stage.GetPrimAtPath(f"{MISSIONS}/{self._route_id()}") if stage else None
        ports_ready = False
        if mission:
            ports = [mission.GetRelationship("warehouse:" + side).GetTargets() for side in ("source", "destination")]
            self.journey.text = "  ->  ".join(p[0].name if len(p) == 1 else "Unbound" for p in ports)
            ports_ready = all(len(p) == 1 and stage.GetPrimAtPath(p[0]) and
                              stage.GetPrimAtPath(p[0]).GetAttribute("warehouse:dockingValidated").Get() is True for p in ports)
            cache = UsdGeom.XformCache()
            for label, paths in zip(("Source", "Destination"), ports):
                if len(paths) == 1 and (prim := stage.GetPrimAtPath(paths[0])):
                    stops.append((label, cache.GetLocalToWorldTransform(prim).ExtractTranslation()[:2]))
            if not ports_ready:
                self.journey.text += "  |  Docking not approved"
        else:
            self.journey.text = "No matching route in this scene"
        job = self.ops.jobs.get(self.selected)
        self.check_button.enabled = bool(mission)
        self.rig_button.enabled = bool(self.selected and stage and stage.GetPrimAtPath(f"{VEHICLES}/{self.selected}"))
        self.dispatch_button.enabled = bool(ports_ready and mission.GetAttribute("warehouse:role").Get() in ready_roles
                                            and self.timeline.is_playing() and self.load.model.as_string.strip())
        self.release_button.enabled = bool(job and job.index == 1 and job.state in ("Planning", "Waiting") and not job.released)
        self.placed_button.enabled = bool(job and self._awaits_placement(job))
        self.replan_button.enabled = bool(job and job.state == "Waiting")
        self.cancel_button.enabled = bool(job and job.worker and job.state in ("Planning", "Waiting", "Moving"))
        self.clear_button.enabled = bool(job and not job.worker and job.state in ("Interlocked", "Stopped") and self.verified.model.as_bool)
        if job:
            command = f"  |  command {job.command['state']}" if job.command else ""
            self.selection.text = f"{job.vehicle}  |  {job.state}{command}  |  {job.detail}"
        self._show_fleet_state()
        if self.map and self.visible:
            signature = (tuple(sorted((v, round(p[0], 1), round(p[1], 1)) for v, p in poses.items())),
                         tuple(sorted((j.vehicle, j.state) for j in self.ops.jobs.values())), tuple(stops), self.revision and self.revision.get("number"))
            if signature != getattr(self, "map_signature", None):
                self.map_signature = signature
                image = self.map.render(poses, self.zones, self.ops.jobs.values(), stops, self.network)
                self.provider.set_bytes_data(list(image.tobytes()), list(image.size))

    def _show_fleet_state(self):
        now = time.monotonic()
        self.activate_button.enabled = bool(self.route_drafts) or self.activation is not None
        if self.route_drafts:
            self.activate_button.text = f"Request activation (revision {self.route_drafts[0]['number']})"
        if self.activation is not None:
            self.activate_button.text = f"Cancel activation (revision {self.activation['number']})"
        if self.revision:
            check = (self.revision.get("validation") or {})
            self.revision_label.text = (f"Route revision {self.revision['number']} active  |  {self.revision['nodes']} nodes, "
                                        f"{self.revision['edges']} lanes, {len(self.zones)} controlled areas  |  "
                                        f"validated: {'yes' if check.get('passed') else 'no'}")
            self.revision_pill.set(f"Revision {self.revision['number']} active", True)
        else:
            reason = self.remote_error or ("WMS extension or API URL not available" if self.wms is None or not self._api_url()
                                           else "no revision has been activated")
            self.revision_label.text = f"Route revision: none ({reason}). Nav2 plans freely and the authored traffic zones apply."
            self.revision_pill.set("No active revision", False)
        rows = fleet_console.queue_rows(self.queue, now, self.policy, self.queue_notes)
        self.queue_label.text = "Queue:\n" + "\n".join(rows) if rows else "Queue: empty"
        if self.auto_note:
            self.queue_label.text += f"\nAuto: {self.auto_note}"
        held = fleet_console.held_rows(self.ops.traffic.grants, self.ops.jobs.values())
        self.held_label.text = "Held resources:\n" + "\n".join(held) if held else "Held resources: none"

    def on_shutdown(self):
        from warehouse_ui import hub

        hub.unregister("FMS", self)
        self.update = None
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.view_executor.shutdown(wait=False, cancel_futures=True)
        for job in self.ops.active:
            self.ops.interlock(job, "FMS shutting down")
        deadline = time.monotonic() + 4
        while self.ops.active and time.monotonic() < deadline:
            self.ops.poll({}, self.zones)
            time.sleep(.025)
        if self.ops.active or self.ops.traffic.grants:
            if self.usd.get_stage() == self.mission_stage:
                self.timeline.pause()
            carb.log_error("[warehouse.fms] Verify all ROS goals terminal and robots stopped before restarting FMS.")
        for job in self.ops.active:
            job.worker.close()
        self.ops.close_all()
        self.built = False
