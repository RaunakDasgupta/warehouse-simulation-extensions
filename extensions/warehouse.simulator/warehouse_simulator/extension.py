"""Native Isaac Sim extension for the AutoStore-to-Nova-Carter mission.

Every visible movement is authored into the live USD stage from Isaac Sim's update
event stream.  The WMS is only a control/telemetry client; it does not animate the
carton or robot in the browser.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import os
import queue
import sys
import tempfile
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import carb
import omni.ext
import omni.kit.app
import omni.timeline
import omni.ui as ui
import omni.usd
from pxr import Gf, Sdf, Usd, UsdGeom


SIM_STEP = 1.0 / 30.0  # simulated seconds per Kit frame
CLOCK_SECONDS = 2.0  # how long Isaac's clock must stand before an open run counts as paused or stopped from outside: play() takes a few frames


def fix_sim_step(dt=SIM_STEP):
    """Advance simulation time by exactly dt every frame, however long the frame takes, and no faster than real time.
    Without it a slow frame advanced sim time by up to 2 s at once, past the forklifts' 0.5 s command timeout, and both
    forklifts interlocked (workstation dry run, 2026-12-15). Same settings Isaac's SimulationContext uses."""
    try:
        from omni.kit.loop import _loop
    except ImportError:  # not inside Isaac Sim (tests, bare Kit)
        return False
    settings = carb.settings.get_settings()
    settings.set_bool("/app/player/useFixedTimeStepping", False)  # the timeline takes the loop's dt
    settings.set_bool("/app/runLoops/main/rateLimitEnabled", True)
    settings.set_int("/app/runLoops/main/rateLimitFrequency", round(1.0 / dt))
    runner = _loop.acquire_loop_interface()
    runner.set_manual_step_size(dt)
    runner.set_manual_mode(True)
    return True
from forklift_nav2.runtime import VehicleRuntime
from forklift_nav2.process import RosProcess
import warehouse_fms
from warehouse_fms import FmsDispatch
from warehouse_stations.runtime import StationRuntime
from warehouse_stations.workflow import StationWorkflow
from warehouse_wms import service as wms_service


