"""One namespaced Nav2 stack per fleet vehicle. Pure Python: the ROS side runs in config/fleet_nav2_launch.py."""

import collections
import math
from pathlib import Path
import queue
import time

from .baseline import motion
from .coarse_map import corridor_map
from .fleet_roster import ROLES, ROOT
from .fleet_view import write_plan

FLEET = "/World/Fleet"
LOG_LINES = 25
START_TIMEOUT_SECONDS, MAX_RESTARTS = 240.0, 1
STAGGER_SECONDS = 6.0
SCRIPT = Path(__file__).resolve().parents[1] / "config" / "fleet_nav2_launch.py"
RVIZ_SCRIPT = SCRIPT.with_name("fleet_rviz.py")  # one RViz for the fleet: floor plan, vehicles, their paths and the AMR camera feeds
RVIZ_CONFIG = SCRIPT.with_name("fleet.rviz")
ESTIMATED_RADIUS = {"pallet": 1.94, "carton": 0.8, "trolley": 1.4}  # scene envelopes (incl. margin); used until commissioning measures loadedRadius


def _map_path(stage):
    fleet = stage.GetPrimAtPath(FLEET)
    asset = fleet.GetAttribute("warehouse:map").Get() if fleet else None
    if not asset:
        raise ValueError(f"{FLEET} has no warehouse:map; the fleet Nav2 map is missing")
    path = Path(getattr(asset, "resolvedPath", "") or getattr(asset, "path", str(asset)))
    if not path.is_file():
        raise ValueError(f"The fleet Nav2 map file does not exist: {path}")
    return str(path)


FORKLIFT_LIMIT = 3.0  # m/s, as the forklift command gate (control.FORKLIFT_LIMIT)


def speed_for(role, cruise, forklift):
    """A vehicle's Nav2 cruise speed: its type's unloaded speed from the parameter baseline (V8 slide 16), unless a run overrides it
    (`cruise` for every vehicle, `forklift` for forklifts); a forklift never exceeds what its command gate accepts."""
    if role != "pallet":
        return cruise or motion(role)["speed"]
    return min(forklift or cruise or motion(role)["speed"], FORKLIFT_LIMIT)


TEST_SPEED, TEST_FORKLIFT_SPEED = 3.0, 2.5  # m/s, the dry-run speeds of 2026-12-17


def motion_for(role, cruise, forklift, test=False):
    """The speed for a vehicle's Nav2 stack: the slide value, except in tests and dry runs, which run fast (owner, 2026-12-21). Not the
    slide's acceleration: see ax_max in nav2.yaml."""
    if test:
        return {"speed": speed_for(role, cruise or TEST_SPEED, forklift or TEST_FORKLIFT_SPEED)}
    return {"speed": speed_for(role, cruise, forklift)}


def drive_for(role):
    """Pallet AGVs drive on the guided route-graph controller (RB.4, architecture slide 51); AMRs on Nav2 with MPPI."""
    return "guided" if role == "pallet" else "diff"


def spec_for(stage, vehicle_id):
    record = stage.GetPrimAtPath(f"{ROOT}/{vehicle_id}")
    if not record:
        raise ValueError(f"Vehicle {vehicle_id} has no record under {ROOT}")
    role = ROLES.get(vehicle_id) or record.GetAttribute("warehouse:role").Get()
    if role not in ESTIMATED_RADIUS:
        raise ValueError(f"Vehicle {vehicle_id} has an unknown role: {role}")
    measured = record.GetAttribute("warehouse:loadedRadius").Get()
    usable = isinstance(measured, (int, float)) and math.isfinite(measured) and measured > 0
    return {
        "vehicle": vehicle_id,
        "namespace": vehicle_id.lower(),
        "map": _map_path(stage),
        "radius": float(measured) if usable else ESTIMATED_RADIUS[role],
        "role": role,
        "drive": drive_for(role),
    }


def _spawn(script, arguments):
    from .process import RosProcess

    return RosProcess(script, arguments, messages=True)


