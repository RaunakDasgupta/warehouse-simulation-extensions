"""Nav2 controller with bundled geometry, map, articulation and UI helpers."""

import asyncio
import math
import os
from pathlib import Path
import queue
import time

import carb
import omni.kit.app
import omni.ui as ui
from omni.physxfabric import get_physx_fabric_interface
from pxr import Gf, Usd, UsdGeom, UsdPhysics

from .docking import (
    DockGuard, ENVELOPE, MAX_DOCK_GAP, MIN_DOCK_GAP, REAR_DOCK_GAP, dock_pose,
    dock_reached, rear_dock_reached, staging_pose,
)
from .coarse_map import coarse_map
from .graph import ActionGraph
from .fleet_panel import FleetPanel
from .fleet_roster import roster
from .baseline import motion
from .fleet_stacks import FleetStacks, spec_for, speed_for
from .map_config import CHARGER_PRIM, DOCK_TARGETS, PICKUP_TARGETS, Z03_COINCIDENT_CONVEYOR, semantic_map_targets
from .process import RosProcess
from .robot import resolve_forklift, ros_namespace
from .shared import load

base = load("extension")

DESTINATIONS = (("Charging Station", "charger"), ("Z02", "z02"), ("Z03", "z03"))
RETREAT_DISTANCE = 2.0
CLEARANCE_DISTANCE = 1.0
DOCK_GAP_LABEL = f"{MIN_DOCK_GAP * 100:g}-{MAX_DOCK_GAP * 100:g} cm"
FEEDBACK_TIMEOUT = 10.0
FLEET_STATUS = "Fleet scene: legacy forklift mission and controls are disabled."


def _is_fleet(stage):
    return bool(stage and stage.GetPrimAtPath("/World/Fleet/Missions"))

def _validate_bounds(stage, component, cache, units):
    prim = stage.GetPrimAtPath(component["prim"])
    if not prim:
        raise ValueError(f"Docking geometry is missing: {component['prim']}")
    bound = cache.ComputeWorldBound(prim).ComputeAlignedRange()
    if bound.IsEmpty() or any(
            abs(float(value) * units - saved) > 1e-4
            for actual, expected in ((bound.GetMin(), component["bounds_min_m"]),
                                     (bound.GetMax(), component["bounds_max_m"]))
            for value, saved in zip(actual, expected)):
        raise ValueError(f"Docking geometry moved; regenerate the map: {component['prim']}")
    return prim


def _charger_docks(stage, directory, component, cache, units):
    if component["prim"] != CHARGER_PRIM:
        raise ValueError("Charger docking requires the commissioned four-bay charger")
    root = _validate_bounds(stage, component, cache, units)
    forward = UsdGeom.XformCache().GetLocalToWorldTransform(root).TransformDir(Gf.Vec3d(1, 0, 0))
    if abs(forward[0] + 1) > 1e-4 or abs(forward[1]) > 1e-4 or abs(forward[2]) > 1e-4:
        raise ValueError("Charger service-face orientation requires recommissioning")
    grid, target, other = load("occupancy").load_obstacle_masks(directory, CHARGER_PRIM)
    guard = DockGuard(grid.origin, grid.resolution, target, other)
    bays, blocked = [], []
    for number in range(1, 5):
        path = f"{CHARGER_PRIM}/Geometry/glass_{number:02d}_obj_00/glass_{number:02d}_mesh_00"
        marker = stage.GetPrimAtPath(path)
        if not marker or not marker.IsA(UsdGeom.Mesh):
            raise ValueError(f"Charger bay marker is missing: {path}")
        bounds = cache.ComputeWorldBound(marker).ComputeAlignedRange()
        if bounds.IsEmpty():
            raise ValueError(f"Charger bay marker has no geometry: {path}")
        pose = (component["bounds_min_m"][0] + ENVELOPE[0] - REAR_DOCK_GAP,
                (bounds.GetMin()[1] + bounds.GetMax()[1]) * units / 2, math.pi)
        try:
            guard.corridor(pose, reverse=True)
        except ValueError as error:
            blocked.append(f"bay {number}: {error}")
            continue
        bays.append({"pose": pose, "staging": staging_pose(pose, reverse=True),
                     "guard": guard, "bay": number})
    if blocked:
        carb.log_warn("[forklift.nav2] Unavailable charger corridors: " + "; ".join(blocked))
    if not bays:
        raise ValueError("No clearance-verified charger bay: " + "; ".join(blocked))
    return {**bays[0], "bays": bays}


def _nearby_dock(docks, pose):
    candidates = [(name, bay) for name, dock in (docks or {}).items()
                  for bay in dock.get("bays", [dock])]
    if not candidates:
        return None
    name, dock = min(candidates, key=lambda item: math.dist(pose[:2], item[1]["pose"][:2]))
    return (name, dock) if math.dist(pose[:2], dock["pose"][:2]) < 0.6 else None


def _transit_pose(landmarks):
    waypoint = landmarks.get("h2", {}).get("waypoint_m")
    return [*waypoint[:2], 0.0] if waypoint is not None else None


