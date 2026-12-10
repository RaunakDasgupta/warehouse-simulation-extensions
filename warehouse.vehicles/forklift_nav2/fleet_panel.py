"""Fleet inspector; mission dispatch belongs to Warehouse Fleet Management."""

import omni.ui as ui

from .fleet_roster import roster
from .fleet_state import details


def _commission(stage, ids):
    from .fleet_control import commission_fleet_controls
    return commission_fleet_controls(stage, ids)


def _live_ids(stage):
    from .fleet_control import commissioned_fleet_ids
    return commissioned_fleet_ids(stage)


class FleetPanel:
    def __init__(self, context, timeline):
        self.context, self.timeline = context, timeline
        self.frame = ui.Frame(visible=False)
        self.hosted = False
        self.stage = self.handle = self.snapshot = None
        self.approved = set()
        self.owned = ()
        self.message = ""
        # Set by the extension: start/stop return a message, status returns {vehicle: state}. Only the hosted tab draws them.
        self.stacks_start = self.stacks_stop = self.stacks_status = None
        self.stacks_message = ""

    def stacks_run(self, action):
        try:
            self.stacks_message = action()
        except Exception as error:
            self.stacks_message = str(error)
        if self.stage is not None:
            self.refresh(self.stage)

    def attach(self, frame):
        """Draw into a frame owned by another window (the Simulator's Vehicles tab); that window decides when it is shown."""
        self.frame.visible = False
        self.frame, self.hosted, self.snapshot = frame, True, None

    def _show(self, visible):
        if not self.hosted:
            self.frame.visible = visible

    def leave(self):
        if self.handle is not None:
            # Kit queues timeline changes. Commit the stop before editing a live
            # graph, but never stop the replacement stage to clean up the old one.
            if self.stage == self.context.get_stage() and not self.timeline.is_stopped():
                self.timeline.stop()
                self.timeline.commit()
            self.handle.close()
            self.handle = None
        self.approved.clear()
        self.owned = ()
        self.stacks_message = ""
        if self.snapshot is not None:
            self.frame.clear()  # Drop row callbacks that reference the previous stage.
        self.stage = self.snapshot = None
        self.message = ""
        self._show(False)

    def _current(self, stage):
        return (stage == self.stage and stage == self.context.get_stage()
                and bool(stage.GetPrimAtPath("/World/Fleet/Missions")))

    def _select(self, stage, name):
        if self._current(stage):
            target = next((r.target for r in roster(stage) if r.name == name), "")
            if target:
                self.context.get_selection().set_selected_prim_paths([target], True)

    def _approve(self, stage, name):
        if not self._current(stage) or self.handle is not None or not self.timeline.is_stopped():
            return
        if any(r.name == name and r.eligible for r in roster(stage)):
            self.approved.symmetric_difference_update([name])
        self.refresh(stage)

    def _apply(self, stage):
        if not self._current(stage) or not self.timeline.is_stopped() or self.handle is not None:
            return
        ids = tuple(sorted(self.approved))
        try:
            if not ids or not self.approved <= {r.name for r in roster(stage) if r.eligible}:
                raise ValueError("Check readiness and approve each robot first.")
            self.handle = _commission(stage, ids)
            self.owned = ids
            self.message = "Scoped controls installed: " + ", ".join(ids)
        except Exception as error:
            self.message = f"Commissioning refused: {error}"
        self.approved.clear()
        self.refresh(stage)

    def _release(self, stage):
        if self._current(stage) and self.handle is not None and self.timeline.is_stopped():
            self.leave()
            self.refresh(stage)

    def _pose(self, row):
        """The chassis position PhysX reports while the simulation runs; otherwise None."""
        if not row.target or self.timeline.is_stopped():
            return None
        try:
            from omni.physx import get_physx_interface

            chassis = row.target + ("/Chassis" if row.role == "pallet" else "/chassis_link")
            pose = get_physx_interface().get_rigidbody_transformation(chassis)
            x, y, _ = pose["position"] if pose and pose["ret_val"] else (None, None, None)
            return (x, y) if x is not None else None
        except Exception:
            return None

    def refresh(self, stage):
        if stage != self.stage:
            self.leave()
            self.stage = stage
        rows = roster(stage)
        if self.handle is not None and not set(self.owned) <= {
                r.name for r in rows if r.ready and r.valid_binding and r.control}:
            self.leave()
            self.stage = stage
            self.message = "Fleet readiness or control binding changed. Controls released; approve again."
            rows = roster(stage)
        stopped = self.timeline.is_stopped()
        self.approved.intersection_update(r.name for r in rows if r.eligible and stopped)
        live = _live_ids(stage) if any(r.control for r in rows) else frozenset()
        stacks = tuple(sorted(self.stacks_status().items())) if self.hosted and self.stacks_status else ()
        state = (rows, stopped, live, frozenset(self.approved), self.owned, self.message, stacks, self.stacks_message)
        if self.snapshot == state:
            return
        self.snapshot = state
        self.frame.clear()
        self._show(True)
        if self.hosted:
            from . import fleet_panel_view

            fleet_panel_view.draw(self, stage, rows, live, stopped)
            return
        with self.frame, ui.VStack(spacing=8):
            ui.Label("Fleet vehicles", height=30, style={"font_size": 22})
            ui.Label("For mission dispatch, use the FMS tab." if self.hosted else "For mission dispatch, open Warehouse Fleet Management.", height=30)
            with ui.ScrollingFrame():
                with ui.VStack(spacing=8):
                    if not rows:
                        ui.Label("No vehicle records on this stage.")
                    for row in rows:
                        status = ("Scoped controls ready" if row.name in live else
                                  "Commissioned here; unavailable" if row.name in self.owned else
                                  "Control graph present" if row.control else "Not commissioned")
                        ui.Label(f"{row.name}  |  {row.role}  |  {row.namespace}", height=22)
                        ui.Label(f"{row.physical}  |  dispatchReady: {row.ready}  |  {status}", height=22)
                        for line in details(stage, row, live, self._pose(row)):
                            ui.Label(line, height=20)
                        with ui.HStack(height=28):
                            ui.Button("Select robot", enabled=bool(row.target),
                                      clicked_fn=lambda name=row.name: self._select(stage, name))
                            ui.Button("Withdraw approval" if row.name in self.approved else "Approve robot",
                                      enabled=stopped and row.eligible and self.handle is None,
                                      clicked_fn=lambda name=row.name: self._approve(stage, name))
            ui.Label("Stop the timeline to approve, commission or release controls.", height=24)
            with ui.HStack(height=32):
                ui.Button("Commission approved", enabled=stopped and bool(self.approved),
                          clicked_fn=lambda: self._apply(stage))
                ui.Button("Release controls", enabled=stopped and self.handle is not None,
                          clicked_fn=lambda: self._release(stage))
            ui.Label(self.message, height=42, word_wrap=True)
