"""The fleet vehicles panel drawn with the shared warehouse_ui widgets, for the Simulator's Vehicles tab. Only imported when the panel is
hosted there; the standalone panel keeps its plain widgets."""
import omni.ui as ui

from warehouse_ui import widgets as w

from .fleet_state import details


def status_text(row, live, owned):
    if row.name in live:
        return "Scoped controls ready"
    if row.name in owned:
        return "Commissioned here; unavailable"
    return "Control graph present" if row.control else "Not commissioned"


def stack_panel(panel, names):
    """Start/stop one namespaced Nav2 stack per vehicle, with a status line each."""
    if panel.stacks_status is None:
        return
    states = panel.stacks_status()
    lines = [f"{name}: {states.get(name, 'stopped')}" for name in names]
    with w.panel("Nav2 stacks", height=24 + 20 * (len(lines) + 1) + 34 + 40):
        with ui.HStack(height=34, spacing=8):
            start = w.IconButton("Start Nav2 stacks", "play", lambda: panel.stacks_run(panel.stacks_start), primary=True)
            stop = w.IconButton("Stop Nav2 stacks", "stop", lambda: panel.stacks_run(panel.stacks_stop))
            start.build()
            stop.build()
        for line in lines:
            w.label(line, "muted")
        w.StatusLabel(panel.stacks_message or "")


def draw(panel, stage, rows, live, stopped):
    with panel.frame, ui.VStack(spacing=8):
        w.toolbar([], "Vehicles: approve and commission")
        stack_panel(panel, [row.name for row in rows])
        w.info_line("Mission dispatch is in the FMS tab. Stop the timeline to approve, commission or release controls.")
        with ui.ScrollingFrame(horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF):
            with ui.VStack(spacing=8, height=0):
                if not rows:
                    w.label("No vehicle records on this stage.", "muted")
                for row in rows:
                    lines = details(stage, row, live, panel._pose(row))
                    with w.panel(f"{row.name}   |   {row.role}   |   {row.namespace}", height=24 + 22 * (1 + len(lines)) + 34 + 34):
                        w.label(f"{row.physical}   |   dispatchReady: {row.ready}   |   {status_text(row, live, panel.owned)}", "")
                        for line in lines:
                            w.label(line, "muted")
                        with ui.HStack(height=34, spacing=8):
                            select = w.IconButton("Select robot", "target", lambda name=row.name: panel._select(stage, name))
                            select.enabled = bool(row.target)
                            approve = w.IconButton("Withdraw approval" if row.name in panel.approved else "Approve robot", "check",
                                                   lambda name=row.name: panel._approve(stage, name))
                            approve.enabled = stopped and row.eligible and panel.handle is None
                            select.build()
                            approve.build()
        with ui.HStack(height=36, spacing=8):
            commission = w.IconButton("Commission approved", "play", lambda: panel._apply(stage), primary=True)
            commission.enabled = stopped and bool(panel.approved)
            release = w.IconButton("Release controls", "stop", lambda: panel._release(stage))
            release.enabled = stopped and panel.handle is not None
            commission.build()
            release.build()
        w.StatusLabel(panel.message or "")