def _prepare_docks(stage, directory, metadata):
    occupancy = load("occupancy")
    root = stage.GetPrimAtPath(metadata["forklift_prim"])
    chassis = stage.GetPrimAtPath(metadata["forklift_prim"] + "/Chassis")
    if not root or not chassis:
        raise ValueError("Precision docking requires the commissioned forklift articulation")
    units = UsdGeom.GetStageMetersPerUnit(stage)
    inverse = UsdGeom.XformCache().GetLocalToWorldTransform(chassis).GetInverse()
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    colliders = 0
    for prim in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
        if not prim.HasAPI(UsdPhysics.CollisionAPI):
            continue
        bound = cache.ComputeWorldBound(prim)
        extent, transform = bound.GetRange(), bound.GetMatrix() * inverse
        if extent.IsEmpty():
            raise ValueError(f"Forklift collider has no bounds: {prim.GetPath()}")
        colliders += 1
        for x in (extent.GetMin()[0], extent.GetMax()[0]):
            for y in (extent.GetMin()[1], extent.GetMax()[1]):
                for z in (extent.GetMin()[2], extent.GetMax()[2]):
                    point = transform.Transform(Gf.Vec3d(x, y, z)) * units
                    if not (ENVELOPE[0] <= point[0] <= ENVELOPE[2] and
                            ENVELOPE[1] <= point[1] <= ENVELOPE[3]):
                        raise ValueError("Forklift collider exceeds the commissioned docking footprint")
    if not colliders:
        raise ValueError("Precision docking requires physical forklift collision shapes")
    docks = {}
    for name, (path, yaw) in DOCK_TARGETS.items():
        component = next((item for item in metadata["landmarks"][name]["approach_bounds"]
                          if item["prim"] == path), None)
        if component is None:
            raise ValueError(f"Map is missing the commissioned {name.upper()} docking conveyor")
        _validate_bounds(stage, component, cache, units)
        grid, target, other = occupancy.load_obstacle_masks(directory, path)
        guard = DockGuard(grid.origin, grid.resolution, target, other)
        pose = dock_pose(component, yaw, 0.6)
        try:
            guard.corridor(pose)
        except ValueError as error:
            raise ValueError(f"{name.upper()} docking corridor: {error}. Regenerate the map "
                             "with this Nav2 extension if its semantic regions are older.") from error
        docks[name] = {"pose": pose, "staging": staging_pose(pose), "guard": guard}
    if "charger" in metadata["landmarks"]:
        docks["charger"] = _charger_docks(
            stage, directory, metadata["landmarks"]["charger"], cache, units)
    return docks


def _pickup_landmarks(stage, grid, landmarks):
    units = UsdGeom.GetStageMetersPerUnit(stage)
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    selected = dict(landmarks)
    for name, (component_path, target_path) in PICKUP_TARGETS.items():
        station = dict(landmarks[name])
        component = next(
            (item for item in station.get("approach_bounds", []) if item["prim"] == component_path), None)
        if component is None:
            raise ValueError(f"Saved map does not include the configured {name.upper()} pickup conveyor")
        prim = stage.GetPrimAtPath(target_path)
        if not prim:
            raise ValueError(f"Configured {name.upper()} pickup prim does not exist: {target_path}")
        bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
        if bounds.IsEmpty():
            raise ValueError(f"Configured {name.upper()} pickup prim has no loaded geometry: {target_path}")
        lower = [float(value) * units for value in bounds.GetMin()]
        upper = [float(value) * units for value in bounds.GetMax()]
        if (not all(math.isfinite(value) for value in (*lower, *upper)) or
                any(value < minimum - 1e-4 for value, minimum in
                    zip(lower, component["bounds_min_m"])) or
                any(value > maximum + 1e-4 for value, maximum in
                    zip(upper, component["bounds_max_m"]))):
            raise ValueError(f"Configured {name.upper()} pickup prim is outside its saved conveyor bounds")
        x0, y0 = (math.floor((value - origin) / grid.resolution)
                  for value, origin in zip(lower[:2], grid.origin))
        x1, y1 = (math.ceil((value - origin) / grid.resolution)
                  for value, origin in zip(upper[:2], grid.origin))
        region = grid.data[max(0, y0):min(grid.data.shape[0], y1),
                           max(0, x0):min(grid.data.shape[1], x1)]
        if not region.size or not (region == 0).any():
            raise ValueError(f"Configured {name.upper()} pickup prim is missing from occupied map cells")
        station["approach_bounds"] = [{
            "prim": target_path, "bounds_min_m": lower, "bounds_max_m": upper,
        }]
        selected[name] = station
    return selected