def _load_sibling(filename, module_name):
    # Loaded by path so the modules also work when this file is imported outside its package.
    spec = importlib.util.spec_from_file_location(module_name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


run_control = _load_sibling("run_control.py", "warehouse_simulator_run_control")
load_spawn = _load_sibling("load_spawn.py", "load_spawn")  # station_flow imports it by this name
station_flow = _load_sibling("station_flow.py", "station_flow")
setup_view = _load_sibling("setup_view.py", "warehouse_simulator_setup_view")
route_editor = _load_sibling("route_editor.py", "warehouse_simulator_route_editor")
route_workspace = _load_sibling("route_workspace.py", "warehouse_simulator_route_workspace")
route_schematic = _load_sibling("route_schematic.py", "warehouse_simulator_route_schematic")
lidar_guard = _load_sibling("lidar_guard.py", "warehouse_simulator_lidar_guard")
sim_commissioning = _load_sibling("sim_commissioning.py", "warehouse_simulator_sim_commissioning")

TABS = ("Setup", "Orders & inventory", "Fleet", "Stations", "Run & results")  # the approved wireframe's top tabs (deck slides 74-87)

EXTENSION_TITLE = "Warehouse Simulator"


def discover_fleet(stage):
    """Describe composed records, not station capacity or live ROS status."""
    def children(group):
        prim = stage.GetPrimAtPath("/World/Fleet/" + group)
        return prim.GetChildren() if prim else []

    def targets(prim, field):
        rel = prim.GetRelationship("warehouse:" + field)
        return [str(p) for p in rel.GetTargets()] if rel else []

    def attribute(prim, field):
        attr = prim.GetAttribute("warehouse:" + field)
        return attr.Get() if attr else None

    def flag(value):
        return ("yes" if value else "no") if type(value) is bool else "not authored"

    def binding(prim, name):
        paths = targets(prim, name)
        if len(paths) != 1:
            return "Missing or ambiguous binding"
        target = stage.GetPrimAtPath(paths[0])
        return paths[0] if target and target.IsActive() and target.IsDefined() else f"{paths[0]} (unresolved)"

    routes = children("Missions")
    sources = {p for route in routes for p in targets(route, "source")}
    destinations = {p for route in routes for p in targets(route, "destination")}
    records = []
    for port in children("Ports"):
        path = str(port.GetPath())
        spawn = attribute(port, "allowsNewLoad")
        roles = []
        if path in sources:
            roles.append("Source release" if spawn is True else "Existing-load handoff" if spawn is False else "Source")
        if path in destinations:
            roles.append("Delivery")
        records.append(("Port", path, f"Use: {', '.join(roles) or 'No bound leg'}\n"
                        f"Allows new load: {flag(spawn)}   |   Docking validated: "
                        f"{flag(attribute(port, 'dockingValidated'))}\nStation: {binding(port, 'station')}\n"
                        "This is a vehicle approach marker, not a load placement or occupancy reading."))
    for vehicle in children("Vehicles"):
        records.append(("Vehicle", str(vehicle.GetPath()), f"Role: {attribute(vehicle, 'role') or 'not authored'}"
                        f"   |   Namespace: {attribute(vehicle, 'rosNamespace') or 'not authored'}\n"
                        f"Robot: {binding(vehicle, 'robot')}\n"
                        f"Dispatch approval authored: {flag(attribute(vehicle, 'dispatchReady'))}"))
    return records


class WarehouseSimulatorExtension(omni.ext.IExt):
    """Drive the real USD prims and publish their actual poses to the WMS."""

    _lane_note = None  # _lane_file_note(), read once per session
    _check_lane_file = False  # the start under way has not looked yet whether an update brought new lanes
    _use_draft = False  # the start under way has to put the draft of Setup > Routes in use, not only the lanes that are active
    _overview_elapsed = 0.0
    _run_started = None  # the run whose robots were set up and set going in this session
    _clock_at = 0.0  # Isaac's clock at the last look
    _clock_stood, _clock_shown = 0.0, ""  # seconds Isaac's clock has stood during an open run; what the header says about it

    def on_startup(self, ext_id: str) -> None:
        self._ext_id = ext_id
        self._settings = carb.settings.get_settings()
        self._usd = omni.usd.get_context()
        self._timeline = omni.timeline.get_timeline_interface()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="warehouse-isaac")
        self._reports: list[Future[Any]] = []
        self._worker: RosProcess | None = None
        self._finishing = False
        self._update_sub = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
            self._on_update, name="warehouse.simulator.update"
        )
        self._log_hook, self._logs_elapsed = None, 0.0
        try:  # every Kit warning/error from the warehouse extensions, and every error from anything, goes to the Logs tab
            from warehouse_ui import logs as warehouse_logs

            self._log_hook = carb.logging.acquire_logging().add_logger(warehouse_logs.carb_listener)
        except Exception as error:
            carb.log_warn(f"[warehouse.simulator] Logs tab gets only Nav2 and FMS reports; Kit log hook unavailable: {error}")
        self._stage_event_sub = self._usd.get_stage_event_stream().create_subscription_to_pop(
            self._on_stage_event, name="warehouse.simulator.stage"
        )
        self._stage: Usd.Stage | None = None
        self._config: dict[str, Any] = {}
        self._mission: dict[str, Any] | None = None
        self._elapsed = 0.0
        self._running = False
        self._paused = False
        self._ready = False
        self._poll_elapsed = 0.0
        self._pose_update_elapsed = 0.0
        self._poll_future: Future[Any] | None = None
        self._nav_future: Future[Any] | None = None
        self._worker_failed = False
        self._awaiting_nav2 = False
        self._ros_mode = False
        self._update_failed = False
        self._expected_scene_name = ""
        self._scene_path: Path | None = None
        self._last_status = "initializing"
        self._fleet_scene = False
        self._run: dict[str, Any] | None = None
        self._run_error: str | None = None
        self._run_future: Future[Any] | None = None
        self._run_pending = "refresh"
        self._run_notice = None
        self._run_elapsed = 99.0
        self._starting: set[str] | None = None  # the steps this press of Start already tried; None when no start is under way
        self._saved_revision: tuple[int, str] | None = None  # (number, network hash) of the newest save, until the ledger read shows it
        self._slots: list[dict[str, Any]] = []
        self._loads: list[dict[str, Any]] = []
        self._slots_synced = False
        self._station_error: str | None = None
        self._station_future: Future[Any] | None = None
        self._station_elapsed = 99.0
        self._spawn: dict[str, Any] | None = None
        self._spawn_message = ""
        self._draft = None
        self._route_outcome = None
        self._route_history: list[dict[str, Any]] = []
        self._route_future: Future[Any] | None = None
        self._route_job = ""
        self._route_message = ""
        self._route_step = self._route_name = None  # Setup > Routes: None is the library (R01), else the editor step (R02A-R08)
        self._route_selected = 0
        self._active_revision: dict[str, Any] | None = None  # the ledger's active route revision, with its network
        self._configuration: dict[str, Any] | None = None  # the newest saved setup, which a reload restores
        self._configurations: list[dict[str, Any]] = []
        self._setup_page, self._fleet_page = "Overview", "Dispatch & traffic"
        self._wms = wms_service.require(self._api_url)  # the extensions' ledger (WAREHOUSE_LEDGER_URL); without it each call says so
        from warehouse_ui import hub

        hub.register("Simulator", self)
        self._fms = FmsDispatch()
        self._vehicles = VehicleRuntime(self)
        self._stations = StationRuntime(self)
        self._window: ui.Window | None = None
        self._status_label: ui.Label | None = None
        self._progress_label: ui.Label | None = None
        self._build_ui()
        self._load_task = asyncio.ensure_future(self._load_stage())
        carb.log_info("[warehouse.simulator] Simulation extension started")

    def on_shutdown(self) -> None:
        from warehouse_ui import hub

        hub.unregister("Simulator", self)
        if getattr(self, "_log_hook", None) is not None:
            try:
                carb.logging.acquire_logging().remove_logger(self._log_hook)
            except Exception:
                pass
            self._log_hook = None
        self._stop_fleet()
        if self._worker:
            self._cancel_worker()
        self._update_sub = None
        self._stage_event_sub = None
        if self._load_task and not self._load_task.done():
            self._load_task.cancel()
        self._load_task = None
        if self._executor:
            self._executor.shutdown(wait=False, cancel_futures=True)
        self._window = None
        self._stage = None

    def _cancel_worker(self) -> None:
        worker, self._worker = self._worker, None
        if worker is None:
            return
        if worker.process.poll() is not None:
            worker.close()
            self._timeline.pause()
            return
        try:
            worker.send("cancel")
        except (BrokenPipeError, OSError, RuntimeError) as error:
            carb.log_warn(f"[warehouse.simulator] Carter cancellation request: {error}")
        asyncio.ensure_future(self._await_worker_shutdown(worker))

    async def _await_worker_shutdown(self, worker: RosProcess) -> None:
        deadline = time.monotonic() + 35
        try:
            while worker.process.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
            if worker.process.poll() not in (0, 1, 130):
                carb.log_error("[warehouse.simulator] Carter shutdown unconfirmed; inspect Nav2 before resuming")
        finally:
            self._timeline.pause()
            worker.close()

    def _build_ui(self) -> None:
        # The Kit widgets load here, not at import, so the plain-Python logic stays importable without Kit.
        self._view = _load_sibling("window.py", "warehouse_simulator_window")
        self._setup_view, self._run_control, self._route_editor, self._load_spawn = setup_view, run_control, route_editor, load_spawn
        self._route_workspace, self._route_schematic = route_workspace, route_schematic
        self._routes_view = _load_sibling("routes_view.py", "warehouse_simulator_routes_view")
        self._disruptions_view = _load_sibling("disruptions_view.py", "warehouse_simulator_disruptions_view")
        self._results_view = _load_sibling("results_view.py", "warehouse_simulator_results_view")
        self._fleet_details = SimpleNamespace(text="")
        self._view.build(self, EXTENSION_TITLE, TABS)

    def _open_prepared_scene(self) -> None:
        if self._scene_path is not None and not (self._load_task and not self._load_task.done()):
            asyncio.ensure_future(self._usd.open_stage_async(str(self._scene_path)))
            self._set_ui(f"Opening {self._scene_path.name}…", "")

    def _rebuild_footer(self) -> None:
        frame = getattr(self, "_footer_frame", None)
        if frame is not None:
            frame.rebuild()

    async def _load_stage(self) -> None:
        try:
            await self._prepare_stage()
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            self._set_ui(f"Mission setup failed: {error}", "0%")
            carb.log_error(f"[warehouse.simulator] Mission setup failed: {error}")

    async def _prepare_stage(self) -> None:
        configured_scene = self._settings.get_as_string("/exts/warehouse.simulator/scenePath")
        configured_config = self._settings.get_as_string("/exts/warehouse.simulator/configPath")
        self._set_ui("Loading Final_Assembly.usd...", "0%")
        default_scene = "Final_Assembly.usd"
        current_stage = self._usd.get_stage()
        attach = self._settings.get_as_bool("/exts/warehouse.simulator/attachToCurrentStage")
        current_path = Path(current_stage.GetRootLayer().realPath) if current_stage else None
        if configured_scene:
            scene_path = Path(configured_scene).resolve(strict=True)
        elif attach and current_path and current_path.name.lower() == default_scene.lower():
            scene_path = current_path
        else:
            scene_path = Path(__file__).resolve().parents[1] / default_scene
            # It composes the 767 MB warehouse, which is not in git; without it USD opens an empty scene and only logs a warning.
            warehouse = scene_path.parents[1] / "warehouse.vehicles" / "scenes" / default_scene
            if not warehouse.is_file() or warehouse.stat().st_size < 1_000_000:  # git without LFS leaves a small text file in its place
                raise FileNotFoundError("warehouse.vehicles/scenes/Final_Assembly.usd is missing or was not downloaded: close Isaac, run "
                                        "`git lfs pull` in the project folder and start again")
        self._scene_path = scene_path.resolve()
        self._expected_scene_name = scene_path.name.lower()
        self._config_path = (Path(configured_config) if configured_config else
                             Path(__file__).resolve().parents[1] / "config" / "fulfillment_mission.json")
        deadline = time.monotonic() + 120
        while True:
            current_stage = self._usd.get_stage()
            if attach and current_stage and Path(current_stage.GetRootLayer().realPath) == self._scene_path:
                self._stage = current_stage
                break
            ok, error = await self._usd.open_stage_async(str(scene_path.resolve()))
            if ok:
                self._stage = self._usd.get_stage()
                break
            if error != "UsdContext busy" or time.monotonic() >= deadline:
                raise RuntimeError(f"Could not open {scene_path}: {error}")
            await asyncio.sleep(0.5)
        if self._stage is None:
            self._set_ui("Scene load failed", "0%")
            carb.log_error(f"[warehouse.simulator] Could not open {scene_path}")
            return
        # Runtime references, graph settings, and animation transforms belong
        # in the anonymous session layer. Final_Assembly.usd stays untouched.
        self._stage.SetEditTarget(self._stage.GetSessionLayer())
        self._fleet_scene = bool(self._stage.GetPrimAtPath("/World/Fleet"))
        self._lidar_note = ""
        if self._fleet_scene:
            lidar_guard.suspend_map_tf(self._stage)  # each Nav2 stack publishes map -> odom itself
        if self._fleet_scene and not self._settings.get_as_bool("/exts/warehouse.simulator/enableLidar"):
            self._lidar_note = lidar_guard.describe(lidar_guard.suspend_lidar(self._stage))
            if self._lidar_note:
                carb.log_warn(f"[warehouse.simulator] {self._lidar_note}")
        self._tab_row_visible = self._fleet_scene
        self._view.set_mode(self, self._fleet_scene)
        self._apply_tab()
        self._window.height = 860 if self._fleet_scene else 300
        self._subtitle.text = ("warehouse.simulator   |   Fleet setup   |   Motion owner: FMS" if self._fleet_scene
                               else "warehouse.simulator   |   AutoStore → Nova Carter native USD mission")
        if self._fleet_scene:
            # The fleet scene owns its rigs and clock. Do not claim a retail order
            # with the legacy single-Carter workflow or install a second rig.
            self._ready = False
            self._refresh_setup()
            bridge_enabled = await self._enable_ros2_bridge()
            if not bridge_enabled:
                self._subtitle.text = "warehouse.simulator   |   Fleet setup   |   ROS 2 Bridge unavailable; scene discovery only"
            return
        if not await self._enable_ros2_bridge():
            self._set_ui("ROS 2 Bridge could not be enabled", "0%")
            carb.log_error("[warehouse.simulator] isaacsim.ros2.bridge is required for wheel control")
            return
        self._config = json.loads(self._config_path.read_text(encoding="utf-8"))
        self._vehicles.install_articulated_carter()
        await omni.kit.app.get_app().next_update_async()
        self._ros_mode = self._stage.GetPrimAtPath(Sdf.Path(self._config["ros_robot_prim"])).IsValid()
        self._stations.ensure_prims()
        # Enabling the extension must be passive.  Do not switch cameras or
        # author moving transforms until a new queued order is claimed.
        self._timeline.pause()
        if not self._api_url() or not os.environ.get("WAREHOUSE_MISSION_TOKEN"):
            raise ValueError("Set the storefront API URL and WAREHOUSE_MISSION_TOKEN before enabling missions")
        self._ready = True
        self._set_ui("Ready — waiting for a WMS mission", "0%")
        if self._settings.get_as_bool("/exts/warehouse.simulator/autoRun"):
            self._poll_elapsed = 999.0

    def _refresh_setup(self):
        stage = self._usd.get_stage()
        if not stage or stage != self._stage:
            self._records = []
            self._selected_prim = None
            self._fleet_details.text = ""
            self._set_ui("Stage changed; waiting for warehouse setup", "")
        else:
            self._records = discover_fleet(stage)
            if self._selected_prim not in {record[1] for record in self._records}:
                self._selected_prim = self._records[0][1] if self._records else None
            self._inspect_fleet_routes()
        self._setup_frame.rebuild()
        self._rebuild_footer()
        self._render_run()

    def _setup_ready(self) -> bool:
        kinds = {kind for kind, _, _ in self._records}
        return "Port" in kinds and len(kinds) > 1

    def _fms_page(self):
        from warehouse_ui import hub

        return hub.get("FMS")

    def _start_pressed(self) -> None:
        """The Start button: Resume a paused run, cancel a start under way, else carry out every step that is still open."""
        fms = self._fms_page()
        if self._starting is not None:
            self._starting, self._use_draft = None, False
            if fms is not None:
                fms.cancel_robot_tests()
            self._run_notice = run_control.Chip("Start cancelled: the steps already done are kept", True)
        elif self._clock() == "halted":
            self._play()
        elif self._clock() == "" and (self._run or {}).get("state") == "running" and getattr(fms, "orders_held", False):
            fms.orders_held = False
            self._run_notice = run_control.Chip("The orders are being served", True)
        elif self._clock() == "" and (self._run or {}).get("state") == "paused":
            self._run_action("start")
        else:
            if fms is not None:
                fms.orders_held = False
            self._begin_start()
        self._render_run()

    def _begin_start(self) -> None:
        self._starting, self._check_lane_file = set(), True
        self._run_error = self._station_error = None
        self._station_elapsed = 99.0  # read the ledger now
        self._discover()

    def _use_lanes(self) -> None:
        """Setup > Routes, Use these lanes: check, save and activate the draft; without a run this starts the simulation, because the
        gates of an activation read where the vehicles really stand."""
        self._use_draft = True
        if self._starting is None:
            self._begin_start()
        self._render_run()

    def _test_robot(self, role: str) -> None:
        """Setup > Overview: one robot of this type drives an empty journey. Without a run it starts one, with the orders on hold."""
        fms = self._fms_page()
        if fms is None:
            self._run_notice = run_control.Chip("The FMS extension is not running, so no robot can be tested", False)
        else:
            fms.test_robot(role)
            state = (self._run or {}).get("state", "stopped")
            if self._clock() == "halted":
                self._play()
            elif state == "paused" and not self._clock():
                self._run_action("start")
            elif (state != "running" or self._clock()) and self._starting is None:
                fms.orders_held = True
                self._begin_start()
        self._render_run()

    def _saved_lanes(self) -> int | None:
        """The saved, validated revision to activate: the one on screen, or the newest when no draft is open."""
        if self._draft is not None and self._saved_revision and self._saved_revision[1] == self._draft.hash:
            return self._saved_revision[0]
        return max((r["number"] for r in self._route_history if r["status"] == "draft" and (r.get("validation") or {}).get("passed")
                    and (r.get("note") == self._lane_file_note() if self._draft is None else r["networkHash"] == self._draft.hash)), default=None)

    def _lane_file_note(self) -> str:
        """Kept with every revision saved: the delivered lane file it was drawn on."""
        if self._lane_note is None:
            self._lane_note = f"drawn on lane file {route_editor.load_draft(self._config_dir() / route_editor.DRAFT_FILE).hash}"
        return self._lane_note

    def _lane_file_is_new(self) -> bool:
        """The lanes in use are neither the delivered ones nor drawn on them: the delivered ones are the default (owner, 2026-12-23)."""
        return self._active_revision is not None and self._active_revision.get("note") != self._lane_file_note()

    def _advance_start(self) -> None:
        """One step of a start under way, each tried once: a step that comes round again has failed, and its own message says why."""
        if self._starting is None or self._run_future is not None or self._route_future is not None:
            return
        if self._check_lane_file and self._slots_synced:
            self._check_lane_file = False
            if self._lane_file_is_new():  # the screen shows the delivered lanes since this session began, perhaps with edits
                if self._draft is None:
                    self._load_route_draft()
                self._use_draft = True
        fms, outcome = self._fms_page(), self._route_outcome
        active = self._active_revision or {}
        if self._use_draft and self._draft is not None and self._draft.hash != active.get("networkHash"):
            active = {}  # the lanes in use are not the ones the operator asked for
        step = run_control.next_step(
            self._run, error=self._start_error(), setup_ready=self._setup_ready(), synced=self._slots_synced,
            active=active.get("number"), saved=self._saved_lanes(), has_draft=self._draft is not None,
            passed=outcome.passed if outcome is not None and self._draft is not None and outcome.hash == self._draft.hash else None,
            activation=fms.activation_status() if fms is not None else None, stopped=self._timeline.is_stopped(), clock=self._clock(),
            loading=self._models_loading())
        if self._use_draft and step.name != "stop":  # Setup > Routes follows along
            self._route_step = "validate" if step.name in ("validate", "save") else "revision"
        if step.name == "wait" or step.name == "rewind" and step.name in self._starting:
            return self._say_start(step.text, True)
        if step.name in ("done", "stop"):
            used, self._starting, self._use_draft = self._use_draft, None, False  # used: the ledger read that shows it comes later
            edited = not used and self._draft is not None and self._active_revision and self._draft.hash != self._active_revision.get("networkHash")
            return self._say_start(step.text + ("; the draft in Setup > Routes is not in use yet (Use these lanes)" if edited else ""), step.name == "done")
        if step.name in self._starting:
            self._starting, self._use_draft = None, False
            why = (self._run_notice.label if step.name in ("initialize", "start") else fms.status.text if step.name == "activate" and fms
                   else self._route_message)
            return self._say_start(f"{step.text} failed: {why}", False)
        self._starting.add(step.name)
        self._say_start(step.text, True)
        try:
            if step.name in ("initialize", "start"):
                self._run_action(step.name)
            elif step.name == "activate":
                if fms is None:
                    raise ValueError("the FMS extension is not enabled")
                if (fms.activation_status() or {}).get("state") == "waiting":
                    fms.cancel_activation()  # it waits for older lanes
                fms.request_activation(self._saved_lanes())
            else:
                {"load": self._load_route_draft, "validate": self._validate_route, "save": self._save_route,
                 "close": self._close_run, "play": self._play,
                 "rewind": self._timeline.stop}[step.name]()
        except (ValueError, RuntimeError, OSError) as error:
            self._starting, self._use_draft = None, False
            self._say_start(f"{step.text} failed: {error}", False)

    def _models_loading(self) -> str:
        """The robots whose 3D model is still on its way while Isaac loads the scene; "" once all are here, or Isaac gave up on them (the
        start then says which one is missing)."""
        from forklift_nav2.fleet_roster import roster

        waiting = [row.name for row in roster(self._stage) if not row.valid_binding]
        return ", ".join(waiting) if waiting and self._usd.get_stage_loading_status()[2] else ""

    def _say_start(self, text: str, ok: bool) -> None:
        label = ("Started: " if ok and self._starting is None else "Starting: " if ok else "Not started: ") + text
        if self._run_notice is None or self._run_notice.label != label:
            self._run_notice = run_control.Chip(label, ok)
            self._render_run()

    def _start_error(self) -> str | None:
        from warehouse_ui import hub

        return (run_control.providers_error(hub.missing()) or (None if self._api_url() else "storefront API URL is not set")
                or self._run_error or self._station_error)

    def _run_action(self, action: str) -> None:
        if action in ("pause", "stop", "reset"):
            self._starting, self._use_draft = None, False
        if action in ("stop", "reset") and self._fms_page() is not None:
            self._fms_page().cancel_robot_tests(stopped=True)
        if self._run_future is not None and self._run_pending == "refresh":
            self._run_pressed = action  # the background refresh is under way: _poll_run presses the button again when it is done
        elif self._run_future is None:
            if action == "initialize" and getattr(self, "_stage", None) is not None and getattr(self, "_fleet_scene", False):
                state = sim_commissioning.status(self._stage)
                if not any(row["ready"] for row in state["vehicles"].values()):
                    sim_commissioning.apply(self._stage)  # nothing was set by hand: derive the flags from the scene, so Start can follow
                    self._refresh_setup()  # the docking preflight and the Fleet tab show the new flags at once
            if action == "start" and (self._run or {}).get("state") == "ready":
                try:
                    self._prepare_fleet()
                except (ValueError, RuntimeError, OSError) as error:
                    self._run_notice = run_control.action_notice(action, error=str(error))
                    self._render_run()
                    return
            self._run_pending = action
            self._run_notice = run_control.action_notice(action, pending=True)
            self._run_future = self._executor.submit(self._call_run_api, action)
            self._render_run()

    def _vehicles_page(self):
        from warehouse_ui import hub

        return hub.get("Vehicles")

    def _prepare_fleet(self) -> None:
        """First Start of a run: flags (unless the operator set them), scoped controls on the stopped timeline, Nav2 stacks on standby."""
        vehicles = self._vehicles_page()
        if vehicles is None or not hasattr(vehicles, "commission_all"):
            raise ValueError("The Vehicles extension is not available, so no vehicle can be commissioned")
        if not self._timeline.is_stopped():
            raise ValueError("Stop the timeline before the first Start: the controls are installed on a stopped timeline")
        state = sim_commissioning.status(self._stage)
        if not any(row["ready"] for row in state["vehicles"].values()):
            sim_commissioning.apply(self._stage)  # nothing was set by hand: derive the flags from the scene
        self._run_message = vehicles.commission_all(strict=True)
        self._run_message += " | " + vehicles.start_stacks(names=())  # standby: the FMS starts each vehicle's Nav2 when it needs it
        self._setup_frame.rebuild()

    def _stop_fleet(self) -> None:
        vehicles = self._vehicles_page()
        if vehicles is not None and hasattr(vehicles, "stop_stacks"):
            vehicles.stop_stacks()

    def _commission_summary(self, head: str) -> str:
        state = sim_commissioning.status(self._stage)
        ready = sum(1 for row in state["vehicles"].values() if row["ready"])
        ports = sum(1 for row in state["ports"].values() if row["valid"])
        return f"{head}: {ready}/{len(state['vehicles'])} vehicles ready, {ports}/{len(state['ports'])} ports docking-validated"

    def _commission_auto(self) -> None:
        sim_commissioning.apply(self._stage)
        self._run_notice = run_control.Chip(self._commission_summary("Commissioned (simulation)"), True)
        self._refresh_setup()

    def _commission_clear(self) -> None:
        sim_commissioning.clear(self._stage)
        self._run_notice = run_control.Chip(self._commission_summary("Commissioning cleared"), True)
        self._refresh_setup()

    def _set_vehicle_ready(self, name, ready) -> None:
        try:
            sim_commissioning.set_vehicle(self._stage, name, bool(ready))
        except ValueError as error:
            self._run_notice = run_control.Chip(f"{name}: {error}", False)
        self._refresh_setup()

    def _set_port_validated(self, name, valid) -> None:
        try:
            sim_commissioning.set_port(self._stage, name, bool(valid))
        except ValueError as error:
            self._run_notice = run_control.Chip(f"{name}: {error}", False)
        self._refresh_setup()

    def spawn_scene_object(self, port: str, code: str) -> bool:
        """Called by the FMS for a replenishment pallet (no load row, so no ledger step): make its scene object at the source if the spot is
        free. True once the object exists; False while something else stands there."""
        if not getattr(self, "_fleet_scene", False) or self._stage is None:
            return False
        if code in load_spawn.scene_loads(self._stage):
            return True
        if load_spawn.occupants(self._stage, port):
            return False
        load_spawn.spawn_load(self._stage, port, code, [])
        return True

    def restore_load(self, source: str, code: str, contents: list[dict]) -> None:
        """Called by the FMS for a load the ledger has at a port but the scene does not (Isaac was restarted): its object, made at `source`."""
        if getattr(self, "_fleet_scene", False) and self._stage is not None and code not in load_spawn.scene_loads(self._stage):
            load_spawn.spawn_load(self._stage, source, code, contents)

    def request_spawn(self, port: str, load_id: str) -> bool:
        """Called by the FMS: create the object of `load_id` at its source. False while another creation is in progress."""
        if not getattr(self, "_fleet_scene", False) or self._spawn is not None:
            return False
        self._start_spawn(port, load_id)
        return self._spawn is not None

    def _discover(self) -> None:
        """Discover & Validate: reread the scene and the run state, and say what was found."""
        self._refresh_setup()
        stage = self._stage
        if stage is not None and getattr(self, "_fleet_scene", False):
            counts = self._setup_view.summary(stage)
            checks = self._setup_view.chips(stage)[:-1]
            self._run_notice = run_control.discover_notice(counts["vehicles"], counts["access_points"], checks)
        self._run_elapsed = 99.0
        self._render_run()

    def _call_run_api(self, action: str) -> tuple[str, dict[str, Any] | None]:
        # Runs on the worker thread: network and file reads never block the Kit thread.
        if action == "refresh":
            return action, self._wms.current_run()
        if action == "initialize":
            config_dir = Path(__file__).resolve().parents[1] / "config"
            sheet = carb.settings.get_settings().get_as_string("/exts/warehouse.wms/inventoryCsv") or ""
            problem = run_control.sheet_problem(Path(sheet).name, self._wms.validate_inventory_file(sheet)) if sheet else None
            if problem:
                raise ValueError(problem)
            manifest, scene = run_control.checkpoint_fingerprints(self._scene_path, config_dir)
            return action, self._wms.create_run(manifest, scene)
        return action, self._wms.run_action("stop" if action == "reset" else action)

    def _clock(self) -> str:
        """Whether the open run can move anybody: "lost" when its robots are not set up here (Isaac was started again, or its own Stop put
        them back at their places), "halted" when Isaac's clock is paused although the run is running, else ""."""
        state = (self._run or {}).get("state")
        if state not in ("running", "paused"):
            return ""
        if self._run["runId"] != self._run_started:
            return "lost"
        if self._clock_stood < CLOCK_SECONDS:
            return ""
        return "lost" if self._timeline.is_stopped() else "halted" if state == "running" else ""

    def _play(self) -> None:
        if not fix_sim_step():
            carb.log_warn("[warehouse.simulator] fixed simulation step unavailable; slow frames can jump simulation time")
        self._clock_stood = 0.0
        self._timeline.play()

    def _close_run(self) -> None:
        """A step of Start: end the run an earlier session left open. Not the Stop button, which would end this start as well."""
        self._run_pending = "stop"
        self._run_future = self._executor.submit(self._call_run_api, "stop")

    def _poll_run(self, dt: float) -> None:
        self._clock_stood = 0.0 if self._timeline.is_playing() else self._clock_stood + dt
        now = self._timeline.get_current_time()
        if now < self._clock_at:  # Isaac's Stop, even with Play right after it: the robots are back at their places
            self._run_started = None
        self._clock_at = now
        if self._clock() != self._clock_shown:
            self._clock_shown = self._clock()
            self._render_run()
        self._run_elapsed += dt
        future = self._run_future
        if future is not None:
            if not future.done():
                return
            self._run_future = None
            self._run_elapsed = 0.0
            pending, self._run_pending = self._run_pending, "refresh"
            try:
                action, run = future.result()
                self._run, self._run_error = run, None
                if pending != "refresh":
                    self._run_notice = run_control.action_notice(pending, run)
                self._sync_timeline(action)
                if action in ("stop", "reset"):
                    self._stop_fleet()
            except Exception as error:
                if pending == "refresh":
                    self._run_error = str(error)
                    self._log("error", f"Could not read the run from the storefront: {error}")
                else:
                    self._run_notice = run_control.action_notice(pending, error=str(error))
                    carb.log_warn(f"[warehouse.simulator] {pending} failed: {error}")
            self._render_run()
            pressed, self._run_pressed = getattr(self, "_run_pressed", None), None
            if pressed:
                self._run_action(pressed)
        elif self._run_elapsed >= 2.0 and self._api_url():
            self._run_elapsed = 0.0
            self._run_pending = "refresh"
            self._run_future = self._executor.submit(self._call_run_api, "refresh")

    def _sync_timeline(self, action: str) -> None:
        # Simulation time follows the run: it plays only while the run is running.
        state = (self._run or {}).get("state")
        if action == "start" and state == "running":
            self._run_started = self._run["runId"]
            self._play()
        elif state in ("paused", "recovery_hold", "stopped", None) and self._timeline.is_playing():
            self._timeline.pause()

    def _render_run(self) -> None:
        if not getattr(self, "_fleet_scene", False) or not hasattr(self, "_run_label"):
            return
        enabled = run_control.controls(self._run, self._setup_ready(), self._starting is not None,
                                       getattr(self._fms_page(), "orders_held", False), self._clock())
        self._initialize_button.enabled = enabled.initialize
        self._start_button.enabled = enabled.start
        self._start_button.text = enabled.start_label
        self._pause_run_button.enabled = enabled.pause
        self._stop_button.enabled = enabled.stop
        self._reset_run_button.enabled = enabled.reset
        error = self._run_error or (None if self._api_url() else "storefront API URL is not set")
        chip = run_control.run_chip(self._run, error, self._clock())
        notice = self._run_notice
        text = f"{chip.label}   |   {notice.label}" if notice else chip.label  # the run state comes first: a long notice must not push it off the line
        ok = notice.ok and chip.ok if notice else chip.ok
        self._run_label.text = ("● " if ok else "○ ") + text
        view = getattr(self, "_view", None)
        if view is not None:
            self._run_label.style = view.run_colors(ok)
            view.refresh_overview(self)

    def _set_tab(self, name):
        self._tab_name = name
        self._apply_tab()
        self._tab_row.rebuild()
        self._setup_frame.rebuild()

    def _apply_tab(self):
        self._view.show_tab(self)

    def _selected_port(self):
        prefix = "/World/Fleet/Ports/"
        path = self._selected_prim or ""
        return path[len(prefix):] if path.startswith(prefix) else None

    def _station_call(self, ports):
        # Worker thread: register the scene's ports once, then read the slot ledger, the loads and the route revisions.
        if ports is not None:
            self._wms.sync_slots(ports)
        return (self._wms.slots() or [], self._wms.loads() or [], self._wms.route_history() or [], self._wms.active_route(),
                self._wms.current_configuration(), self._wms.configurations() or [])

    def _config_dir(self):
        return Path(__file__).resolve().parents[1] / "config"

    def _load_route_draft(self):
        """The authored network layer as the candidate: used until a revision is active, and by Setup > Routes on request."""
        try:
            self._draft = route_editor.load_draft(self._config_dir() / route_editor.DRAFT_FILE)
            if self._stage is not None:  # the library opens with a route per scene mission (R01)
                journeys = route_editor.prepare(self._stage).spec.journeys
                self._draft = route_editor.draft_of(route_workspace.from_missions(self._draft.network, journeys))
            self._route_message = (f"Loaded {self._draft.nodes} nodes, {self._draft.edges} lanes and "
                                   f"{self._draft.junctions} controlled junctions from {route_editor.DRAFT_FILE}")
        except Exception as error:
            self._route_message = f"Could not load the draft: {error}"
        self._setup_frame.rebuild()

    def _validate_route(self):
        if self._route_future is not None or self._stage is None:
            return
        if self._draft is None:  # the candidate Setup > Routes edits; the authored layer until there is one
            self._load_route_draft()
        if self._draft is None:
            return
        try:
            prepared = route_editor.prepare(self._stage)
        except Exception as error:
            self._route_message = f"Cannot validate: {error}"
            self._setup_frame.rebuild()
            return
        self._route_job = "validate"
        self._route_future = self._executor.submit(route_editor.run, self._draft, prepared)
        self._route_message = "Validating against the scene's docking poses and the occupancy map…"
        self._setup_frame.rebuild()

    def _save_call(self, draft):
        revision = self._wms.save_route(draft.network, draft.hash, note=self._lane_file_note())
        self._wms.validate_route(revision["number"], draft.hash, True, [])  # only a passed validation can be saved
        self._saved_revision = (revision["number"], draft.hash)
        return revision

    def _save_route(self):
        draft, outcome = self._draft, self._route_outcome
        if self._route_future is not None or draft is None:
            return
        if not route_editor.controls(draft.hash, outcome, self._route_history).save:
            return
        self._route_job = "save"
        self._route_future = self._executor.submit(self._save_call, draft)
        self._route_message = "Saving the validated draft as a revision…"
        self._setup_frame.rebuild()

    def _save_setup(self):
        """Setup > Configurations: a new saved setup (the active graph and the traffic profile); a reload restores the newest."""
        if self._route_future is not None:
            return
        self._route_job = "setup"
        self._route_future = self._executor.submit(self._wms.save_configuration, {"traffic": "Phase 1 default"})
        self._route_message = "Saving the setup…"
        self._setup_frame.rebuild()

    def _poll_route(self):
        future = self._route_future
        if future is None or not future.done():
            return
        self._route_future, job = None, self._route_job
        try:
            result = future.result()
            if job == "validate":
                self._route_outcome = result
                self._route_message = "Validation passed" if result.passed else f"Validation failed with {len(result.issues)} issue(s)"
            elif job == "import":
                self._draft = route_editor.draft_of(result)
                self._route_message = f"Imported {self._draft.nodes} nodes and {self._draft.edges} lanes as the draft: validate before saving"
            elif job == "setup":
                self._route_message = f"Saved setup {result['number']:02d}: reload restores it"
                self._station_elapsed = 99.0
            else:
                self._route_message = f"Saved as revision {result['number']}. Use these lanes switches the robots to it."
                self._station_elapsed = 99.0
        except Exception as error:
            self._route_message = f"Route {job} failed: {error}"
        self._setup_frame.rebuild()

    def _poll_station(self, dt):
        self._station_elapsed += dt
        self._overview_elapsed += dt
        if self._overview_elapsed >= 0.5:
            self._overview_elapsed = 0.0
            self._view.refresh_overview(self)
            self._results_view.refresh(self)
        self._poll_route()
        if self._spawn is not None:
            self._advance_spawn()
        future = self._station_future
        if future is not None:
            if not future.done():
                return
            self._station_future = None
            self._station_elapsed = 0.0
            try:
                (self._slots, self._loads, self._route_history, self._active_revision, self._configuration,
                 self._configurations) = future.result()
                self._slots_synced, self._station_error = True, None
                if self._draft is None and self._active_revision and not self._lane_file_is_new():  # reload restores the active graph
                    self._draft = route_editor.draft_of(self._active_revision["network"])
                elif self._draft is None and self._saved_lanes() is None:  # the delivered lanes are the default
                    self._load_route_draft()
            except Exception as error:
                self._station_error = str(error)
                self._log("error", f"Could not read stations and loads from the storefront: {error}")
            shown = repr((self._slots, self._loads, self._route_history, self._active_revision and self._active_revision.get("number"),
                          self._configuration, self._station_error, self._run, self._disruptions_view.fleet_state()))
            # only when something changed, so an open drop-down stays open; never under a lane that is being dragged
            if shown != getattr(self, "_shown", None) and getattr(getattr(self, "_route_map", None), "drag", None) is None:
                self._shown = shown
                self._setup_frame.rebuild()
        elif self._station_elapsed >= 3.0 and self._api_url() and self._stage is not None:
            self._station_elapsed = 0.0
            ports = None if self._slots_synced else setup_view.ports_payload(self._stage)
            self._station_future = self._executor.submit(self._station_call, ports)

    def _start_spawn(self, port, load_id=None):
        run = self._run if (self._run or {}).get("state") in ("running", "paused") else None
        if self._spawn is not None or (self._run or {}).get("state") == "recovery_hold":
            return
        if load_id:  # the FMS names the load it needs (a pallet or a carton, whichever its journey calls for)
            load = next((row for row in self._loads if row.get("id") == load_id and row.get("state") == "planned"), None)
        else:
            load = setup_view.next_planned_load(self._stage, port, self._loads)
        if load is None:
            self._spawn_message = f"No planned load can be created at {port}."
            self._setup_frame.rebuild()
            return
        digits = "".join(ch for ch in str(load.get("orderId", "")) if ch.isdigit())
        epoch, mission = (run["epoch"] if run else None), int(digits or 0)
        job = {"port": port, "load": load["id"], "contents": load.get("contents", []), "epoch": epoch, "phase": "reserve"}
        job["future"] = self._executor.submit(station_flow.reserve_and_journal, self._wms, port, load["id"], epoch, mission)
        self._spawn, self._spawn_message = job, f"Reserving {port} for {load['id']}…"
        self._setup_frame.rebuild()

    def _advance_spawn(self):
        job = self._spawn
        if not job["future"].done():
            return
        try:
            result = job["future"].result()
            if job["phase"] == "reserve":
                if result is not None:  # the source is occupied: the load waits
                    self._finish_spawn(f"{job['load']} waits: {result.detail}")
                    return
                try:  # the scene edit happens here, on the Kit thread
                    job["outcome"] = station_flow.create_in_scene(self._stage, job["port"], job["load"], job["contents"])
                    created = True
                except Exception as error:
                    job["error"], created = str(error), False
                job["phase"] = "confirm"
                job["future"] = self._executor.submit(
                    station_flow.confirm, self._wms, job["port"], job["load"], job["epoch"], created)
                return
            if "error" in job:
                self._finish_spawn(f"Could not create {job['load']}: {job['error']}")
            else:
                self._finish_spawn(f"{job['load']} {job['outcome'].status.replace('_', ' ')} at {job['port']}")
        except Exception as error:
            self._finish_spawn(f"Creating {job['load']} failed: {error}")

    def _finish_spawn(self, message):
        self._spawn, self._spawn_message, self._station_elapsed = None, message, 99.0
        self._setup_frame.rebuild()

    def _build_setup(self):
        stage = self._stage
        if stage is None or not getattr(self, "_fleet_scene", False):
            return
        with ui.VStack(spacing=10, height=0):
            self._view.tab(self, stage)

    def _choose_record(self, model, item):
        index = model.get_item_value_model().as_int
        if 0 <= index < len(self._records):
            self._selected_prim = self._records[index][1]
            self._setup_frame.rebuild()

    def _select_in_scene(self):
        stage = self._usd.get_stage()
        if (stage and stage == self._stage and self._selected_prim
                and stage.GetPrimAtPath(self._selected_prim)):
            self._usd.get_selection().set_selected_prim_paths([self._selected_prim], True)
        else:
            self._refresh_setup()

    def _inspect_fleet_routes(self) -> None:
        group = self._stage.GetPrimAtPath("/World/Fleet/Missions")
        routes = group.GetChildren() if group else []
        details = []
        ready = 0
        for route in routes:
            name = route.GetName()
            bindings = (route.GetRelationship("warehouse:" + side) for side in ("source", "destination"))
            ends = [binding.GetTargets() if binding else [] for binding in bindings]
            label = (f"{name}: {ends[0][0].name} → {ends[1][0].name}"
                     if all(len(targets) == 1 for targets in ends) else name)
            try:
                plan = self._fms.preflight_route(self._stage, name, time_code=Usd.TimeCode.Default(), map_frame="map")
            except ValueError as error:
                details.append(f"{label}\n  {error}")
            else:
                enabled = [v["vehicle_id"] for v in plan["vehicles"] if v["dispatch_ready"]]
                details.append(f"{label}\n  Ports validated; "
                               + (", ".join(enabled) if enabled else "no vehicle commissioned"))
                ready += 1
        self._fleet_details.text = "\n".join(details) or "No fleet transport legs discovered."
        started = any(row["ready"] for row in sim_commissioning.status(self._stage)["vehicles"].values())
        self._set_ui(f"{ready} of {len(routes)} journeys ready: see Fleet > Commissioning" if started and ready < len(routes) else "", "")

    async def _enable_ros2_bridge(self) -> bool:
        """Enable the built-in bridge after Kit and the viewport have settled."""
        app = omni.kit.app.get_app()
        manager = app.get_extension_manager()
        if manager.is_extension_enabled("isaacsim.ros2.bridge"):
            return True
        if not self._fleet_scene:
            self._set_ui("Enabling ROS 2 Bridge...", "0%")
        for _ in range(5):
            await app.next_update_async()
        try:
            manager.set_extension_enabled_immediate("isaacsim.ros2.bridge", True)
        except Exception as error:
            carb.log_error(f"[warehouse.simulator] ROS 2 Bridge enable failed: {error}")
            return False
        for _ in range(3):
            await app.next_update_async()
        return bool(manager.is_extension_enabled("isaacsim.ros2.bridge"))

    def _set_attribute(self, prim_path: str, attribute_name: str, value: Any) -> None:
        assert self._stage is not None
        prim = self._stage.GetPrimAtPath(Sdf.Path(prim_path))
        if not prim.IsValid():
            return
        attribute = prim.GetAttribute(attribute_name)
        if attribute:
            attribute.Set(value)

    def _on_stage_event(self, event: Any) -> None:
        if int(event.type) != int(omni.usd.StageEventType.OPENED) or not self._expected_scene_name:
            return
        current_stage = self._usd.get_stage()
        if current_stage is None:
            return
        current_name = Path(current_stage.GetRootLayer().identifier).name.lower()
        if current_stage == self._stage:
            return
        if self._load_task and not self._load_task.done():
            return
        self._ready = False
        self._running = False
        self._awaiting_nav2 = False
        self._timeline.pause()
        if self._worker:
            self._cancel_worker()
        self._set_ui("Checking warehouse stage...", "0%")
        carb.log_info(f"[warehouse.simulator] Stage changed: {current_name}")
        self._load_task = asyncio.ensure_future(self._load_stage())

    def _set_mission_camera(self) -> None:
        assert self._stage is not None
        camera_path = f"{self._config['simulation_root']}/MissionCamera"
        camera = UsdGeom.Camera.Define(self._stage, camera_path)
        # Frame the complete operational final warehouse at startup.  The
        # former roof close-up made the full scene look identical to ROS Lite.
        camera.CreateFocalLengthAttr(28.0)
        camera.CreateClippingRangeAttr(Gf.Vec2f(0.1, 10000.0))
        eye = Gf.Vec3d(105.0, 5.0, 175.0)
        target = Gf.Vec3d(-34.0, -159.0, 3.0)
        matrix = Gf.Matrix4d(1.0).SetLookAt(eye, target, Gf.Vec3d(0.0, 0.0, 1.0)).GetInverse()
        UsdGeom.Xformable(camera).MakeMatrixXform().Set(matrix)
        try:
            from omni.kit.viewport.utility import get_active_viewport

            viewport = get_active_viewport()
            if viewport:
                viewport.camera_path = Sdf.Path(camera_path)
        except Exception as error:
            carb.log_warn(f"[warehouse.simulator] Could not select mission camera: {error}")

    def _run_from_ui(self) -> None:
        if self._stage and self._stage.GetPrimAtPath("/World/Fleet"):
            self._inspect_fleet_routes()
            return
        if not self._ready:
            self._set_ui("Scene is still loading", "0%")
            return
        if self._running or self._awaiting_nav2 or self._finishing or self._update_failed:
            return
        self._poll_elapsed = 1.0
        self._poll_api()

    def _start_mission(self, mission: dict[str, Any]) -> None:
        if not self._ready:
            return
        self._mission = mission
        self._last_status = "mission_claimed"
        self._elapsed = 0.0
        self._poll_elapsed = 0.0
        self._pose_update_elapsed = 999.0
        self._paused = False
        self._awaiting_nav2 = False
        self._nav_future = None
        self._worker_failed = False
        self._running = True
        # AutoStore uses lightweight USD motion while paused. Playback begins
        # only after handoff, when Carter's wheel Action Graph takes control.
        self._reset_ros_robot()
        self._apply_pose(0.0)
        self._set_ui("Mission started in Isaac Sim", "0%")
        carb.log_info(f"[warehouse.simulator] Running mission {self._mission.get('orderId')}")

    def _toggle_pause(self) -> None:
        if self._running:
            self._paused = not self._paused
            self._set_ui("Mission paused" if self._paused else self._last_status, self._progress_text())
        elif self._awaiting_nav2:
            self._set_ui("Nav2 controls the active pickup; station pause is unavailable", "")

    def _reset(self) -> None:
        if self._running or self._awaiting_nav2 or self._finishing:
            self._set_ui("Reset unavailable during a claimed mission", self._progress_text())
            return
        self._running = False
        self._awaiting_nav2 = False
        self._paused = False
        self._elapsed = 0.0
        self._reset_ros_robot()
        if self._ready:
            self._apply_pose(0.0)
        self._set_ui("Reset — ready", "0%")

    def _on_update(self, event: Any) -> None:
        if self._fleet_scene:
            self._refresh_logs(float((event.payload or {}).get("dt", 1.0 / 60.0)))
            self._poll_run(float((event.payload or {}).get("dt", 1.0 / 60.0)))
            self._poll_station(float((event.payload or {}).get("dt", 1.0 / 60.0)))
            self._advance_start()
            return
        if not self._ready or self._update_failed:
            return
        try:
            self._on_update_safe(event)
        except Exception as error:
            # Never retry a bad USD operation every rendered frame.  Apart from
            # flooding the log, that can starve Kit and contribute to a GPU
            # device-lost crash while a large scene is resident.
            self._running = False
            self._awaiting_nav2 = False
            self._update_failed = True
            if self._worker:
                self._cancel_worker()
            else:
                self._timeline.pause()
            self._set_ui(f"Mission stopped: {error}", "0%")
            carb.log_error(f"[warehouse.simulator] Mission update stopped after one error: {error}")
            if self._mission:
                failure = self._executor.submit(
                    self._wms.update_mission, self._mission["missionId"],
                    {"status": "mission_failed", "error": str(error)},
                )
                failure.add_done_callback(self._log_failure_report)

    @staticmethod
    def _log(level: str, text: str) -> None:
        """Straight to the Logs tab (repeats fold), without spamming Kit's log on every 3 s poll."""
        try:
            from warehouse_ui import logs as warehouse_logs

            warehouse_logs.report("warehouse.simulator", text, level)
        except ImportError:
            pass

    def _refresh_logs(self, dt: float) -> None:
        """Redraw the Logs tab at most once a second, and only while it is showing and something new was logged."""
        self._logs_elapsed = getattr(self, "_logs_elapsed", 0.0) + dt
        frame = getattr(self, "_logs_frame", None)
        if self._logs_elapsed < 1.0 or frame is None or getattr(self, "_tab_name", "") != "Run & results":
            return
        self._logs_elapsed = 0.0
        from warehouse_ui import logs as warehouse_logs

        if warehouse_logs.version() != getattr(self, "_logs_seen", None):
            frame.rebuild()

    @staticmethod
    def _log_failure_report(future: Future[Any]) -> None:
        if not future.cancelled() and future.exception() is not None:
            carb.log_error(f"[warehouse.simulator] Storefront did not acknowledge failure: {future.exception()}")

    def _on_update_safe(self, event: Any) -> None:
        dt = float((event.payload or {}).get("dt", 1.0 / 60.0))
        while self._reports and self._reports[0].done():
            self._reports.pop(0).result()
        if self._finishing:
            if not self._reports:
                self._finishing = False
                self._mission = None
                self._set_ui("Pickup complete — storefront confirmed", "100%")
            return
        if self._ros_mode and self._timeline.is_playing():
            self._sync_carrier_visual()
        if self._running and not self._paused:
            speed = max(0.05, self._settings.get_as_float("/exts/warehouse.simulator/speed"))
            self._elapsed += dt * speed
            self._pose_update_elapsed += dt
            # The complete final scene is renderer-heavy.  Twelve transform
            # updates per second are visually smooth and avoid rebuilding RTX
            # scene data for seven moving instances on every rendered frame.
            if self._pose_update_elapsed < (1.0 / 12.0):
                return
            self._pose_update_elapsed = 0.0
            status, progress, robot_pose, carton_pose = self._apply_pose(self._elapsed)
            changed = self._last_status != status
            self._last_status = status
            self._set_ui(status.replace("_", " ").title(), f"{round(progress * 100)}%")
            if self._ros_mode and status == "carton_ready":
                # Retired in WS.5: this single-Carter Nav2 handoff ran a worker that read and reported its mission over the storefront's
                # /simulation routes, which are gone. Nova Carters drive through Nav2 in the fleet (FMS); the mission is closed with why.
                self._running = False
                self._report("mission_failed", progress, robot_pose, carton_pose)
                self._set_ui("Single-Carter Nav2 handoff retired: use the fleet scene", f"{round(progress * 100)}%")
                carb.log_warn("[warehouse.simulator] the single-Carter Nav2 handoff was retired with the /simulation mission routes (WS.5)")
            elif changed:
                self._report(status, progress, robot_pose, carton_pose)
        elif self._awaiting_nav2:
            self._poll_nav2_handoff(dt)
        # A configured API is always watched.  This keeps the browser's "Run real
        # mission" command authoritative even if a persisted Kit setting from an
        # older Isaac session contains watchApi=false.
        elif not self._running and (self._poll_future is not None or
                                    self._settings.get_as_bool("/exts/warehouse.simulator/autoRun")):
            self._poll_elapsed += dt
            self._poll_api()

    def _poll_nav2_handoff(self, dt: float) -> None:
        if self._worker:
            while True:
                try:
                    event = self._worker.events.get_nowait()
                except queue.Empty:
                    break
                if event["event"] == "exit":
                    self._worker.close()
                    self._worker = None
                    if event["code"]:
                        carb.log_error(f"[warehouse.simulator] Nav2 worker exited {event['code']}")
                        self._worker_failed = True
                    break
                carb.log_info(f"[warehouse.simulator] {event.get('message', '')}")
        self._poll_elapsed += dt
        if self._nav_future is not None:
            if not self._nav_future.done():
                return
            try:
                state = self._nav_future.result()
            except Exception as error:
                carb.log_warn(f"[warehouse.simulator] Nav2 status poll failed: {error}")
                self._set_ui(f"Waiting for storefront: {error}", "")
                state = None
            self._nav_future = None
            if isinstance(state, dict):
                if self._fms.mission_id(state) != self._fms.mission_id(self._mission):
                    raise RuntimeError("Storefront returned a different mission during Carter handoff")
                status = str(state.get("status", "waiting_for_nav2"))
                handoff = self._fms.handoff_status(state)
                percent = round(float(state["progress"]))
                self._set_ui(status.replace("_", " ").title(), f"{percent}%")
                if handoff == "arrived":
                    robot_pose, carton_pose = self._vehicles.load_carton()
                    self._report("pickup_complete", 1.0, list(robot_pose[:3]), carton_pose)
                    self._awaiting_nav2 = False
                    self._finishing = True
                    if self._worker:
                        self._worker.close()
                        self._worker = None
                    self._timeline.pause()
                    self._set_ui("Confirming pickup with storefront", "99%")
                    carb.log_info("[warehouse.simulator] Nav2 arrived; carton loaded on Nova Carter")
                    return
                if handoff == "failed":
                    self._awaiting_nav2 = False
                    self._timeline.stop()
                    self._timeline.pause()
                    if self._worker:
                        self._worker.close()
                        self._worker = None
                    self._set_ui(str(state.get("error") or status), f"{percent}%")
                    return
                if self._worker_failed:
                    raise RuntimeError("Nav2 worker exited without a confirmed arrival")
        if self._poll_elapsed < 0.5 or self._nav_future is not None:
            return
        self._poll_elapsed = 0.0
        mission = self._mission or {}
        mission_id = self._fms.mission_id(mission)
        api_url = self._api_url()
        if api_url and mission_id:
            self._nav_future = self._executor.submit(self._wms.mission, mission_id)

    def _poll_api(self) -> None:
        if self._poll_future is not None:
            if not self._poll_future.done():
                return
            try:
                mission = self._poll_future.result()
            except Exception as error:
                carb.log_warn(f"[warehouse.simulator] Mission poll failed: {error}")
                self._set_ui(f"Storefront mission claim failed: {error}", "0%")
                self._poll_future = None
                self._poll_elapsed = 0.0
                return
            self._poll_future = None
            if self._fms.can_start(mission):
                self._start_mission(mission)
                return
            if mission is None:
                self._set_ui("Ready — no queued retail missions", "0%")
                if not self._settings.get_as_bool("/exts/warehouse.simulator/autoRun"):
                    return
        if self._poll_elapsed < 1.0 or self._poll_future is not None:
            return
        self._poll_elapsed = 0.0
        api_url = self._api_url()
        if not api_url:
            return
        self._poll_future = self._executor.submit(self._wms.next_mission)

    def _apply_pose(self, elapsed: float) -> tuple[str, float, list[float], list[float]]:
        assert self._stage is not None
        config = self._config
        frame = StationWorkflow.retrieval_frame(config, elapsed)
        if self._stations.has_retrieval_bot:
            self._stations.set_retrieval_bot_position(frame.retrieval_bot_pose)
        self._set_translate(
            self._stage.GetPrimAtPath(Sdf.Path(config["carton_prim"])), frame.carton_pose,
        )
        if not self._ros_mode:
            self._set_translate(
                self._stage.GetPrimAtPath(Sdf.Path(config["robot_prim"])), frame.vehicle_pose,
            )
            self._set_rotation(
                self._stage.GetPrimAtPath(Sdf.Path(config["robot_prim"])), frame.vehicle_yaw,
            )
        self._stations.animate_roof_fleet(elapsed)
        root = self._stage.GetPrimAtPath(Sdf.Path(config["simulation_root"]))
        if root.IsValid():
            root.GetAttribute("warehouse:missionStatus").Set(frame.status)
            root.GetAttribute("warehouse:missionProgress").Set(frame.progress)
        return frame.status, frame.progress, frame.vehicle_pose, frame.carton_pose

    @staticmethod
    def _set_world_translate(prim: Usd.Prim, position: list[float]) -> None:
        """Set a child prim from a measured world-space position."""
        if not prim.IsValid():
            return
        parent_to_world = UsdGeom.XformCache().GetLocalToWorldTransform(prim.GetParent())
        local = parent_to_world.GetInverse().Transform(Gf.Vec3d(*position))
        WarehouseSimulatorExtension._set_translate(
            prim, [float(local[0]), float(local[1]), float(local[2])]
        )

    @staticmethod
    def _set_translate(prim: Usd.Prim, position: list[float]) -> None:
        if not prim.IsValid():
            return
        attribute = prim.GetAttribute("xformOp:translate")
        if not attribute:
            attribute = UsdGeom.Xformable(prim).AddTranslateOp().GetAttr()
        attribute.Set(Gf.Vec3d(*position))

    @staticmethod
    def _set_rotation(prim: Usd.Prim, yaw: float) -> None:
        if not prim.IsValid():
            return
        attribute = prim.GetAttribute("xformOp:rotateXYZ")
        if not attribute:
            try:
                attribute = UsdGeom.Xformable(prim).AddRotateXYZOp().GetAttr()
            except Exception:
                return
        current = attribute.Get() or Gf.Vec3f(0.0, 0.0, 0.0)
        attribute.Set(Gf.Vec3f(float(current[0]), float(current[1]), float(yaw)))

    @staticmethod
    def _set_orientation(prim: Usd.Prim, yaw_radians: float) -> None:
        if not prim.IsValid():
            return
        attribute = prim.GetAttribute("xformOp:orient")
        if not attribute:
            attribute = UsdGeom.Xformable(prim).AddOrientOp().GetAttr()
        rotation = Gf.Rotation(Gf.Vec3d(0.0, 0.0, 1.0), math.degrees(yaw_radians))
        quat_type = {Sdf.ValueTypeNames.Quatf: Gf.Quatf, Sdf.ValueTypeNames.Quatd: Gf.Quatd,
                     Sdf.ValueTypeNames.Quath: Gf.Quath}[attribute.GetTypeName()]
        attribute.Set(quat_type(rotation.GetQuat()))

    def _reset_ros_robot(self) -> None:
        self._vehicles.reset_ros_robot()

    def _sync_carrier_visual(self) -> None:
        self._vehicles.sync_carrier_visual()

    def _report(self, status: str, progress: float, robot_pose: list[float], carton_pose: list[float]) -> None:
        mission = self._mission or {}
        payload = {
            "missionId": mission.get("missionId", mission.get("id", "demo")),
            "orderId": mission["orderId"],
            "cartonId": mission["cartonId"],
            "vehicle": self._config["vehicle_id"],
            "origin": self._config["station_id"],
            "destination": self._config["vehicle_id"],
            "status": status,
            "progress": progress,
            "navigationMode": "ros_nav2" if self._ros_mode else "isaac_native_extension",
            "robotPose": dict(zip(("x", "y", "z"), robot_pose, strict=True)),
            "cartonPose": carton_pose,
            "telemetry": {"isaacLive": True},
            "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "error": None,
        }
        # A mission claimed during a run must echo the run ID and epoch or the API rejects it as stale.
        payload.update({k: mission[k] for k in ("runId", "epoch") if mission.get(k) is not None})
        path = Path(tempfile.gettempdir()) / "warehouse_simulator" / "mission_status.json"
        temporary = path.with_suffix(".tmp")
        try:
            path.parent.mkdir(exist_ok=True)
            temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(temporary, path)
        except OSError as error:
            carb.log_warn(f"[warehouse.simulator] Could not write local telemetry: {error}")
        api_url = self._api_url()
        mission_id = self._fms.mission_id(mission)
        if api_url and mission_id and mission_id != "demo":
            self._reports.append(self._executor.submit(
                self._publish_report, mission_id, {**payload, "progress": progress * 100},
            ))

    def _publish_report(self, mission_id: str, payload: dict[str, Any]) -> None:
        state = self._wms.update_mission(mission_id, payload)
        if (not isinstance(state, dict) or str(state.get("missionId")) != mission_id
                or state.get("status") != payload["status"]):
            raise RuntimeError(f"Storefront did not acknowledge mission {mission_id} {payload['status']}")

    def _api_url(self) -> str:
        return self._settings.get_as_string("/exts/warehouse.wms/apiUrl").rstrip("/")

    def _progress_text(self) -> str:
        return f"{round(min(1.0, max(0.0, self._elapsed / 30.0)) * 100)}%"

    def _set_ui(self, status: str, progress: str) -> None:
        if self._status_label:
            self._status_label.text = status
            self._status_label.visible = bool(status)  # an empty label would still take half of the line from the run's message
        if self._progress_label:
            self._progress_label.text = progress
            self._progress_label.visible = bool(progress)
