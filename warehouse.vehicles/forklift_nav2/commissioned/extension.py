"""Map-based forklift navigation controls."""

import asyncio
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import carb
import omni.ext
import omni.kit.app
import omni.timeline
import omni.ui as ui
import omni.usd
from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdPhysics, UsdShade, UsdLux

from .navigation import PlanningCancelled, RoutePlanner
from .occupancy import (
    MAP_DIRECTORY, MapGrid, MapPreparation, SceneReferenceRepairs,
    find_existing_map, generate_map, geometry_signature,
)
from .scene import RouteMotion, _world, forklift_radius
from .physical_motion import MAX_SPEED, PhysicalMotion
from .steering_navigation import SteeringPlanner
from ..map_config import map_config_for_stage


class ForkliftExtension(omni.ext.IExt):
    def on_startup(self, ext_id):
        self._context = omni.usd.get_context()
        self._timeline = omni.timeline.get_timeline_interface()
        self._map_task = None
        self._plan_task = None
        self._motion = None
        self._running = False
        self._grid = None
        self._map_stage = None
        self._map_metadata = None
        self._map_signature = None
        self._checking_map = False
        self._map_notice = None
        self._discovery_stage = None
        self._map_invalidated = False
        self._reference_repairs = None
        self._geometry_repairs = None
        self._ros = None
        self._control = os.environ.get("WAREHOUSE_FORKLIFT_CONTROL", "local")
        self._version = 0
        self._editing = False
        self._shutdown = False
        self._render_settings = {}
        self._cancel = threading.Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="forklift-route")
        self._forklift = os.environ.get("WAREHOUSE_FORKLIFT_PRIM", "/World/Forklift_B01_PR_V_NVD_01")
        self._floor = os.environ.get("WAREHOUSE_FLOOR_PRIM", "/World/Refrence_plane")
        self._landmarks = {
            "charger": os.environ.get("WAREHOUSE_CHARGER_PRIM", "/World/sm_Forklift_charger_a01_01"),
            "h2": os.environ.get("WAREHOUSE_H2_PRIM", self._floor),
            "z02": os.environ.get("WAREHOUSE_Z02_PRIM", "/World/ASRS_scene/conveyers"),
            "z03": os.environ.get(
                "WAREHOUSE_Z03_PRIM",
                "/World/Sortingconveyor_subassembly/Sorting_Assembly/Conveyors_Pallets",
            ),
        }
        self._window = ui.Window("Forklift AGV Movement Extension", width=560, height=460)
        with self._window.frame:
            with ui.VStack(spacing=12):
                ui.Label("FORKLIFT AGV MOVEMENT", height=36, style={"font_size": 22})
                ui.Label(
                    "Start uses your saved occupancy map. Stop holds the forklift in place. "
                    "Reset returns it to its default starting position.",
                    height=52, word_wrap=True, style={"font_size": 16},
                )
                with ui.HStack(height=44, spacing=10):
                    self._generate_button = ui.Button("Generate map", clicked_fn=self._generate_map)
                    self._start_button = ui.Button("Start", clicked_fn=self._start, enabled=False)
                    self._stop_button = ui.Button("Stop", clicked_fn=self._stop, enabled=False)
                    self._reset_button = ui.Button("Reset", clicked_fn=self._reset)
                self._status_heading = ui.Label("STATUS", height=24, style={"font_size": 18})
                with ui.ScrollingFrame(height=150):
                    with ui.VStack():
                        self._status = ui.Label(
                            "Open the warehouse scene. An existing map will be loaded automatically.",
                            height=0, word_wrap=True, style={"font_size": 18},
                        )
                self._progress = ui.Label("Progress: 0%", height=24, style={"font_size": 16})
                self._progress_bar = ui.ProgressBar(height=12)
                self._progress_bar.model.set_value(0.0)
                self._map_location = ui.Label("Map: Not loaded", height=48, word_wrap=True, style={"font_size": 14})
        self._subscription = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
            self._update, name="warehouse.forklift.update"
        )
        settings = carb.settings.get_settings()
        for path, value in {
            "/rtx/minimal/mode": 3,
            "/rtx/rendermode": "MinimalRendering",
            "/rtx/materialDb/syncLoads": False,
            "/rtx/hydra/materialSyncLoads": False,
        }.items():
            self._render_settings[path] = (settings.get(path), value)
            settings.set(path, value)
        carb.log_info("[warehouse.forklift] Lightweight viewport shading active; geometry and wheel physics unchanged")
        carb.log_info("[warehouse.forklift] Map-based forklift navigation started")

    @staticmethod
    def _active(task):
        return task is not None and not task.done()

    def _buttons(self):
        busy = self._active(self._map_task) or self._active(self._plan_task)
        valid = self._context.get_stage() is not None
        complete = self._motion is not None and self._motion.sequence.progress >= 1
        self._generate_button.enabled = not busy and not self._running
        self._start_button.enabled = valid and not busy and not self._running and not complete
        self._stop_button.enabled = busy or self._running
        self._reset_button.enabled = not busy

    def _discard_map(self):
        if self._map_notice is not None:
            self._map_notice.Revoke()
            self._map_notice = None
        self._grid = None
        self._map_stage = None
        self._map_metadata = None
        self._map_signature = None
        self._map_location.text = "Map: Not loaded"
        self._version += 1

    def _scene_changed(self, notice, stage):
        if self._editing or self._shutdown:
            return
        paths = [*notice.GetResyncedPaths(), *notice.GetChangedInfoOnlyPaths()]
        def physics_state(path):
            if not path.HasPrefix(Sdf.Path(self._forklift)):
                return False
            prim = stage.GetPrimAtPath(path.GetPrimPath())
            if not prim:
                return False
            if path.IsPropertyPath():
                if prim.HasAPI(UsdPhysics.RigidBodyAPI):
                    if path.name == "xformOp:scale":
                        value = prim.GetAttribute(path.name).Get()
                        return isinstance(value, (Gf.Vec3f, Gf.Vec3d, Gf.Vec3h)) and tuple(value) == (1, 1, 1)
                    return path.name in {
                        "xformOp:translate", "xformOp:orient", "xformOp:transform", "xformOpOrder",
                        "physics:velocity", "physics:angularVelocity",
                    }
                return prim.IsA(UsdPhysics.Joint) and path.name in {
                    "drive:angular:physics:targetPosition", "drive:angular:physics:targetVelocity",
                }
            return (prim.HasAPI(UsdPhysics.RigidBodyAPI) and path not in notice.GetResyncedPaths()
                    and not notice.GetChangedFields(path))

        physical = self._physical()

        def render_only(prim):
            if not prim:
                return False
            allowed = lambda p: (p.IsA(UsdGeom.Camera) or p.HasAPI(UsdLux.LightAPI)
                                 or p.IsA(UsdShade.Material) or p.IsA(UsdShade.Shader)
                                 or p.IsA(UsdGeom.Xform) or p.IsA(UsdGeom.Scope) or not p.GetTypeName())
            return all(allowed(p) and (not p.HasPayload() or p.IsLoaded())
                       for p in Usd.PrimRange(prim, Usd.TraverseInstanceProxies()))

        def unrelated_to_map(path):
            if path.HasPrefix(Sdf.Path("/Render")):
                return True
            prim = stage.GetPrimAtPath(path.GetPrimPath())
            if path.IsPropertyPath() and path.name.startswith("material:binding"):
                return True
            if path.HasPrefix(Sdf.Path(self._forklift)):
                return physical and physics_state(path)
            if prim and (prim.IsA(UsdPhysics.Scene)
                         or prim.IsA(UsdShade.Material) or prim.IsA(UsdShade.Shader)):
                return True
            if prim and render_only(prim):
                if {"references", "payload", "active", "instanceable"}.intersection(notice.GetChangedFields(path)):
                    return False
                return True
            return physical and physics_state(path)

        changed = [path for path in paths if not unrelated_to_map(path)]
        if paths and not changed:
            return
        details = "; ".join(f"{path} fields={notice.GetChangedFields(path)}" for path in changed[:5])
        ambiguous = all(
            not path.HasPrefix(Sdf.Path(self._forklift)) and (
                not notice.GetChangedFields(path) or path == Sdf.Path.absoluteRootPath
                or path.HasPrefix(Sdf.Path("/OmniKit_Viewport_LightRig")))
            for path in changed
        )
        if self._grid is not None and self._map_signature is not None and ambiguous:
            carb.log_info(f"[warehouse.forklift] Checking occupancy after USD resync: {details or 'stage metadata'}")
            self._version += 1
            if not self._checking_map:
                self._pause_changed_scene()
                self._checking_map = True
                self._map_task = asyncio.ensure_future(self._recheck_map_async())
            self._display("Checking whether scene geometry changed; movement paused", 0)
            self._buttons()
            return
        carb.log_warn(f"[warehouse.forklift] Map-invalidating USD changes: {details or 'stage metadata'}")
        self._invalidate_scene_map()

    def _pause_changed_scene(self):
        self._stop(brake=False)
        if getattr(self._motion, "physical", False):
            self._motion = None
            self._close_motion()

    def _invalidate_scene_map(self):
        self._map_invalidated = True
        self._discard_map()
        self._pause_changed_scene()
        self._show_error(ValueError("Scene changed; generate a new occupancy map before moving"))
        self._buttons()

    async def _recheck_map_async(self):
        stage, grid, expected = self._map_stage, self._grid, self._map_signature
        try:
            while True:
                version = self._version
                signature = await asyncio.get_running_loop().run_in_executor(
                    self._executor, geometry_signature, stage, self._forklift,
                )
                if self._shutdown or self._context.get_stage() != stage or self._grid is not grid:
                    return
                if self._version != version:
                    continue
                if signature != expected:
                    self._map_task = None
                    self._invalidate_scene_map()
                else:
                    self._map_invalidated = False
                    self._display("Scene geometry unchanged; existing map retained. Press Start.", 1)
                    carb.log_info("[warehouse.forklift] USD resync did not change occupancy geometry; map retained")
                return
        except asyncio.CancelledError:
            if self._grid is grid:
                self._discard_map()
                if not self._shutdown:
                    self._display("Scene check stopped; Start revalidates the saved map", 0)
            carb.log_info("[warehouse.forklift] Occupancy scene check cancelled")
        except Exception as error:
            self._map_task = None
            self._map_invalidated = True
            self._discard_map()
            if not self._shutdown:
                self._show_error(error)
        finally:
            self._checking_map = False
            self._map_task = None
            if not self._shutdown:
                self._buttons()

    def _close_motion(self):
        if self._motion is not None:
            self._editing = True
            try:
                self._motion.close()
                self._motion = None
            finally:
                self._editing = False
        if self._ros is not None:
            self._ros.close()
            self._ros = None

    def _physical(self):
        stage = self._context.get_stage()
        prim = stage.GetPrimAtPath(self._forklift) if stage is not None else None
        return bool(prim and prim.GetCustomDataByKey("warehouse:physicsRig") == 1)

    def _validate_motion_mode(self):
        if not self._physical() and os.environ.get("WAREHOUSE_FORKLIFT_ALLOW_KINEMATIC") != "1":
            raise ValueError("Wheel physics rig is missing; reopen the edited collected Final_Assembly.usd")

    def _close_reference_repairs(self):
        if self._geometry_repairs is not None:
            self._editing = True
            try:
                self._geometry_repairs.close()
                self._geometry_repairs = None
            finally:
                self._editing = False
        if self._reference_repairs is not None:
            self._editing = True
            try:
                self._reference_repairs.close()
                self._reference_repairs = None
            finally:
                self._editing = False

    def _generate_map(self):
        if self._active(self._map_task) or self._active(self._plan_task) or self._running:
            self._show_error(ValueError("Stop the current operation before generating a map"))
            return
        if not self._timeline.is_stopped():
            self._show_error(ValueError("Stop the Isaac timeline before generating a map"))
            return
        self._discard_map()
        self._close_motion()
        self._map_task = asyncio.ensure_future(self._generate_map_async())
        self._buttons()

    def _map_directories(self):
        return [MAP_DIRECTORY]

    def _prepare_scene(self, stage):
        if self._reference_repairs is not None and self._reference_repairs.stage != stage:
            self._close_reference_repairs()
        robot, floor, landmarks, _ = map_config_for_stage(stage)
        self._forklift = os.environ.get("WAREHOUSE_FORKLIFT_PRIM", robot)
        self._floor = os.environ.get("WAREHOUSE_FLOOR_PRIM", floor)
        self._landmarks = {
            "charger": os.environ.get("WAREHOUSE_CHARGER_PRIM", landmarks["charger"]),
            "h2": os.environ.get("WAREHOUSE_H2_PRIM", self._floor),
            "z02": os.environ.get("WAREHOUSE_Z02_PRIM", landmarks["z02"]),
            "z03": os.environ.get("WAREHOUSE_Z03_PRIM", landmarks["z03"]),
        }
        self._editing = True
        try:
            if self._reference_repairs is None:
                self._reference_repairs = SceneReferenceRepairs(stage)
                for repair in self._reference_repairs.records:
                    carb.log_warn(f"[warehouse.forklift] Live scene reference repair: {repair}")
            if self._geometry_repairs is None:
                self._geometry_repairs = MapPreparation(
                    stage, self._forklift, self._floor, self._landmarks,
                ).prepare_geometry()
        finally:
            self._editing = False

    async def _restore_map_async(self, start=False):
        stage = self._context.get_stage()
        version = self._version
        self._display("Looking for a compatible saved occupancy map", 0)
        try:
            if stage is None:
                raise ValueError("Open the collected warehouse USD first")
            if self._timeline.is_playing():
                raise ValueError("Pause or stop the Isaac timeline before loading a saved map")
            if self._context.get_stage_loading_status()[2] > 0:
                raise ValueError("Wait for the stage assets to finish loading")
            self._prepare_scene(stage)
            self._map_notice = Tf.Notice.Register(Usd.Notice.ObjectsChanged, self._scene_changed, stage)
            grid, metadata, directory = await asyncio.get_running_loop().run_in_executor(
                self._executor, find_existing_map, stage, self._map_directories(),
                self._forklift, self._floor, self._landmarks,
            )
            if self._shutdown or self._context.get_stage() != stage or self._version != version:
                raise ValueError("Scene changed while loading the saved occupancy map")
            self._grid, self._map_metadata, self._map_stage = grid, metadata, stage
            self._map_signature = metadata.get("geometry_signature") or geometry_signature(stage, self._forklift)
            self._map_invalidated = False
            self._map_location.text = f"Map: {directory}"
            self._display("Saved map ready. Press Start to begin movement.", 1)
            carb.log_info(f"[warehouse.forklift] Reusing occupancy map: {directory}")
            if start:
                self._cancel = threading.Event()
                self._plan_task = asyncio.ensure_future(self._plan_async())
        except asyncio.CancelledError:
            self._discard_map()
            if not self._shutdown:
                self._display("Saved-map loading stopped; press Start to retry", 0)
            carb.log_info("[warehouse.forklift] Saved-map loading cancelled")
        except Exception as error:
            self._discard_map()
            if not self._shutdown:
                self._show_error(error)
        finally:
            self._map_task = None
            if not self._shutdown:
                self._buttons()

    def _semantic_map_targets(self):
        return None

    async def _generate_map_async(self):
        self._map_invalidated = True
        self._discovery_stage = self._context.get_stage()
        self._display("Generating occupancy map; large scenes may take several minutes", 0)
        stage = self._context.get_stage()
        try:
            if stage is None:
                raise ValueError("Open the collected warehouse USD first")
            self._validate_motion_mode()
            if not self._timeline.is_stopped():
                raise ValueError("Stop the Isaac timeline before generating a map")
            if self._context.get_stage_loading_status()[2] > 0:
                raise ValueError("Wait for the stage assets to finish loading")
            await omni.kit.app.get_app().next_update_async()
            if self._context.get_stage() != stage:
                raise ValueError("Stage changed during occupancy generation")
            self._prepare_scene(stage)
            output = self._map_directories()[0] / datetime.now().strftime("map-%Y%m%d-%H%M%S-%f")
            result = await generate_map(
                self._context, self._timeline, omni.kit.app.get_app().next_update_async,
                output, self._forklift, self._floor, self._landmarks,
                float(os.environ.get("WAREHOUSE_MAP_RESOLUTION", "0.05")),
                scene_repairs=[*self._reference_repairs.records, *self._geometry_repairs.repairs],
                progress=self._display,
                semantic_targets=self._semantic_map_targets(),
            )
            if self._shutdown or self._context.get_stage() != stage:
                raise ValueError("Stage changed during generation; generate a new map")
            self._grid, self._map_metadata = MapGrid.load(result)
            self._map_stage = stage
            self._map_signature = self._map_metadata.get("geometry_signature") or geometry_signature(stage, self._forklift)
            self._map_invalidated = False
            self._map_notice = Tf.Notice.Register(Usd.Notice.ObjectsChanged, self._scene_changed, stage)
            self._map_location.text = f"Map: {result}"
            self._display("Map ready. Press Start to begin movement.", 1)
            carb.log_info(f"[warehouse.forklift] Map ready: {result}")
        except asyncio.CancelledError:
            if not self._shutdown:
                self._display("Map generation stopped; temporary edits restored", 0)
            carb.log_warn("[warehouse.forklift] Occupancy generation cancelled")
            raise
        except Exception as error:
            self._discard_map()
            if not self._shutdown:
                self._show_error(error)
        finally:
            self._map_task = None
            if not self._shutdown:
                self._buttons()

    def _start(self):
        if self._active(self._map_task) or self._active(self._plan_task) or self._running:
            self._show_error(ValueError("An operation is already running"))
            return
        if self._grid is None or self._context.get_stage() != self._map_stage:
            self._discovery_stage = self._context.get_stage()
            self._map_task = asyncio.ensure_future(self._restore_map_async(start=True))
            self._buttons()
            return
        try:
            self._validate_motion_mode()
        except ValueError as error:
            self._show_error(error)
            return
        if self._timeline.is_playing() and not self._physical():
            self._show_error(ValueError("Pause or stop the Isaac timeline before moving"))
            return
        if self._motion is not None:
            if getattr(self._motion, "needs_replan", False):
                self._cancel = threading.Event()
                self._plan_task = asyncio.ensure_future(self._plan_async())
                self._buttons()
                return
            if self._motion.sequence.progress >= 1:
                self._show_error(ValueError("Trip complete; press Reset before another trip"))
                return
            self._running = True
            if self._physical():
                self._timeline.play()
                if self._ros is not None:
                    self._ros.gate.arm(True)
            self._message("Resuming movement")
        else:
            self._cancel = threading.Event()
            self._plan_task = asyncio.ensure_future(self._plan_async())
        self._buttons()

    async def _plan_async(self):
        self._message("Planning a safe movement route. Please wait.")
        version = self._version
        stage = self._map_stage
        try:
            self._validate_motion_mode()
            physical = self._physical()
            if self._control not in ("local", "ros2"):
                raise ValueError("WAREHOUSE_FORKLIFT_CONTROL must be local or ros2")
            if self._control == "ros2" and not physical:
                raise ValueError("ROS2 control requires the commissioned PhysX articulation")
            base_path = self._forklift + "/Chassis" if physical else self._forklift
            radius = forklift_radius(stage, base_path)
            matrix = _world(stage.GetPrimAtPath(base_path))
            position = matrix.ExtractTranslation()
            units = UsdGeom.GetStageMetersPerUnit(stage)
            start = (position[0] * units, position[1] * units)
            measured = (self._motion.pose() if physical and self._motion is not None else None)
            if measured is not None:
                start = measured[:2]
            grid, metadata, cancel = self._grid, self._map_metadata, self._cancel

            def plan():
                planner = (SteeringPlanner if physical else RoutePlanner)(
                    grid.data, grid.origin, grid.resolution, radius,
                )
                if physical:
                    forward = matrix.TransformDir((1, 0, 0))
                    pose = measured if measured is not None else (*start, math.atan2(forward[1], forward[0]))
                    return planner, [] if self._control == "ros2" else planner.plan(pose, metadata["landmarks"], cancel)
                return planner, planner.plan(start, metadata["landmarks"], cancel)

            planner, legs = await asyncio.get_running_loop().run_in_executor(self._executor, plan)
            if cancel.is_set() or self._shutdown:
                raise PlanningCancelled("Route planning stopped")
            if self._version != version or self._context.get_stage() != stage:
                raise ValueError("Scene changed during planning; generate a new map")
            if self._timeline.is_playing():
                raise ValueError("Timeline started during planning; pause it before moving")
            self._editing = True
            try:
                if physical:
                    self._close_motion()
                    self._editing = True
                    self._motion = PhysicalMotion(
                        stage, self._forklift, legs, planner,
                        float(os.environ.get("WAREHOUSE_FORKLIFT_SPEED", str(MAX_SPEED))),
                    )
                    self._timeline.play()
                    self._editing = False
                    await omni.kit.app.get_app().next_update_async()
                    await omni.kit.app.get_app().next_update_async()
                    self._editing = True
                    if self._context.get_stage() != stage or cancel.is_set() or self._version != version:
                        raise PlanningCancelled("Physics startup stopped")
                    self._motion.bind()
                    if self._control == "ros2":
                        manager = omni.kit.app.get_app().get_extension_manager()
                        manager.set_extension_enabled_immediate("isaacsim.ros2.core", True)
                        if not manager.is_extension_enabled("isaacsim.ros2.core"):
                            raise RuntimeError("ROS2 core could not start; configure the Isaac ROS2 environment before launching")
                        from .ros_bridge import RosBridge
                        self._ros = RosBridge(self._ros_error)
                        self._ros.gate.arm(True)
                    self._display("Wheel physics active" if self._ros is None else "ROS2 armed; waiting for cmd_vel", 0)
                else:
                    self._motion = RouteMotion(
                        stage, self._forklift, legs, float(os.environ.get("WAREHOUSE_FORKLIFT_SPEED", "1.0")),
                        os.environ.get("WAREHOUSE_FORKLIFT_FORWARD_AXIS", "-Y"),
                    )
                    self._display(*self._motion.advance(0)[:2])
                self._running = True
            finally:
                self._editing = False
        except (PlanningCancelled, asyncio.CancelledError):
            self._running = False
            if self._physical() and self._timeline.is_playing():
                self._timeline.pause()
            self._close_motion()
            if not self._shutdown and self._grid is not None:
                self._message("Route planning stopped; press Start to retry")
            carb.log_info("[warehouse.forklift] Route planning stopped")
        except Exception as error:
            self._running = False
            if self._physical() and self._timeline.is_playing():
                self._timeline.pause()
            self._close_motion()
            if not self._shutdown:
                self._show_error(error)
        finally:
            self._plan_task = None
            if not self._shutdown:
                self._buttons()

    def _stop(self, *, brake=True):
        self._cancel.set()
        if self._active(self._map_task):
            self._map_task.cancel()
        self._running = False
        if (self._motion is not None and getattr(self._motion, "physical", False)
                and self._motion.stage == self._context.get_stage()):
            if self._ros is not None:
                self._ros.gate.arm(False)
            try:
                if brake:
                    self._motion.close()
            finally:
                if self._timeline.is_playing():
                    self._timeline.pause()
        self._message("Stopped - current forklift pose held; Start resumes movement")
        self._buttons()

    def _reset(self):
        if self._active(self._map_task) or self._active(self._plan_task):
            self._show_error(ValueError("Press Stop and wait for the current operation to finish before Reset"))
            return
        stage = self._context.get_stage()
        if stage is None or not stage.GetPrimAtPath(self._forklift):
            self._show_error(ValueError("Open the warehouse scene before resetting the forklift"))
            return
        try:
            self._validate_motion_mode()
        except ValueError as error:
            self._show_error(error)
            return
        if self._physical() and self._timeline.is_stopped():
            self._running = False
            self._cancel.set()
            self._close_motion()
            self._editing = True
            try:
                PhysicalMotion.reset_stopped(stage, self._forklift)
            except Exception as error:
                self._show_error(error)
                return
            finally:
                self._editing = False
            self._display("Forklift reset to its default starting pose. Press Start to run again.", 0)
            self._buttons()
            return
        if self._physical() and self._motion is None and not self._timeline.is_stopped():
            self._editing = True
            try:
                self._motion = PhysicalMotion(self._context.get_stage(), self._forklift, [], None)
                self._motion.bind()
            except Exception as error:
                self._close_motion()
                self._show_error(error)
                return
            finally:
                self._editing = False
        if self._physical() and self._motion is not None:
            self._stop()
            self._editing = True
            try:
                self._motion.reset()
            except Exception as error:
                self._show_error(error)
                return
            finally:
                self._editing = False
            if self._ros is not None:
                self._ros.previous = None
            self._display("Forklift reset to its default starting pose. Press Start to run again.", 0)
            self._buttons()
            return
        elif self._timeline.is_playing():
            self._show_error(ValueError("Stop the timeline before resetting the forklift"))
            return
        self._running = False
        self._cancel.set()
        self._close_motion()
        self._display("Forklift reset to its default starting pose. Press Start to run again.", 0)
        carb.log_info("[warehouse.forklift] Forklift reset to default pose")
        self._buttons()

    def _update(self, event):
        if self._shutdown:
            return
        if self._reference_repairs is not None and self._context.get_stage() != self._reference_repairs.stage:
            self._close_reference_repairs()
        if self._context.get_stage() != self._discovery_stage:
            self._map_invalidated = False
        if self._map_stage is not None and self._context.get_stage() != self._map_stage:
            self._running = False
            self._cancel.set()
            self._discard_map()
            self._map_invalidated = False
            self._close_motion()
            self._close_reference_repairs()
            self._show_error(ValueError("Stage changed; looking for a saved occupancy map on the next update"))
            self._buttons()
            return
        stage = self._context.get_stage()
        if (stage is not None and stage != self._discovery_stage and self._grid is None
                and not self._map_invalidated
                and not self._active(self._map_task) and not self._active(self._plan_task)
                and self._context.get_stage_loading_status()[2] == 0):
            self._discovery_stage = stage
            self._map_task = asyncio.ensure_future(self._restore_map_async())
            self._buttons()
            return
        if not self._running:
            return
        if self._timeline.is_playing() and not self._physical():
            self._stop()
            self._show_error(ValueError("Timeline started; movement stopped to avoid physics conflicts"))
            return
        if self._physical() and not self._timeline.is_playing():
            if self._timeline.is_stopped():
                self._running = False
                self._close_motion()
                self._display("Timeline stopped; default forklift pose restored. Press Start to replan.", 0)
                self._buttons()
            else:
                self._stop()
            return
        self._editing = True
        try:
            if self._ros is not None:
                self._ros.update(self._timeline.get_current_time(), self._motion)
                return
            status, progress, done = self._motion.advance(float(event.payload["dt"]))
            self._running = not done
            self._display(status, progress)
            if done and self._physical():
                self._motion.close()
                self._timeline.pause()
        except Exception as error:
            self._stop()
            if self._motion is not None and getattr(self._motion, "physical", False):
                self._motion.needs_replan = True
            self._show_error(error)
        finally:
            self._editing = False
            self._buttons()

    def _display(self, status, progress):
        self._message(status)
        self._progress.text = f"Progress: {progress * 100:.0f}%"
        self._progress_bar.model.set_value(progress)

    def _message(self, status, *, error=False):
        self._status_heading.text = "ACTION REQUIRED" if error else "STATUS"
        self._status_heading.style = {"font_size": 18, "color": 0xFF6060FF if error else 0xFFE0E0E0}
        self._status.text = status

    def _ros_error(self, error):
        self._stop()
        self._show_error(error)

    def _show_error(self, error):
        self._message(f"Stopped: {error}", error=True)
        carb.log_error(f"[warehouse.forklift] {error}")

    def on_shutdown(self):
        self._shutdown = True
        try:
            if self._motion is not None and getattr(self._motion, "physical", False):
                if self._context.get_stage() == self._motion.stage and self._timeline.is_playing():
                    self._timeline.pause()
            self._cancel.set()
            if self._active(self._map_task):
                self._map_task.cancel()
            if self._active(self._plan_task):
                self._plan_task.cancel()
            self._subscription = None
            self._discard_map()
            self._close_motion()
            self._close_reference_repairs()
            self._executor.shutdown(wait=False, cancel_futures=True)
            if self._window is not None:
                self._window.destroy()
                self._window = None
        finally:
            settings = carb.settings.get_settings()
            for path, (previous, applied) in self._render_settings.items():
                if settings.get(path) == applied:
                    if previous is None:
                        settings.destroy_item(path)
                    else:
                        settings.set(path, previous)
            self._render_settings.clear()