def _plan_destinations(planner, start, landmarks, cancel, goal, retreat=False, docks=None):
    nearby = _nearby_dock(docks, start)
    if docks:
        landmarks = dict(landmarks)
        for name, dock in docks.items():
            landmarks[name] = {"waypoint_m": dock["staging"][:2], "tolerance_m": 0.1}
    names = ["z02", "z03", "charger"] if goal is None else [DESTINATIONS[goal][1]]
    for name in names:
        if name not in landmarks:
            raise ValueError(f"Occupancy map is missing station: {name}")
    if docks and goal is not None and names[0] in docks:
        dock = docks[names[0]]
        reached = rear_dock_reached if names[0] == "charger" else dock_reached
        if nearby and nearby[0] == names[0]:
            dock = nearby[1]
        if reached(start, dock["pose"]):
            dock["guard"].check(start)
            return [(names[0] + "_dock", [(*dock["pose"], 1)])]
    legs = []

    def add_retreat(pose, dock_name=None, clearance=False):
        x, y, yaw = pose
        if dock_name is not None:
            docks[dock_name]["guard"].corridor(pose)
            endpoint = staging_pose(pose)
            legs.append((dock_name + "_undock", [(*endpoint, -1)]))
            return add_retreat(endpoint, clearance=True)
        length = CLEARANCE_DISTANCE if clearance else RETREAT_DISTANCE
        samples = math.ceil(length / (planner.grid.resolution / 2))
        for index in range(samples + 1):
            if cancel is not None and cancel.is_set():
                raise base.PlanningCancelled("Reverse planning stopped")
            distance = length * index / samples
            point = (x - distance * math.cos(yaw), y - distance * math.sin(yaw))
            try:
                cell_x, cell_y = planner.grid.cell(point)
                clear = planner.arrival_free[cell_y, cell_x]
            except ValueError as error:
                raise ValueError(f"Planned reverse is not footprint-clear: {error}") from error
            if not clear:
                raise ValueError("Planned reverse is not footprint-clear on the saved map")
        endpoint = (x - length * math.cos(yaw),
                    y - length * math.sin(yaw), yaw)
        legs.append(("clearance" if clearance else "reverse", [(*endpoint, -1)]))
        return endpoint

    if retreat:
        if nearby and nearby[0] == "charger":
            nearby[1]["guard"].corridor(start, reverse=True)
            start = staging_pose(start, reverse=True)
            legs.append(("charger_depart", [(*start, 1)]))
        else:
            start = add_retreat(start, nearby[0] if nearby else None)
    for index, name in enumerate(names):
        following = (landmarks[names[index + 1]]
                     if name not in ("z02", "z03") and index + 1 < len(names) else None)
        try:
            if docks and name in docks:
                points = [(*docks[name]["staging"], 1)]
            elif name in ("z02", "z03"):
                points = planner.route(start, landmarks[name], cancel, following, face_target=True)
            else:
                points = planner.route(start, landmarks[name], cancel, following)
        except ValueError as error:
            label = next((label for label, key in DESTINATIONS if key == name), "Transit")
            if goal is None or name not in ("z02", "z03") or "h2" not in landmarks or "h2" in names:
                raise ValueError(f"{label} route: {error}") from error
            try:
                transit = planner.route(start, landmarks["h2"], cancel, landmarks[name])
                points = planner.route(transit[-1][:3], landmarks[name], cancel, None, face_target=True)
            except ValueError as transit_error:
                raise ValueError(f"{label} route: direct search failed ({error}); "
                                 f"transit search failed ({transit_error})") from transit_error
            legs.append(("h2", transit))
        legs.append((name, points))
        start = points[-1][:3]
        if docks and name in docks:
            start = docks[name]["pose"]
            legs.append((name + "_dock", [(*start, 1)]))
        if goal is None and name in ("z02", "z03"):
            start = add_retreat(start, name if docks else None)
    return legs


