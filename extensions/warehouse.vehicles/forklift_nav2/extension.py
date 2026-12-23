"""The Warehouse Vehicles extension: the fleet panel, commissioning and the per-vehicle ROS stacks."""

import os

import carb
import omni.ext
import omni.kit.app
import omni.timeline
import omni.ui as ui
import omni.usd

from .coarse_map import coarse_map
from .fleet_panel import FleetPanel
from .fleet_roster import roster
from .fleet_stacks import FleetStacks, motion_for, spec_for
from .process import ZENOH_CLIENT, router_problem

# Applied while the extension runs and put back on shutdown: light viewport shading for the large scene, and Fabric poses for the renderer.
SETTINGS = {
    "/rtx/minimal/mode": 3,
    "/rtx/rendermode": "MinimalRendering",
    "/rtx/materialDb/syncLoads": False,
    "/rtx/hydra/materialSyncLoads": False,
    "/physics/fabricEnabled": True,
    "/physics/fabricUpdateTransformations": True,
}


def _is_fleet(stage):
    return bool(stage and stage.GetPrimAtPath("/World/Fleet/Missions"))


class WarehouseVehiclesExtension(omni.ext.IExt):
    _window = None

    def on_startup(self, ext_id):
        # Isaac's own ROS bridge reads this when it first publishes, on Play: through the router, like every robot process (process.py)
        os.environ.setdefault("ZENOH_CONFIG_OVERRIDE", ZENOH_CLIENT)
        self._context = omni.usd.get_context()
        self._timeline = omni.timeline.get_timeline_interface()
        settings = carb.settings.get_settings()
        self._previous_settings = {path: settings.get(path) for path in SETTINGS}
        for path, value in SETTINGS.items():
            settings.set(path, value)
        try:
            from warehouse_ui import hub, logs  # the Simulator's window and its Logs tab
        except ImportError:  # the standalone vehicles package keeps its own window
            hub = logs = None
        self._fleet_stacks = FleetStacks(coarsen=coarse_map, report=logs and logs.report)
        self._stacks_stage = None  # the stage whose stacks run (or stand by)
        self._in_fleet = False
        self._window = ui.Window("Warehouse Vehicles", width=560, height=640, visible=False)
        with self._window.frame:
            self._fleet_panel = FleetPanel(self._context, self._timeline)
        self._fleet_panel.stacks_start = self.start_stacks
        self._fleet_panel.stacks_stop = self.stop_stacks
        self._fleet_panel.stacks_status = self.stack_status
        self._subscription = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
            self._update, name="warehouse.vehicles.update")
        self._hub = hub
        if hub is not None:
            hub.register("Vehicles", self)

    def build_page(self):
        """Host the fleet vehicles panel in another window (the Simulator's Vehicles tab); this window then stays hidden."""
        self._fleet_panel.attach(ui.Frame())
        self._window.visible = False

    def set_visible(self, visible):
        pass

    def start_stacks(self, names=None, corridors=None):
        """Launch one namespaced Nav2 stack per fleet vehicle, or only those in `names` (running ones are left alone). With `names` empty
        the fleet is put on standby: the FMS then starts a vehicle's stack when it first needs it (dry run 6: five stacks starved the PC).
        `corridors`: vehicle -> [(lane points, half width)], the only floor its Nav2 may plan on; without one it is the whole map."""
        stage = self._context.get_stage()
        if not _is_fleet(stage):
            raise ValueError("Open the fleet scene to start its Nav2 stacks.")
        if problem := router_problem():
            raise ValueError(problem)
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
        test = settings.get_as_bool("/exts/warehouse.vehicles/testMotion")
        for spec in specs:
            spec["corridor"] = (corridors or {}).get(spec["vehicle"])
            spec["monitor"] = settings.get_as_bool("/exts/warehouse.vehicles/obstacleDetection")  # it stops a vehicle that gets no scan
            spec.update(motion_for(spec["role"], cruise, forklift, test))
        self._stacks_stage = stage
        self._fleet_stacks.start(specs)
        started = ", ".join(spec["vehicle"] for spec in specs)
        message = f"Nav2 stacks starting: {started}." if started else "Nav2 stacks on standby: each starts when the FMS needs its vehicle."
        if settings.get_as_bool("/exts/warehouse.vehicles/fleetRviz"):
            try:
                self._fleet_stacks.open_view(stage)
            except Exception as error:  # the view is optional: the run goes on without it
                message += f" Fleet RViz not opened: {error}."
        return message + (f" Could not configure: {', '.join(problems)}." if problems else "")

    def stop_stack(self, vehicle):
        self._fleet_stacks.stop_one(vehicle)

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
        if panel.handle is not None:
            panel._release(stage)  # the previous run's controls: a new run installs its own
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

    def _update(self, _event):
        stage = self._context.get_stage()
        fleet = _is_fleet(stage)
        if fleet != self._in_fleet:
            self._in_fleet = fleet
            self._window.visible = fleet and not self._fleet_panel.hosted
            if not fleet:
                self.stop_stacks()
                self._fleet_panel.leave()
        if not fleet:
            return
        self._fleet_stacks.poll()
        if self._stacks_stage is not None and self._stacks_stage != stage:
            self.stop_stacks()
        self._fleet_panel.refresh(stage)

    def on_shutdown(self):
        if self._window is None:
            return
        self._subscription = None
        try:
            if self._hub is not None:
                self._hub.unregister("Vehicles", self)
            self._fleet_panel.leave()
        finally:
            self._fleet_stacks.stop()
            self._window.destroy()
            self._window = None
            settings = carb.settings.get_settings()
            for path, previous in self._previous_settings.items():
                if settings.get(path) != SETTINGS[path]:
                    continue  # changed by someone else since
                if previous is None:
                    settings.destroy_item(path)
                else:
                    settings.set(path, previous)
