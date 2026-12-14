"""Kit layer of the Fleet Management page (shared warehouse_ui widgets), drawn as a tab of the Simulator window. The extension keeps the
logic and updates these widgets by name (`rows[vehicle]`, `status`, `queue_label`, the buttons...). Imported lazily, never by tests."""
import omni.ui as ui

from warehouse_ui import widgets as w

from .fleet_console import example_movements

LEGEND = (("One-way lane", "Travel follows the arrows.", "line_done"),
          ("Two-way connection", "Either direction, subject to grants.", "line_blue"),
          ("Controlled junction", "Wait upstream for FMS permission.", "line_current"))
LEFT_WIDTH = 500


def build_page(ext, title=None, legend=None):
    """Draw the FMS page into the current container (a tab of the Simulator window). The extension keeps the widgets it updates by name."""
    ext.provider = ui.ByteImageProvider()
    ext.activate_button = w.IconButton("Activate validated draft", "check", lambda: ext._act(ext._activate_draft), primary=True)
    ext.activate_button.enabled = False
    ext.refresh_button = w.IconButton("Refresh scene", "reset", lambda: ext._act(ext._discover))
    ext.revision_pill = w.StatusPill("Route revision: not read yet", False)
    ext.rows = {}
    with ui.VStack(spacing=8):
        w.toolbar([ext.refresh_button, ext.activate_button, ext.revision_pill], "Fleet Management (FMS)   |   ROS 2 / Nav2")
        ext.revision_label = w.StatusLabel("Route revision: not read yet")
        with ui.ScrollingFrame(horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF):
            with ui.HStack(spacing=10, height=1280):
                with ui.VStack(width=ui.Pixel(LEFT_WIDTH), spacing=10, height=1280):
                    map_panel(ext)
                    legend_panel(ext)
                with ui.VStack(spacing=10, height=1280):
                    vehicles_panel(ext)
                    dispatch_panel(ext)
                    queue_panels(ext)
                    interlock_panel(ext)
        ext.status = w.TextBlock("Open a fleet scene to inspect routes.", width_chars=150)


def map_panel(ext):
    with w.panel("Route map", height=690, subtitle="from the active route revision"):
        with ui.ZStack(height=620):
            ui.Rectangle(name="input")
            ui.ImageWithProvider(ext.provider, fill_policy=ui.IwpFillPolicy.IWP_PRESERVE_ASPECT_FIT)


def legend_panel(ext):
    with w.panel("Guide legend", height=500):
        for heading, note, line in LEGEND:
            with ui.HStack(height=44, spacing=10):
                with ui.VStack(width=44):
                    ui.Spacer()
                    ui.Rectangle(height=4, name=line)
                    ui.Spacer()
                with ui.VStack(spacing=0):
                    w.label(heading, "", height=22)
                    w.label(note, "small", height=18)
        w.label("Color shows direction, not vehicle type.", "green", height=26)
        w.rule()
        w.label("Example movements", "section", height=28)
        ext.movements_box = ui.Frame(height=260)
        ext.movements_box.set_build_fn(lambda: movements_block(ext))


def movements_block(ext):
    items = example_movements(ext.stage, "/World/Fleet/Missions") if ext.stage else []
    with ui.VStack(spacing=6, height=0):
        for heading, ends, note in items[:6]:
            w.label(f"{heading}: {ends}", "", height=20)
            w.label(note, "small", height=16)
        if not items:
            w.label("Open a fleet scene to list its transport legs.", "muted")


def vehicles_panel(ext):
    with w.panel("Vehicles", height=300, subtitle="select a robot to inspect or assign it"):
        ext.rows = {}
        for vehicle in ext.vehicle_ids:
            with ui.HStack(height=36, spacing=10):
                w.IconButton(vehicle, "forklift", lambda v=vehicle: ext._select(v), width=120).build()
                ext.rows[vehicle] = w.StatusLabel("Discovering...")
        with ui.HStack(height=34, spacing=8):
            w.IconButton("Auto assign", "play", lambda: ext._select(None)).build()
            ext.rig_button = w.IconButton("Select rig in scene", "target", lambda: ext._act(ext._select_rig))
            ext.rig_button.enabled = False
            ext.rig_button.build()
        ext.selection = w.StatusLabel("Assignment: automatic")


def dispatch_panel(ext):
    with w.panel("Dispatch", height=330):
        with ui.HStack(height=34, spacing=10):
            w.label("Journey leg", "muted", width=ui.Pixel(90), height=34)
            ext.route = ui.ComboBox(0, *ext.routes, height=34)
        ext.journey = w.StatusLabel("")
        with ui.HStack(height=30, spacing=10):
            ext.auto_box = ui.CheckBox(width=22)
            ext.auto_box.model.set_value(True)
            w.label("Run the journeys automatically while the run is running (spawn, dispatch, pickup, placement)", "small", height=30)
        with ui.HStack(height=34, spacing=10):
            w.label("Load ID", "muted", width=ui.Pixel(90), height=34)
            ext.load = w.field()
            w.label("Priority", "muted", width=ui.Pixel(64), height=34)
            ext.priority = w.field("int", width=ui.Pixel(70))
            ext.priority.model.set_value(5)
        with ui.HStack(height=34, spacing=8):
            ext.check_button = w.IconButton("Check route", "check", lambda: ext._act(ext._check))
            ext.check_button.build()
            ext.dispatch_button = w.IconButton("Dispatch (queued)", "play", lambda: ext._act(ext._dispatch), primary=True)
            ext.dispatch_button.enabled = False
            ext.dispatch_button.build()
        with ui.HStack(height=34, spacing=8):
            ext.release_button = w.IconButton("Source released", "check", lambda: ext._act(ext._release))
            ext.placed_button = w.IconButton("Destination placed", "pin", lambda: ext._act(ext._placed))
            ext.replan_button = w.IconButton("Replan", "reset", lambda: ext._act(lambda: ext.ops.replan(ext.selected)))
            ext.cancel_button = w.IconButton("Cancel", "stop", lambda: ext._act(lambda: ext.ops.cancel(ext.selected)))
            for button in (ext.release_button, ext.placed_button, ext.replan_button, ext.cancel_button):
                button.enabled = False
                button.build()


def queue_panels(ext):
    with w.panel("Queue", height=250, subtitle="priority first, oldest first"):
        ext.queue_label = w.TextBlock("Queue: empty", width_chars=70)
    with w.panel("Held resources", height=250):
        ext.held_label = w.TextBlock("Held resources: none", width_chars=70)


def interlock_panel(ext):
    with w.panel("Interlock", height=130):
        with ui.HStack(height=34, spacing=10):
            ext.verified = ui.CheckBox(width=22)
            w.label("I verified the stopped robot and no active Nav2 goal.", "", height=34)
            ext.clear_button = w.IconButton("Clear selected interlock", "check", lambda: ext._act(ext._clear), width=210)
            ext.clear_button.enabled = False
            ext.clear_button.build()
        w.info_line("Source release is an operator handoff. Arrival is not proof of load transfer or WMS completion.")
