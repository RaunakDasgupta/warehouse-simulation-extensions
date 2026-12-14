"""Kit layer of the Simulator window, built from the shared warehouse_ui widgets. All data comes from `setup_view`, `run_control`
and `route_editor` (plain Python); this file only lays it out. Loaded lazily by the extension, never imported by tests."""
import importlib.util
import sys
from pathlib import Path

import omni.ui as ui

from warehouse_ui import widgets as w
from warehouse_ui.theme import COLORS as C

FLEET_PORTS = "/World/Fleet/Ports/"
SLOT_KINDS = {"empty": "off", "occupied": "ok", "reserved": "warn", "unknown": "bad"}
EMBEDDED = ("WMS", "FMS", "Vehicles")  # tabs drawn by the other extensions through warehouse_ui.hub; they open no window of their own


def commissioning_view():
    """The commissioning layer, loaded on first use the way the extension loads this file."""
    name = "warehouse_simulator_commissioning_view"
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("commissioning_view.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def build_pages(sim):
    """One persistent frame per embedded tab, built once so each extension keeps updating its own widgets while its tab is hidden."""
    from warehouse_ui import hub

    sim._pages = {}
    for name in EMBEDDED:
        frame = ui.Frame(visible=False)
        with frame:
            owner = hub.get(name)
            if owner is None:
                w.label(f"The {name} extension is not enabled, so this tab has nothing to show.", "muted")
            else:
                owner.build_page()
        sim._pages[name] = frame


def show_tab(sim):
    """Show the frame of the selected tab (the Simulator's own tabs share `_setup_frame`) and tell each extension whether its page is showing."""
    from warehouse_ui import hub

    fleet = getattr(sim, "_fleet_scene", False)
    selected = getattr(sim, "_tab_name", "Overview")
    sim._setup_frame.visible = fleet and selected not in EMBEDDED
    for name, frame in sim._pages.items():
        frame.visible = fleet and name == selected
        owner = hub.get(name)
        if owner is not None and hasattr(owner, "set_visible"):
            owner.set_visible(fleet and name == selected)


def build(sim, title, tabs):
    """Create the window and every named widget the extension updates later."""
    sim._window = ui.Window(title, width=1180, height=860, visible=True)
    w.apply_style(sim._window)
    sim._discover_button = w.IconButton("Discover & Validate", "play", sim._discover, primary=True)
    sim._initialize_button = w.IconButton("Initialize Run", "gear", lambda: sim._run_action("initialize"))
    sim._start_button = w.IconButton("Start", "play", lambda: sim._run_action("start"))
    sim._pause_run_button = w.IconButton("Pause", "pause", lambda: sim._run_action("pause"))
    sim._stop_button = w.IconButton("Stop", "stop", lambda: sim._run_action("stop"))
    sim._reset_run_button = w.IconButton("Reset", "reset", lambda: sim._run_action("reset"))
    sim._run_button = w.IconButton("Run real mission", "play", sim._run_from_ui, primary=True)
    sim._pause_button = w.IconButton("Pause / resume", "pause", sim._toggle_pause)
    sim._reset_button = w.IconButton("Reset", "reset", sim._reset)
    fleet_buttons = (sim._discover_button, sim._initialize_button, sim._start_button, sim._pause_run_button, sim._stop_button, sim._reset_run_button)
    legacy_buttons = (sim._run_button, sim._pause_button, sim._reset_button)
    for button in (*fleet_buttons, *legacy_buttons):
        button.visible = False  # the mode is known once the stage is read (see set_mode)
    sim._records, sim._selected_prim, sim._tab_name = [], None, "Overview"
    with sim._window.frame:
        with ui.ZStack():
            ui.Rectangle(name="window")
            with w.inset(14, 8, 14, spacing=6):
                sim._heading, sim._subtitle = w.header(title, "warehouse.simulator", [*fleet_buttons, *legacy_buttons])
                with ui.HStack(height=24, spacing=12):
                    sim._run_row = ui.HStack(width=ui.Fraction(1), visible=False)
                    with sim._run_row:
                        sim._run_label = w.StatusLabel("No run")
                    sim._status_label = w.StatusLabel("Loading warehouse scene...")
                    sim._progress_label = w.StatusLabel("0%", width=ui.Pixel(150), alignment=ui.Alignment.RIGHT_CENTER)
                sim._tab_row = ui.Frame(height=44, visible=False)
                sim._tab_row.set_build_fn(lambda: w.TabBar(tabs, sim._tab_name, sim._set_tab).build())
                sim._setup_frame = ui.ScrollingFrame(visible=False, horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF)
                sim._setup_frame.set_build_fn(sim._build_setup)
                build_pages(sim)
                sim._footer = ui.Label("Movement is executed inside Isaac Sim; WMS receives telemetry only.", height=24,
                                       alignment=ui.Alignment.LEFT_CENTER)
                sim._footer_frame = ui.Frame(height=30, visible=False)
                sim._footer_frame.set_build_fn(lambda: footer(sim))
    return sim._window


def set_mode(sim, fleet):
    """Show the fleet controls and tabs for a fleet scene, or the single-mission controls for the legacy scene."""
    for button in (sim._discover_button, sim._initialize_button, sim._start_button, sim._pause_run_button, sim._stop_button, sim._reset_run_button):
        button.visible = fleet
    for button in (sim._run_button, sim._pause_button, sim._reset_button):
        button.visible = not fleet
    sim._run_row.visible = fleet
    sim._tab_row.visible = fleet
    sim._footer_frame.visible = fleet
    sim._footer.visible = not fleet
    sim._tab_row.rebuild()


def footer(sim):
    stage = sim._stage
    chips = [] if stage is None or not getattr(sim, "_fleet_scene", False) else sim._setup_view.chips(stage)
    with ui.HStack(height=30, spacing=24):
        for text, ok in chips[:-1]:
            w.check_chip(text, ok)
        ui.Spacer()
        if chips:
            w.check_chip(*chips[-1])


def run_colors(ok):
    return {"color": C["green_text"] if ok else C["amber"], "font_size": 14}


# ---- tabs ------------------------------------------------------------------------------------------------------------------

def tab(sim, stage):
    name = getattr(sim, "_tab_name", "Overview")
    if name in EMBEDDED:
        return
    builders = {"Setup": setup_tab, "Overview": overview_tab, "Fleet": fleet_tab, "Loads and stations": loads_and_stations_tab,
                "Logs": logs_tab}
    builders.get(name, overview_tab)(sim, stage)


def loads_and_stations_tab(sim, stage):
    """Both halves of the ledger: where each load is, and which station slot holds it."""
    stations_tab(sim, stage)
    loads_tab(sim, stage)


def setup_tab(sim, stage):
    sv = sim._setup_view
    counts = sv.summary(stage)
    scene = stage.GetRootLayer().GetDisplayName()
    with w.panel("Warehouse configuration", height=186):
        with ui.HStack(spacing=12):
            with ui.VStack(spacing=8):
                w.form_row("Profile", "Phase 1 fleet" if getattr(sim, "_fleet_scene", False) else "Legacy single mission", 70)
                with ui.HStack(height=34, spacing=10):
                    with ui.VStack():
                        w.form_row("Stage", scene, 70)
                    w.IconButton("Open prepared scene", "folder", sim._open_prepared_scene).build()
                w.info_line(f"Inventory owner: WMS   |   Source: {sim._api_url() or 'storefront API URL not set'}", "doc")
            ui.Spacer(width=8)
            w.tile("forklift", counts["vehicles"], "vehicles", 150)
            w.tile("pin", counts["access_points"], "load access points", 196)
            w.tile("cube", counts["load_templates"], "load templates", 176)
    rows = sv.access_point_rows(stage)
    selected_port = sim._selected_port() or (rows[0][0] if rows else None)
    selected = next((i for i, row in enumerate(rows) if row[0] == selected_port), None)
    height = w.table_height(len(rows), 32, 20)
    with ui.HStack(spacing=10, height=height):
        with w.panel("Load access points"):
            w.table([("Point", 190), ("Role", 230), ("Spawn", 0)],
                    [[name, role, ("chip", spawn, "ok" if spawn == "Allowed" else "off")] for name, role, spawn in rows],
                    selected=selected, on_select=lambda i: _select_port(sim, rows[i][0]), row_height=32)
        with ui.HStack(width=ui.Pixel(400)):
            point_panel(sim, stage, selected_port, height)
    cards = sv.template_cards(stage)
    with w.panel("Reusable load templates", height=206):
        with ui.HStack(spacing=10, height=96):
            for thumb, caption, size, geometry in cards:
                w.thumb_card(thumb, caption, (size, geometry), 270)
            ui.Spacer()
        with ui.HStack(spacing=24, height=22):
            w.info_line("WMS selects contents.", "info")
            w.info_line("Simulator creates the requested physical load.", "info")
    with w.panel("Load creation rule", height=94):
        with ui.HStack(spacing=14):
            with ui.VStack(width=44):
                ui.Spacer()
                w.icon_image("doc", 36, "#76B900")
                ui.Spacer()
            with ui.VStack(spacing=2):
                w.label(sv.RULE_TITLE, "section", height=26)
                w.label(sv.RULE_TEXT, "muted", height=22)
    route_panel(sim)


def _select_port(sim, name):
    sim._selected_prim = FLEET_PORTS + name
    sim._setup_frame.rebuild()


def point_panel(sim, stage, port, height):
    sv = sim._setup_view
    with w.panel(f"Selected point: {port}" if port else "Selected point", height=height):
        if not port:
            w.label("Choose an access point in the table.", "muted")
            return
        form = sv.point_form(stage, port, sim._slots)
        cv = commissioning_view()
        docking = cv.model().status(stage)["ports"].get(port, {"valid": False, "source": None})
        for key in ("System", "Role", "Occupancy", "Placement Xform"):
            w.form_row(key, form[key], 120)
        with ui.HStack(height=34, spacing=8):
            w.IconButton("Select in scene", "target", sim._select_in_scene).build()
            if form["Role"] == "Source release":
                can = sim._spawn is None and sv.next_planned_load(stage, port, sim._loads) is not None
                button = w.IconButton("Create next load here", "cube", lambda p=port: sim._start_spawn(p))
                button.enabled = can
                button.build()
        with ui.HStack(height=34, spacing=8):
            validate = w.IconButton("Validate docking (manual)", "check", lambda p=port: cv.act(sim, sim._set_port_validated, p, True))
            validate.enabled = not docking["valid"]
            validate.build()
            clear = w.IconButton("Clear docking", "reset", lambda p=port: cv.act(sim, sim._set_port_validated, p, False))
            clear.enabled = docking["valid"]
            clear.build()
        w.info_line(f"Placement validated: {form['Placement validated']}   |   Docking validated: {'yes' if docking['valid'] else 'no'}"
                    + (f" ({docking['source']})" if docking["source"] else ""), "info")
        w.info_line("Vehicle docking uses a separate marker.", "info")
        if sim._spawn_message:
            w.TextBlock(sim._spawn_message, "amber", 60)


def route_panel(sim):
    from_editor = sim._route_editor
    draft, outcome = sim._draft, sim._route_outcome
    state = from_editor.controls(draft.hash if draft else "", outcome, sim._route_history)
    issues = from_editor.issue_lines(outcome.issues) if outcome is not None and draft is not None and outcome.hash == draft.hash and not outcome.passed else []
    history = sim._route_history[:5]
    height = 10 + 24 + 8 + 22 + 22 + 34 + 8 + len(issues) * 20 + (22 if sim._route_message else 0) + len(history) * 20 + 24
    with w.panel("Route network", height=height, subtitle="draft layer config/fleet_routes.usda"):
        w.label("Draft not loaded yet. Press Load draft or Validate draft." if draft is None else
                f"{draft.nodes} nodes   |   {draft.edges} lanes   |   {draft.junctions} controlled junctions   |   hash {draft.hash[:12]}…", "muted")
        w.TextBlock(state.state, "", 120)
        for line in issues:
            w.TextBlock(line, "amber", 120)
        with ui.HStack(height=34, spacing=8):
            w.IconButton("Load draft", "file", sim._load_route_draft).build()
            validate = w.IconButton("Validate draft", "check", sim._validate_route)
            validate.enabled = sim._route_future is None
            validate.build()
            save = w.IconButton("Save as revision", "doc", sim._save_route, primary=state.save and sim._route_future is None)
            save.enabled = state.save and sim._route_future is None
            save.build()
        if sim._route_message:
            w.TextBlock(sim._route_message, "muted", 120)
        for revision in history:
            check = (revision.get("validation") or {}).get("passed")
            w.label(f"Revision {revision['number']}: {revision['status']}, validated: "
                    f"{'yes' if check else 'no' if check is False else 'not yet'}, {revision['nodes']} nodes, {revision['edges']} lanes", "small")


def overview_tab(sim, stage):
    sv = sim._setup_view
    counts = sv.summary(stage)
    chip = sim._run_control.run_chip(sim._run, sim._run_error)
    by_state = {}
    for load in sim._loads:
        by_state[load.get("state")] = by_state.get(load.get("state"), 0) + 1
    held = [s for s in sim._slots if s.get("state") != "empty" or s.get("blocked")]
    with ui.HStack(spacing=10, height=78):
        w.tile("forklift", counts["vehicles"], "vehicles", 190)
        w.tile("pin", counts["access_points"], "load access points", 230)
        w.tile("cube", counts["load_templates"], "load templates", 210)
        w.tile("doc", len(sim._loads), "loads in the ledger", 230)
        w.tile("target", f"{len(held)}/{len(sim._slots)}", "station slots in use", 230)
    with w.panel("Run", height=90):
        w.info_line(chip.label, "ok_circle" if chip.ok else "bad_circle", "#FFFFFF")
    with w.panel("Loads by state", height=w.table_height(len(by_state) or 1, 32)):
        w.table([("State", 260), ("Loads", 0)], [[("chip", str(state), None), str(count)] for state, count in sorted(by_state.items(), key=str)]
                or [["none reported", ""]], row_height=32)


def fleet_tab(sim, stage):
    rows = sim._setup_view.vehicle_rows(stage)
    with w.panel("Fleet vehicles", height=w.table_height(len(rows) or 1, 32)):
        w.table([("Vehicle", 160), ("Role", 160), ("ROS namespace", 220), ("Dispatch", 0)],
                [[name, role, ns, ("chip", approval, "ok" if approval == "Approved" else "off")] for name, role, ns, approval in rows]
                or [["no vehicles discovered", "", "", ""]], row_height=32)
    commissioning_view().section(sim, stage)
    text = sim._fleet_details.text or "No fleet transport legs discovered."
    block_lines = sum(max(1, len(line) // 110 + 1) for line in text.split("\n"))
    with w.panel("Transport legs", height=10 + 24 + 8 + block_lines * 20 + 20):
        w.TextBlock(text)


def loads_tab(sim, stage):
    rows = [[load["id"], load["orderId"], ("chip", str(load.get("state")), None), str(load.get("location", "—")), str(load.get("vehicle", "—"))]
            for load in sim._loads]
    with w.panel("Load ledger", height=w.table_height(len(rows) or 1, 32)):
        w.table([("Load", 150), ("Order", 130), ("State", 170), ("Location", 190), ("Vehicle", 0)], rows or [["no loads reported", "", "", "", ""]], row_height=32)
    in_scene = sim._load_spawn.scene_loads(stage)
    ledger = {load["id"] for load in sim._loads}
    stray = sorted(set(in_scene) - ledger) if sim._loads else []
    duplicates = sim._load_spawn.duplicates(stage)
    with w.panel("Scene check", height=10 + 24 + 8 + 66 + 14):
        w.label("Objects in scene: " + (", ".join(sorted(in_scene)) or "none"), "")
        w.label("Duplicate objects: " + (", ".join(duplicates) or "none"), "amber" if duplicates else "")
        w.label("In scene but not in the ledger: " + (", ".join(stray) or "none"), "amber" if stray else "")


def stations_tab(sim, stage):
    rows = []
    for slot in sim._slots:
        owner = slot.get("loadId") or "—"
        owner += f" ({slot['vehicle']})" if slot.get("vehicle") else ""
        state = str(slot.get("state"))
        rows.append([slot["port"], str(slot.get("role")), ("chip", state, SLOT_KINDS.get(state, "off")), owner,
                     slot.get("blockReason", "yes") if slot.get("blocked") else "no"])
    with w.panel("Station slots", height=w.table_height(len(rows) or 1, 32)):
        w.table([("Port", 190), ("Role", 230), ("State", 160), ("Owner", 230), ("Blocked", 0)], rows or [["No slots reported yet.", "", "", "", ""]], row_height=32)


def logs_tab(sim, stage):
    """Warnings and errors from every warehouse extension, the Nav2 stacks and the FMS, newest first (warehouse_ui.logs)."""
    sim._logs_frame = ui.Frame()
    sim._logs_frame.set_build_fn(lambda: _logs_body(sim))


def _toggle_errors_only(sim):
    sim._logs_errors_only = not getattr(sim, "_logs_errors_only", False)
    sim._logs_frame.rebuild()


def _clear_logs(sim):
    from warehouse_ui import logs

    logs.clear()
    sim._logs_frame.rebuild()


def _logs_body(sim):
    import time

    from warehouse_ui import logs

    sim._logs_seen = logs.version()
    errors_only = getattr(sim, "_logs_errors_only", False)
    found, total = logs.rows(errors_only), logs.counts()
    with ui.VStack(spacing=8, height=0):
        with ui.HStack(height=34, spacing=10):
            w.chip(f"{total['error']} errors", "bad" if total["error"] else "off")
            w.chip(f"{total['warning']} warnings", "warn" if total["warning"] else "off")
            w.label("Repeats are folded into one row. Hints explain known problems.", "small")
            w.IconButton("Show all" if errors_only else "Errors only", None, lambda: _toggle_errors_only(sim)).build()
            w.IconButton("Clear", "reset", lambda: _clear_logs(sim)).build()
        # what the Diagnostics tab used to show; read errors also arrive below as log rows
        w.label(f"Storefront API: {sim._api_url() or 'not set'}    Last load action: {getattr(sim, '_spawn_message', '') or 'none'}", "small")
        if not found:
            w.label("No warnings or errors so far.", "muted")
        for row in found[:100]:
            seen = time.strftime("%H:%M:%S", time.localtime(row["last"]))
            repeats = f"  x{row['count']} since {time.strftime('%H:%M:%S', time.localtime(row['first']))}" if row["count"] > 1 else ""
            with w.panel(height=0):
                with ui.HStack(height=24, spacing=10):
                    w.chip(row["level"], "bad" if row["level"] == "error" else "warn")
                    w.label(row["source"], width=ui.Pixel(220))
                    w.label(seen + repeats, "small")
                w.label(row["message"], word_wrap=True, height=0)
                if row["hint"]:
                    w.label("What it means: " + row["hint"], "amber", word_wrap=True, height=0)
                ui.Spacer(height=8)