class FleetStacks:
    def __init__(self, spawn=None, coarsen=None, clock=time.monotonic, stagger=STAGGER_SECONDS, report=None):
        self._spawn = spawn or _spawn
        self._report = report  # report(source, text, level=None): every stack line and failure goes to the Simulator's Logs tab
        self._coarsen = coarsen  # maps a map.yaml path to the (coarser) one the stacks plan on
        self._clock = clock
        self._stagger = stagger
        self._processes = {}
        self._pending = collections.deque()  # specs waiting for their staggered launch
        self._last_launch = None
        self._launched = {}  # vehicle -> [spec, launch time, restarts]
        self._logs = {}  # vehicle -> the last few lines the stack printed
        self._state = {}  # vehicle -> 'starting' | 'running' (Nav2 active) | 'failed: <message>'
        self._view = None  # the fleet RViz process, while its window is open

    def recent_logs(self, vehicle):
        return list(self._logs.get(vehicle, ()))

    def _launch(self, spec):
        map_path = self._coarsen(spec["map"]) if self._coarsen else spec["map"]
        if spec.get("corridor"):  # keep-out: this vehicle's Nav2 sees everything outside its lanes as occupied (V8 slide 08)
            map_path = corridor_map(map_path, spec["corridor"], spec["namespace"])
        arguments = ["--vehicle", spec["namespace"], "--map", map_path, "--radius", str(spec["radius"]), "--drive", spec["drive"]]
        if "speed" in spec:
            arguments += ["--speed", str(spec["speed"])]
        if spec.get("monitor"):
            arguments += ["--monitor"]
        return self._spawn(str(SCRIPT), arguments)

    def start(self, specs):
        for spec in specs:
            vehicle = spec["vehicle"]
            if vehicle in self._processes or any(p["vehicle"] == vehicle for p in self._pending):
                continue
            self._pending.append(spec)
            self._state[vehicle] = "starting"
        self._launch_pending()

    def _launch_pending(self):
        """Bringing up five Nav2 stacks at once on a busy machine starves them all, so launch them one `stagger` seconds apart."""
        now = self._clock()
        while self._pending and (self._last_launch is None or now - self._last_launch >= self._stagger):
            spec = self._pending.popleft()
            vehicle = spec["vehicle"]
            try:
                self._processes[vehicle] = self._launch(spec)
            except Exception as error:
                self._fail(vehicle, str(error))
                continue
            self._launched[vehicle] = [spec, now, 0]
            self._last_launch = now

    def fail(self, vehicle, message):
        """Record a vehicle that could not be configured (no process was started)."""
        if vehicle not in self._processes:
            self._fail(vehicle, message)

    def _close(self, vehicle):
        process = self._processes.pop(vehicle)
        try:
            process.close()
        except Exception as error:
            return str(error)
        return None

    def stop_one(self, vehicle):
        """Stop one vehicle's stack; the FMS starts it again when it needs the vehicle."""
        self._pending = collections.deque(spec for spec in self._pending if spec["vehicle"] != vehicle)
        if vehicle in self._processes:
            self._close(vehicle)
        self._launched.pop(vehicle, None)
        self._state.pop(vehicle, None)

    def open_view(self, stage):
        """Open the fleet RViz window (once); it closes with the stacks or when the operator closes it."""
        if self._view is None:
            path = _map_path(stage)
            plan = write_plan(stage, self._coarsen(path) if self._coarsen else path)
            self._view = self._spawn(str(RVIZ_SCRIPT), ["--config", str(RVIZ_CONFIG), "--plan", plan])

    def _poll_view(self):
        while self._view is not None:
            try:
                event = self._view.events.get_nowait()
            except queue.Empty:
                return
            if event.get("event") == "exit":
                self._close_view()
            elif event.get("event") == "log" and self._report is not None:
                try:
                    self._report("Fleet RViz", str(event.get("message", ""))[:300], None)
                except Exception:
                    pass  # the log view must never break the stacks

    def _close_view(self):
        view, self._view = self._view, None
        if view is not None:
            try:
                view.close()
            except Exception:
                pass

    def stop(self):
        self._close_view()
        for vehicle in list(self._processes):
            self._close(vehicle)
        self._pending.clear()
        self._last_launch = None
        self._launched.clear()
        self._state.clear()

    def _restart_if_stalled(self, vehicle):
        """A stack that never becomes active (hung in discovery or activation) is restarted, then failed."""
        _, launched, restarts = self._launched[vehicle]
        if self._state.get(vehicle) != "starting" or self._clock() - launched < START_TIMEOUT_SECONDS:
            return
        self._close(vehicle)
        if restarts >= MAX_RESTARTS:
            self._fail(vehicle, f"Nav2 was not active within {START_TIMEOUT_SECONDS:g} s after {restarts} restart(s)")
            return
        self._relaunch(vehicle)

    def _relaunch(self, vehicle):
        spec, _, restarts = self._launched[vehicle]
        try:
            self._processes[vehicle] = self._launch(spec)
        except Exception as error:
            self._fail(vehicle, str(error))
            return
        self._launched[vehicle] = [spec, self._clock(), restarts + 1]
        self._state[vehicle] = "starting"

    def poll(self):
        self._poll_view()
        self._launch_pending()
        for vehicle, process in list(self._processes.items()):
            while vehicle in self._processes:
                try:
                    event = process.events.get_nowait()
                except queue.Empty:
                    break
                kind = event.get("event")
                if kind == "log":
                    line = str(event.get("message", ""))
                    self._logs.setdefault(vehicle, collections.deque(maxlen=LOG_LINES)).append(line[:200])
                    self._tell(vehicle, line)
                elif kind == "active":
                    self._state[vehicle] = "running"
                elif kind in ("startup_failed", "exit"):
                    if kind == "startup_failed":
                        message = event.get("message") or "Nav2 startup failed"
                    else:
                        message = f"Nav2 exited unexpectedly (code {event.get('code')})"
                    self._close(vehicle)
                    ran = self._state.get(vehicle) == "running"
                    self._fail(vehicle, message)
                    if ran and self._launched[vehicle][2] < MAX_RESTARTS:
                        self._relaunch(vehicle)
            if vehicle in self._processes:
                self._restart_if_stalled(vehicle)

    def _tell(self, vehicle, text, level=None):
        if self._report is not None:
            try:
                self._report(f"{vehicle} Nav2", text, level)
            except Exception:
                pass  # the log view must never break the stacks

    def _fail(self, vehicle, message):
        self._state[vehicle] = f"failed: {message}"
        self._tell(vehicle, f"Nav2 stack failed: {message}", "error")

    def snapshot(self, vehicles=(), idle="stopped"):
        """Per-vehicle state; `vehicles` lists IDs that appear as `idle` ('stopped', or 'standby' while the FMS starts them on demand)
        when no stack was started for them."""
        return {**{vehicle: idle for vehicle in vehicles}, **self._state}