class ForkliftNav2Extension(base.ForkliftExtension):
    def on_startup(self, ext_id):
        self._fleet_suspended = False
        self._external_control = False
        self._external_namespace = "/forklift_agv"
        self._graph = None
        self._nav_process = None
        self._nav_map = None
        self._nav_preflight_passed = False
        self._client = None
        self._client_ready = False
        self._pending_cancel = False
        self._cancel_started = 0
        self._fms_mode = False
        self._fms_armed = False
        self._requested_goal = None
        self._mission = 0
        self._goal_active = False
        self._navigation_error = False
        self._graph_errors = queue.Queue()
        self._goals = []
        self._goal_names = []
        self._feedback_at = None
        self._feedback_step = None
        self._manual_buttons = []
        self._planner = None
        self._docks = {}
        self._docking_enabled = False
        self._goal_guards = []
        self._visual_time = None
        try:
            from warehouse_ui import logs as warehouse_logs  # the Simulator's Logs tab
            report = warehouse_logs.report
        except ImportError:
            report = None
        self._fleet_stacks = FleetStacks(coarsen=coarse_map, report=report)
        self._stacks_stage = None
        super().on_startup(ext_id)
        settings = carb.settings.get_settings()
        for path in ("/physics/fabricEnabled", "/physics/fabricUpdateTransformations"):
            self._render_settings[path] = (settings.get(path), True)
            settings.set(path, True)
        self._window.title = "Forklift AGV ROS2 Nav2"
        self._window.height = 640
        self._window.frame.clear()
        with self._window.frame:
            with ui.VStack():
                self._legacy_panel = ui.VStack(spacing=12)
                self._fleet_panel = FleetPanel(self._context, self._timeline)
                self._fleet_panel.stacks_start = self.start_stacks
                self._fleet_panel.stacks_stop = self.stop_stacks
                self._fleet_panel.stacks_status = self.stack_status
            with self._legacy_panel:
                ui.Label("FORKLIFT AGV | ROS2 + NAV2", height=36, style={"font_size": 22})
                ui.Label("Commissioned rig: Start runs the warehouse mission.\n"
                         "Other assets: Start connects to their existing ROS2/Nav2 controller.",
                         height=56, word_wrap=True)
                with ui.HStack(height=44, spacing=10):
                    self._generate_button = ui.Button("Generate map", clicked_fn=self._generate_map)
                    self._start_button = ui.Button("Start", clicked_fn=self._start)
                    self._stop_button = ui.Button("Stop", clicked_fn=self._stop)
                    self._reset_button = ui.Button("Reset", clicked_fn=self._reset)
                with ui.HStack(height=38, spacing=10):
                    for index, (label, _) in enumerate(DESTINATIONS):
                        self._manual_buttons.append(ui.Button(
                            label, clicked_fn=lambda goal=index: self._start(goal)))
                with ui.HStack(height=38, spacing=10):
                    self._fms_button = ui.Button("Run AGV Mission", clicked_fn=self._enable_fms)
                    ui.Label("Accept NavigateToPose goals from the FMS.", word_wrap=True)
                self._status_heading = ui.Label("STATUS", height=24, style={"font_size": 18})
                with ui.ScrollingFrame(height=160):
                    with ui.VStack():
                        self._status = ui.Label("Open the commissioned warehouse scene. A compatible saved map loads automatically.",
                                                height=0, word_wrap=True, style={"font_size": 18})
                self._progress = ui.Label("Progress: 0%", height=24)
                self._progress_bar = ui.ProgressBar(height=12)
                self._map_location = ui.Label("Map: Not loaded", height=48, word_wrap=True)
        try:
            from warehouse_ui import hub
        except ImportError:  # the standalone vehicles package keeps its own window
            hub = None
        if hub is not None:
            hub.register("Vehicles", self)
        stage = self._context.get_stage()
        if _is_fleet(stage):
            self._update(None)
        else:
            self._buttons()

    def build_page(self):
        """Host the fleet vehicles panel in another window (the Simulator's Vehicles tab); this window then stays hidden."""
        self._fleet_panel.attach(ui.Frame())
        self._window.visible = False

    def set_visible(self, visible):
        pass

    def _buttons(self):
        if _is_fleet(self._context.get_stage()):
            for button in (self._generate_button, self._start_button, self._stop_button,
                           self._reset_button, self._fms_button, *self._manual_buttons):
                button.enabled = False
            return
        super()._buttons()
        busy = self._active(self._map_task) or self._active(self._plan_task)
        self._start_button.enabled = (self._context.get_stage() is not None and not busy and
                                      not self._running and not self._pending_cancel)
        for button in self._manual_buttons:
            button.enabled = self._grid is not None and not busy and not self._running and not self._pending_cancel
        self._fms_button.enabled = not busy and not self._running and not self._pending_cancel
        if self._pending_cancel:
            self._start_button.enabled = False
            self._reset_button.enabled = False
            self._generate_button.enabled = False
            self._stop_button.enabled = True

    def _generate_map(self):
        if self._running or self._pending_cancel or self._active(self._plan_task) or self._active(self._map_task):
            self._show_error(ValueError("Stop navigation before generating a map"))
            return
        try:
            self._select_robot()
            if self._external_control:
                raise ValueError("Use the asset's own map/SLAM and Nav2 configuration in external mode; "
                                 "warehouse map generation is scene-specific")
        except ValueError as error:
            self._show_error(error)
            return
        self._close_processes()
        super()._generate_map()

    def _semantic_map_targets(self):
        return semantic_map_targets(self._context.get_stage())

    def _select_robot(self):
        if _is_fleet(self._context.get_stage()):
            raise ValueError(FLEET_STATUS)
        mode = os.environ.get("FORKLIFT_NAV2_CONTROL", "auto")
        if mode not in ("auto", "commissioned", "external"):
            raise ValueError("FORKLIFT_NAV2_CONTROL must be auto, commissioned or external")
        stage = self._context.get_stage()
        self._forklift = resolve_forklift(stage, os.environ.get("WAREHOUSE_FORKLIFT_PRIM"))
        self._external_control = mode == "external" or (mode == "auto" and not self._physical())
        self._external_namespace = ros_namespace(os.environ.get("FORKLIFT_NAV2_NAMESPACE", "/forklift_agv"))
        if not self._external_control and self._external_namespace != "/forklift_agv":
            raise ValueError("The commissioned Action Graph uses /forklift_agv; "
                             "custom namespaces require external control")

    def _prepare_scene(self, stage):
        if _is_fleet(stage):
            raise ValueError(FLEET_STATUS)
        prim = stage.GetPrimAtPath(self._forklift)
        if (os.environ.get("FORKLIFT_NAV2_CONTROL") == "external"
                or not prim or prim.GetCustomDataByKey("warehouse:physicsRig") != 1):
            raise ValueError("This asset is not the commissioned warehouse rig. Press Start for external "
                             "ROS2/Nav2 control; no warehouse geometry repairs were applied.")
        super()._prepare_scene(stage)

    def _validate_motion_mode(self):
        if _is_fleet(self._context.get_stage()):
            raise ValueError(FLEET_STATUS)
        if not self._external_control and not self._physical():
            raise ValueError("The commissioned wheel articulation is required; no transform-animation fallback")
        manager = omni.kit.app.get_app().get_extension_manager()
        if not self._external_control and manager.is_extension_enabled("warehouse.forklift"):
            raise ValueError("Disable Forklift AGV Movement Extension first; two wheel controllers cannot run together")
        if os.environ.get("ROS_DISTRO") != "jazzy" or os.environ.get("RMW_IMPLEMENTATION") != "rmw_zenoh_cpp":
            raise ValueError("Launch Isaac with pixi run sim from your Jazzy Zenoh workspace")

    def _start(self, goal=None):
        self._begin_navigation(goal=goal)

    def _enable_fms(self):
        self._begin_navigation(fms=True)

    def _begin_navigation(self, goal=None, fms=False):
        try:
            if goal is not None and (not isinstance(goal, int) or not 0 <= goal < len(DESTINATIONS)):
                raise ValueError("Choose one of the three mission waypoints")
            if self._running or self._pending_cancel or self._active(self._plan_task) or self._active(self._map_task):
                raise ValueError("Stop the current operation before sending navigation goals")
            self._select_robot()
            self._validate_motion_mode()
            if self._timeline.is_playing():
                raise ValueError("Pause the timeline before starting navigation")
            if self._external_control and goal is not None:
                raise ValueError("Conveyor/charger buttons are scene-specific; submit an FMS or RViz2 "
                                 "NavigateToPose goal to this asset's Nav2 stack instead")
            self._fms_mode = fms
            self._fms_armed = False
            self._requested_goal = goal
            self._navigation_error = False
            self._mission += 1
            self._cancel.clear()
            if self._external_control:
                self._start_external_navigation()
            elif self._grid is None:
                self._map_task = asyncio.ensure_future(self._restore_map_async(start=True))
            else:
                self._plan_task = asyncio.ensure_future(self._plan_async())
            self._buttons()
        except (ValueError, OSError, RuntimeError) as error:
            if self._external_control and self._running:
                self._stop()
            self._show_error(error)

    def _start_external_navigation(self):
        if self._context.get_stage_loading_status()[2] > 0:
            raise ValueError("Wait for the stage assets to finish loading")
        self._close_motion()
        self._close_processes()
        self._close_reference_repairs()
        self._discard_map()
        self._map_stage = self._context.get_stage()
        self._fms_mode = True
        self._docking_enabled = False
        self._goals, self._goal_names, self._goal_guards = [], [], []
        try:
            self._client = RosProcess(Path(__file__).with_name("nav_client.py"), messages=True)
            self._client.send("configure", require_docking=False, require_odometry=True, mission=self._mission)
        except (ValueError, OSError, RuntimeError):
            self._close_processes()
            raise
        self._nav_preflight_passed = True
        self._running = True
        self._timeline.play()
        self._display("Waiting for the asset's existing Nav2 stack and fresh odometry. "
                      "No wheel controller or warehouse geometry is created.", 0)

    def _planning_pose(self, stage):
        # Paused PhysX poses need not be written back to the authored USD transforms.
        if not self._timeline.is_stopped():
            if self._motion is None:
                self._motion = base.PhysicalMotion(stage, self._forklift, [], None)
                self._motion.bind()
            return self._motion.pose()
        matrix = base._world(stage.GetPrimAtPath(self._forklift + "/Chassis"))
        position, forward = matrix.ExtractTranslation(), matrix.TransformDir((1, 0, 0))
        units = UsdGeom.GetStageMetersPerUnit(stage)
        return (position[0] * units, position[1] * units, math.atan2(forward[1], forward[0]))

    async def _plan_async(self):
        stage, version = self._map_stage, self._version
        try:
            self._validate_motion_mode()
            self._display(
                "Preparing FMS control and Nav2 connection." if self._fms_mode else
                "Planning Z02, Z03 and return-to-charging approaches.", 0)
            radius = base.forklift_radius(stage, self._forklift + "/Chassis")
            start = self._planning_pose(stage)
            planner = base.SteeringPlanner(self._grid.data, self._grid.origin, self._grid.resolution, radius)
            if self._fms_mode:
                legs = []
                self._docks = {}
                self._docking_enabled = False
                self._goals = []
                self._goal_names = []
            else:
                landmarks = _pickup_landmarks(stage, self._grid, self._map_metadata["landmarks"])
                directory = Path(self._map_location.text.removeprefix("Map: "))
                self._docks = _prepare_docks(stage, directory, self._map_metadata)
                self._docking_enabled = True
                retreat = _nearby_dock(self._docks, start) is not None
                legs = await asyncio.get_running_loop().run_in_executor(
                    self._executor, _plan_destinations, planner, start, landmarks, self._cancel,
                    self._requested_goal, retreat, self._docks)
            if (self._cancel.is_set() or self._shutdown or _is_fleet(stage)
                    or self._context.get_stage() != stage or self._version != version):
                raise base.PlanningCancelled("Navigation setup cancelled")
            if not self._fms_mode:
                self._goals = [
                    {"backup": RETREAT_DISTANCE} if name == "reverse"
                    else {"backup": CLEARANCE_DISTANCE} if name == "clearance"
                    else {"rear_dock": list(points[-1][:3])} if name == "charger_dock"
                    else {"depart": list(points[-1][:3])} if name == "charger_depart"
                    else {"dock": list(points[-1][:3])} if name.endswith("_dock")
                    else {"undock": RETREAT_DISTANCE} if name.endswith("_undock")
                    else {"transit": [list(bay["staging"]) for bay in self._docks["charger"]["bays"]],
                          "via": _transit_pose(landmarks)} if name == "charger" and "charger" in self._docks
                    else {"transit": [[float(value) for value in points[-1][:3]]],
                          "via": _transit_pose(landmarks)}
                    for name, points in legs]
                labels = {name: label for label, name in DESTINATIONS}
                labels["h2"] = "Transit"
                labels["reverse"] = "Reverse"
                labels["clearance"] = "Reverse"
                labels["charger_depart"] = "Charger departure"
                for name in self._docks:
                    labels[name + "_dock"] = name.upper() + " docking"
                    labels[name + "_undock"] = "Reverse"
                labels["charger_dock"] = "Charger reverse docking"
                self._goal_names = [labels[name] for name, _ in legs]
                self._goal_guards = [
                    self._docks[name.split("_")[0]]["guard"]
                    if name.endswith(("_dock", "_undock", "_depart")) else None for name, _ in legs]
            self._planner = planner
            self._editing = True
            self._close_motion()
            self._editing = True
            self._motion = base.PhysicalMotion(stage, self._forklift, [], planner)
            self._timeline.play()
            await omni.kit.app.get_app().next_update_async()
            await omni.kit.app.get_app().next_update_async()
            if self._cancel.is_set() or self._context.get_stage() != stage or self._version != version:
                raise base.PlanningCancelled("Physics startup cancelled")
            self._validate_motion_mode()
            self._motion.bind()
            self._graph = ActionGraph(self)
            map_path = str(Path(self._map_location.text.removeprefix("Map: ")) / "map.yaml")
            if self._nav_process is not None and self._nav_map != map_path:
                self._close_processes()
            if self._client is None:
                self._client = RosProcess(Path(__file__).with_name("nav_client.py"), messages=True)
            self._client_ready = False
            self._client.send("configure", require_docking=not self._fms_mode, mission=self._mission)
            if self._nav_process is None and os.environ.get("FORKLIFT_NAV2_AUTOSTART", "1") == "1":
                self._nav_preflight_passed = False
                self._nav_process = RosProcess(
                    Path(__file__).parents[1] / "config" / "nav2_launch.py",
                    ["--map", map_path, "--radius", str(radius)], messages=True)
                self._nav_map = map_path
            elif self._nav_process is None:
                self._nav_preflight_passed = True
            self._running = True
            self._start_when_ready()
            if not self._fms_armed and not self._goal_active:
                self._display("Waiting for the Nav2 action server and Zenoh connection. Wheels remain stopped.", 0)
        except (base.PlanningCancelled, asyncio.CancelledError):
            self._stop()
            self._message("Navigation setup cancelled. Press Start to retry.")
        except Exception as error:
            self._stop()
            self._show_error(error)
        finally:
            self._editing = False
            self._plan_task = None
            self._buttons()

    def _send_goals(self):
        self._client.send("navigate", goals=self._goals, mission=self._mission,
                          **({"guarded": True} if self._docking_enabled else {}))
        self._goal_active = True
        self._graph.gate.arm(True)
        self._display("Nav2 goal submitted. Waiting for a route and velocity commands.", 0)

    def _start_when_ready(self):
        if not self._running or not self._nav_preflight_passed:
            return
        if self._fms_mode and not self._fms_armed:
            if self._external_control and not self._client_ready:
                return
            self._arm_fms_control()
        elif not self._fms_mode and self._client_ready and not self._goal_active:
            self._send_goals()

    def _arm_fms_control(self):
        if not self._external_control:
            self._graph.gate.arm(True)
        self._fms_armed = True
        if self._external_control:
            self._display("Connected to the existing asset controller. Submit FMS/RViz2 goals to "
                          f"{self._external_namespace}/navigate_to_pose. "
                          "The asset owns wheel control, TF, mapping and collision avoidance.", 0)
            return
        message = ("FMS control enabled. Submit NavigateToPose goals to "
                   "/forklift_agv/navigate_to_pose.")
        if not self._client_ready:
            message = "FMS control enabled; waiting for the Nav2 action server."
        self._display(message, 0)

    def _stop(self, *, brake=True):
        if _is_fleet(self._context.get_stage()):
            return
        self._cancel.set()
        if self._active(self._map_task):
            self._map_task.cancel()
        self._running = False
        if self._graph is not None:
            self._graph.gate.arm(False)
        if brake and self._motion is not None and self._context.get_stage() == self._motion.stage:
            self._motion.close()
        if (self._motion is not None or self._external_control) and self._timeline.is_playing():
            self._timeline.pause()
        fms_cancel = self._fms_mode and (self._fms_armed or self._pending_cancel or self._external_control)
        self._fms_armed = False
        if self._goal_active and self._client is not None and self._client.process.poll() is None:
            try:
                self._client.send("cancel")
                self._pending_cancel = True
                self._cancel_started = time.monotonic()
            except (OSError, RuntimeError) as error:
                self._show_error(error)
                return
        elif fms_cancel and self._client is not None and self._client.process.poll() is None:
            try:
                self._client.send("cancel_all", mission=self._mission)
                self._pending_cancel = True
                self._cancel_started = time.monotonic()
            except (OSError, RuntimeError) as error:
                self._show_error(error)
                return
        else:
            if not fms_cancel:
                self._fms_mode = False
        if self._pending_cancel and fms_cancel:
            self._message("Wheels stopped. Waiting for FMS Nav2 goal cancellation.")
        else:
            self._message("Wheels stopped. Waiting for Nav2 goal cancellation." if self._pending_cancel
                          else "Stopped. Press Start to run a new mission.")
        self._buttons()

    def _reset(self):
        if _is_fleet(self._context.get_stage()):
            self._message(FLEET_STATUS)
            return
        if (self._external_control or os.environ.get("FORKLIFT_NAV2_CONTROL") == "external"
                or not self._physical()):
            self._show_error(ValueError("Use the asset's own reset controls; this extension does not "
                                       "rewrite an external robot's poses or joint state"))
            return
        if self._pending_cancel:
            self._show_error(ValueError("Wait for Nav2 cancellation before Reset"))
            return
        if self._running:
            self._stop()
            self._message("Wheels stopped. After Nav2 cancellation, press Reset again.")
            return
        super()._reset()
        if self._graph is not None:
            self._graph.previous = None

    def graph_error(self, error):
        self._graph_errors.put(error)

    def start_stacks(self, names=None):
        """Launch one namespaced Nav2 stack per fleet vehicle, or only those in `names` (running ones are left alone). With `names` empty
        the fleet is put on standby: the FMS then starts a vehicle's stack when it first needs it (dry run 6: five stacks starved the PC)."""
        stage = self._context.get_stage()
        if not _is_fleet(stage):
            raise ValueError("Open the fleet scene to start its Nav2 stacks.")
        specs, problems = [], []
        for row in roster(stage):
            if names is not None and row.name not in names:
                continue
            try:
                specs.append(spec_for(stage, row.name))
            except ValueError as error:
                self._fleet_stacks.fail(row.name, str(error))
                problems.append(row.name)
        settings = carb.settings.get_settings()
        cruise, forklift = (settings.get_as_float(f"/exts/warehouse.vehicles/{name}") for name in ("cruiseSpeed", "forkliftSpeed"))
        for spec in specs:
            spec["speed"] = speed_for(spec["role"], cruise, forklift)
            spec["accel"] = motion(spec["role"])["accel"]
        self._stacks_stage = stage
        self._fleet_stacks.start(specs)
        started = ", ".join(spec["vehicle"] for spec in specs)
        message = f"Nav2 stacks starting: {started}." if started else "Nav2 stacks on standby: each starts when the FMS needs its vehicle."
        if settings.get_as_bool("/exts/warehouse.vehicles/fleetRviz"):
            try:
                self._fleet_stacks.open_view()
            except Exception as error:  # the view is optional: the run goes on without it
                message += f" Fleet RViz not opened: {error}."
        return message + (f" Could not configure: {', '.join(problems)}." if problems else "")

    def stop_stacks(self):
        running = bool(self._fleet_stacks.snapshot())
        self._fleet_stacks.stop()
        self._stacks_stage = None
        return "Nav2 stacks stopped." if running else "No Nav2 stacks were running."

    def stack_status(self):
        stage = self._context.get_stage()
        names = [row.name for row in roster(stage)] if _is_fleet(stage) else ()
        return self._fleet_stacks.snapshot(names, idle="standby" if self._stacks_stage is not None else "stopped")

    def commission_all(self, strict=False):
        """Approve every eligible vehicle and install its scoped controls (timeline must be stopped). `strict` refuses unless all can be."""
        stage = self._context.get_stage()
        if not _is_fleet(stage):
            raise ValueError("Open the fleet scene to commission vehicles.")
        if not self._timeline.is_stopped():
            raise ValueError("Stop the timeline before commissioning vehicles.")
        panel = self._fleet_panel
        panel.refresh(stage)
        rows = roster(stage)
        ids = [row.name for row in rows if row.eligible]
        waiting = [f"{row.name} ({row.physical})" for row in rows if not row.eligible and not row.control]
        if waiting and strict:
            raise ValueError("Not every vehicle can be commissioned yet: " + "; ".join(waiting)
                             + ". A robot asset (the Nova Carter payload) may still be loading, or its dispatch flag is unset.")
        if not ids:
            return "No vehicle is eligible for commissioning (ready, valid binding, not already controlled)."
        if panel.handle is not None:
            raise ValueError("Controls are already installed here; release them before commissioning more vehicles.")
        panel.approved = set(ids)
        panel._apply(stage)
        if panel.handle is None:
            raise ValueError(panel.message or "Commissioning was refused.")
        return panel.message

    def _update(self, event):
        if self._shutdown:
            return
        stage = self._context.get_stage()
        if _is_fleet(stage):
            if not self._fleet_suspended:
                self._fleet_suspended = True
                self._cancel.set()
                for task in (self._plan_task, self._map_task):
                    if self._active(task):
                        task.cancel()
                self._running = self._external_control = False
                self._discard_map()
                self._close_motion()
                self._close_reference_repairs()
                self._close_processes()
                self._discovery_stage = None
                self._buttons()
                self._message(FLEET_STATUS)
                self._legacy_panel.visible = False
                self._window.title = "Warehouse Vehicles"
                self._window.visible = not self._fleet_panel.hosted
            self._fleet_stacks.poll()
            if self._stacks_stage is not None and self._stacks_stage != stage:
                self.stop_stacks()
            self._fleet_panel.refresh(stage)
            return
        if self._fleet_suspended:
            self.stop_stacks()
            self._fleet_panel.leave()
            self._legacy_panel.visible = True
            self._window.title = "Forklift AGV ROS2 Nav2"
            self._window.visible = not self._fleet_panel.hosted
            self._message("Open a warehouse scene or connect to its existing controller.")
            self._buttons()
        self._fleet_suspended = False
        if not self._running and not self._external_control:
            super()._update(event)
        elif self._running and (self._context.get_stage() != self._map_stage or not self._timeline.is_playing()):
            self._stop(brake=self._context.get_stage() == self._map_stage)
        elif self._running:
            try:
                now = self._timeline.get_current_time()
                delta = max(0.0, now - self._visual_time) if self._visual_time is not None else 0.0
                # The Fabric scene delegate does not render tensor-only pose changes.
                get_physx_fabric_interface().update(now, delta)
                self._visual_time = now
            except RuntimeError as error:
                self.graph_error(error)
        for process in (self._nav_process, self._client):
            if process is None or (process is not self._nav_process and process is not self._client):
                continue
            for _ in range(100):
                try:
                    message = process.events.get_nowait()
                except queue.Empty:
                    break
                kind = message["event"]
                if (kind in ("ready", "moving", "feedback", "complete", "cancelled", "command_request",
                             "docked", "route_selected") and
                        message.get("mission") != self._mission):
                    continue
                if kind == "log":
                    carb.log_info("[forklift.nav2] " + message["message"])
                elif kind == "preflight_ok" and process is self._nav_process:
                    self._nav_preflight_passed = True
                    self._start_when_ready()
                elif kind == "ready":
                    self._client_ready = True
                    if self._running:
                        if self._fms_mode and self._fms_armed:
                            self._arm_fms_control()
                        else:
                            self._start_when_ready()
                elif kind == "command_request" and self._running and self._goal_active:
                    index = message["index"]
                    try:
                        guard = self._goal_guards[index]
                        if guard is not None:
                            guard.check(self._motion.pose())
                            if any(key in self._goals[index] for key in ("dock", "rear_dock", "depart")):
                                path = message.get("path")
                                if not isinstance(path, list):
                                    raise ValueError("Precision action did not provide its swept approach path")
                                for pose in path:
                                    guard.check(pose)
                        self._graph.gate.arm(False)
                        self._graph.dock_guard = guard
                        self._graph.gate.arm(True)
                        self._client.send("command_ready", mission=self._mission, index=index)
                    except (ValueError, IndexError) as error:
                        self.graph_error(error)
                elif kind == "docked" and self._running:
                    detail = ("rear aligned, 10-15 cm mapped clearance; charging not confirmed"
                              if message.get("rear") else f"aligned with a {DOCK_GAP_LABEL} mapped fork-tip gap")
                    self._display(f"Docked: {detail}.",
                                  (message["index"] + 1) / message["total"])
                elif kind == "route_selected" and self._running:
                    carb.log_info("[forklift.nav2] Selected Nav2 route: " + str(message))
                    destination = ""
                    if self._goal_names[message["index"]] == "Charging Station":
                        bay = self._docks["charger"]["bays"][message["candidate"]]["bay"]
                        destination = f" to charger bay {bay}"
                    route = {"direct": "direct", "midpoint": "midpoint-assisted",
                             "h2": "H2-assisted"}[message["route"]]
                    self._display(
                        f"Nav2 selected {route} transit{destination}"
                        f" ({message['distance']:.1f} m, estimated {message['seconds']:.1f} s).",
                        message["index"] / message["total"])
                elif kind == "moving" and self._running:
                    self._feedback_at = None
                    label = self._goal_names[message["index"]]
                    action = "reversing" if label == "Reverse" else f"moving to {label}"
                    self._display(f"Nav2 {action} ({message['index'] + 1} of {message['total']}).",
                                  message["index"] / message["total"])
                elif kind == "feedback" and self._running:
                    label = self._goal_names[message["index"]]
                    action = "reversing" if label == "Reverse" else f"navigating to {label}"
                    self._feedback_at = time.monotonic()
                    self._feedback_step = (message["index"], message["total"], action)
                    self._display(f"Nav2 {action}. Distance remaining: {message['distance']:.2f} m.",
                                  message["index"] / message["total"])
                elif kind == "complete" and self._running:
                    self._goal_active = False
                    self._running = False
                    self._graph.gate.arm(False)
                    self._motion.close()
                    self._timeline.pause()
                    self._motion.sequence.progress = 1
                    docked = self._goals and isinstance(self._goals[-1], dict) and "dock" in self._goals[-1]
                    rear = self._goals and isinstance(self._goals[-1], dict) and "rear_dock" in self._goals[-1]
                    self._display("Complete - rear parked with 10-15 cm mapped clearance. Charging not confirmed." if rear else
                                  f"Complete - docked with a {DOCK_GAP_LABEL} mapped fork-tip gap." if docked else
                                  "Complete - Nav2 mission finished. Reset or choose a manual waypoint.", 1)
                elif kind == "cancelled":
                    self._goal_active = False
                    self._pending_cancel = False
                    self._fms_mode = False
                    self._fms_armed = False
                    if not self._navigation_error:
                        self._message("Nav2 goal cancelled. Start, Reset or choose a manual waypoint.")
                elif kind == "startup_failed":
                    can_close = not self._goal_active and not self._fms_armed and not self._pending_cancel
                    self._navigation_error = True
                    self._client_ready = False
                    self._nav_preflight_passed = False
                    self._stop()
                    if can_close:
                        self._close_processes()
                    self._show_error(RuntimeError(message["message"]))
                    if can_close:
                        break
                elif kind in ("error", "exit", "unavailable"):
                    prior_error = self._navigation_error
                    prior_status = self._status.text if kind == "exit" and prior_error else None
                    label = "Nav2 launcher" if process is self._nav_process else "ROS2 mission client"
                    self._navigation_error = True
                    if kind == "unavailable":
                        self._client_ready = False
                    if (kind == "exit" or
                            (not self._pending_cancel and (kind != "unavailable" or self._running))):
                        self._stop()
                    if kind == "exit":
                        self._pending_cancel = False
                        self._goal_active = False
                        self._fms_mode = self._fms_armed = False
                        process.close()
                        if process is self._client:
                            self._client = None
                            self._client_ready = False
                        if process is self._nav_process:
                            self._nav_process = None
                            self._nav_preflight_passed = False
                    if prior_status is not None:
                        self._message(prior_status, error=True)
                    else:
                        self._show_error(RuntimeError(
                            message.get("message", f"{label} exited unexpectedly: {message.get('code')}")))
        if self._running and self._feedback_at is not None and time.monotonic() - self._feedback_at > FEEDBACK_TIMEOUT:
            index, total, action = self._feedback_step
            self._feedback_at = None
            self._display(f"Nav2 {action}. Waiting for updated distance feedback.", index / total)
        if not self._graph_errors.empty():
            error = self._graph_errors.get_nowait()
            self._navigation_error = True
            self._stop()
            self._show_error(error)
        if self._pending_cancel and time.monotonic() - self._cancel_started > 10:
            self._show_error(RuntimeError("Nav2 cancellation is not confirmed. Wheels stay disarmed; press Stop to retry."))
        self._buttons()

    def _close_motion(self):
        editing = self._editing
        if self._graph is not None:
            self._editing = True
            try:
                self._graph.close()
                self._graph = None
            finally:
                self._editing = editing
        try:
            super()._close_motion()
        finally:
            self._editing = editing

    def _close_processes(self):
        for process in (self._client, self._nav_process):
            if process is not None:
                process.close()
        self._client, self._nav_process = None, None
        self._nav_map = None
        self._nav_preflight_passed = False
        self._client_ready = self._goal_active = self._pending_cancel = False
        self._fms_mode = self._fms_armed = False

    def _wait_for_cancellation(self, timeout=3.0):
        if not self._pending_cancel or self._client is None:
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                message = self._client.events.get(timeout=min(0.1, deadline - time.monotonic()))
            except queue.Empty:
                continue
            if (message.get("event") == "cancelled" and
                    message.get("mission") == self._mission):
                self._pending_cancel = False
                self._fms_mode = self._fms_armed = False
                return
            if message.get("event") in ("error", "exit"):
                carb.log_error("[forklift.nav2] Shutdown cancellation failed: " +
                               message.get("message", str(message.get("code"))))
                return
        carb.log_error("[forklift.nav2] Shutdown timed out waiting for Nav2 goal cancellation")

    def on_shutdown(self):
        if self._shutdown:
            return
        try:
            try:
                from warehouse_ui import hub
            except ImportError:
                pass
            else:
                hub.unregister("Vehicles", self)
            self._fleet_panel.leave()
            self._fleet_stacks.stop()
            if self._running or self._pending_cancel:
                self._stop()
            self._wait_for_cancellation()
        finally:
            try:
                super().on_shutdown()
            finally:
                self._close_processes()
