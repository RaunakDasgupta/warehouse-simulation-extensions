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
EMBEDDED = ("WMS", "FMS", "Vehicles")  # pages drawn by the other extensions through warehouse_ui.hub; they open no window of their own
SETUP_PAGES = ("Overview", "Assets & points", "Inventory sources", "Routes", "Traffic profiles", "Configurations")  # wireframe S00
FLEET_PAGES = ("Dispatch & traffic", "Vehicles", "Commissioning")
START_STEPS = ("Shop connected", "Scene ready", "Lanes active", "Running")  # the rows of run_control.checklist, on one line
ROBOT_TESTS = (("pallet", "Pallet AGV", "ASRS to Outbound"), ("carton", "Carton AMR", "AutoStore to Packing"),
               ("trolley", "Trolley AMR", "Sorting to Trolley staging"))  # the journeys of warehouse.fms TEST_ROUTES
ROLE_LABELS = {"pallet": "Forklift AGV", "carton": "Carton AMR · Nova Carter", "trolley": "Trolley · iw.hub"}


def embedded_page(sim):
    """The other extension's page the selected tab shows, or None when the Simulator draws the tab itself."""
    tab = getattr(sim, "_tab_name", "Setup")
    if tab == "Orders & inventory":
        return "WMS"
    if tab == "Fleet":
        return {"Dispatch & traffic": "FMS", "Vehicles": "Vehicles"}.get(getattr(sim, "_fleet_page", ""))
    return None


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
    selected = embedded_page(sim)
    sim._setup_frame.visible = fleet and selected is None
    sim._subtab_row.visible = fleet and getattr(sim, "_tab_name", "") == "Fleet"
    sim._subtab_row.rebuild()
    for name, frame in sim._pages.items():
        frame.visible = fleet and name == selected
        owner = hub.get(name)
        if owner is not None and hasattr(owner, "set_visible"):
            owner.set_visible(fleet and name == selected)


def build(sim, title, tabs):
    """Create the window and every named widget the extension updates later."""
    sim._window = ui.Window(title, width=1180, height=860, visible=True)
    w.apply_style(sim._window)
    sim._discover_button = w.IconButton("Discover & Validate", "check", sim._discover)
    sim._initialize_button = w.IconButton("Initialize Run", "gear", lambda: sim._run_action("initialize"))
    sim._start_button = w.IconButton("Start simulation", "play", sim._start_pressed, primary=True)
    sim._pause_run_button = w.IconButton("Pause", "pause", lambda: sim._run_action("pause"))
    sim._stop_button = w.IconButton("Stop", "stop", lambda: sim._run_action("stop"))
    sim._reset_run_button = w.IconButton("Reset", "reset", lambda: sim._run_action("reset"))
    sim._run_button = w.IconButton("Run real mission", "play", sim._run_from_ui, primary=True)
    sim._pause_button = w.IconButton("Pause / resume", "pause", sim._toggle_pause)
    sim._reset_button = w.IconButton("Reset", "reset", sim._reset)
    fleet_buttons = (sim._start_button, sim._pause_run_button, sim._stop_button)  # the single steps are under Run & results
    legacy_buttons = (sim._run_button, sim._pause_button, sim._reset_button)
    for button in (*fleet_buttons, *legacy_buttons):
        button.visible = False  # the mode is known once the stage is read (see set_mode)
    sim._records, sim._selected_prim, sim._tab_name = [], None, "Setup"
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
                sim._subtab_row = ui.Frame(height=44, visible=False)
                sim._subtab_row.set_build_fn(lambda: w.TabBar(FLEET_PAGES, sim._fleet_page, lambda name: _fleet_page(sim, name)).build())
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
    for button in (sim._start_button, sim._pause_run_button, sim._stop_button):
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

def _fleet_page(sim, name):
    sim._fleet_page = name
    show_tab(sim)
    sim._setup_frame.rebuild()


def _setup_page(sim, name):
    sim._setup_page = name
    sim._setup_frame.rebuild()


def tab(sim, stage):
    if embedded_page(sim) is not None:
        return
    builders = {"Setup": setup_shell, "Fleet": fleet_tab, "Stations": loads_and_stations_tab, "Run & results": run_results_tab}
    builders.get(getattr(sim, "_tab_name", "Setup"), setup_shell)(sim, stage)


def run_results_tab(sim, stage):
    overview_tab(sim, stage)
    sim._results_view.panel(sim)
    sim._disruptions_view.panel(sim)
    logs_tab(sim, stage)


def setup_shell(sim, stage):
    """Setup: the MAIN WAREHOUSE navigation on the left, the chosen page on the right (wireframes S00 and R01-R08)."""
    page = getattr(sim, "_setup_page", "Overview")
    setup = (sim._configuration or {}).get("number")
    with ui.HStack(spacing=12, height=0):
        with ui.VStack(width=ui.Pixel(200), spacing=2, height=0):
            w.label("MAIN WAREHOUSE", "small", height=26)
            for name in SETUP_PAGES:
                with ui.ZStack(height=34):
                    hit = ui.Rectangle(name="selected" if name == page else "row")
                    with ui.HStack():
                        ui.Spacer(width=10)
                        w.label(name, "" if name == page else "muted", height=34)
                w._clicked(hit, lambda n=name: _setup_page(sim, n))
            ui.Spacer(height=24)
            w.label(f"Saved setup {setup:02d}" if setup else "No saved setup yet", "", height=22)
            w.label("Reload restores setup", "small", height=20)
        with ui.VStack(spacing=10, height=0):
            {"Overview": overview_page, "Assets & points": setup_tab, "Inventory sources": inventory_page,
             "Routes": sim._routes_view.page, "Traffic profiles": traffic_page, "Configurations": configurations_page}[page](sim, stage)


def _fms():
    from warehouse_ui import hub

    return hub.get("FMS")


def _guide(sim):
    """(title, text, fine) of the box at the top of the Overview: what is going on and what to press."""
    notice, fms = sim._run_notice, _fms()
    starting = sim._starting is not None
    return sim._run_control.guide(
        sim._run, error=sim._start_error(), starting=(notice.label.removeprefix("Starting: ") if notice else "starting") if starting else None,
        problem=notice.label if notice is not None and not notice.ok else None, held=getattr(fms, "orders_held", False),
        clock=sim._clock(),
        holdup=fms.holdup() if hasattr(fms, "holdup") else None)


def _robot_tests():
    fms = _fms()
    return fms.robot_tests() if hasattr(fms, "robot_tests") else {}


def refresh_overview(sim):
    """Draw the top of the Overview again when what it says has changed (a step of Start, a robot test)."""
    if getattr(sim, "_overview", None) is None or sim._tab_name != "Setup" or getattr(sim, "_setup_page", "Overview") != "Overview":
        return
    shown = (_guide(sim), _robot_tests(), sim._start_button.text, sim._start_button.enabled, (sim._active_revision or {}).get("number"),
             sim._disruptions_view.attention())
    if shown != sim._overview_shown:
        sim._overview_shown = shown
        sim._overview.rebuild()


def overview_page(sim, stage):
    """S00: what is going on and what to press, a test drive for each type of robot, and the fleet with what each vehicle is doing."""
    setup, active = sim._configuration, sim._active_revision
    rows = sim._setup_view.vehicle_rows(stage)
    fms = _fms()
    states = fms.vehicle_states() if hasattr(fms, "vehicle_states") else {}
    levels = fms.battery_levels() if hasattr(fms, "battery_levels") else {}
    restored = bool(setup) and bool(active) and setup.get("routeNumber") == active.get("number")
    sim._overview_shown = None
    sim._overview = ui.Frame(height=0)
    sim._overview.set_build_fn(lambda: _start_and_test(sim, stage, rows))
    with w.panel("Robots", height=w.table_height(len(rows) or 1, 32, 48)):
        w.table([("Vehicle", 150), ("Role", 230), ("Battery", 90), ("State", 0)],
                [[name, ROLE_LABELS.get(role, role), f"{levels[name]:.0f} %" if name in levels else "-", states.get(name, "FMS not running")]
                 for name, role, _, _ in rows] or [["no vehicles discovered", "", "", ""]], row_height=32)
        with ui.HStack(height=34, spacing=10):
            w.IconButton("Open Routes", "pin", lambda: _setup_page(sim, "Routes")).build()
            w.info_line("Only to look at the lanes or change them: Start needs nothing from there.")
    with ui.HStack(height=30, spacing=10):
        w.chip(f"Setup {setup['number']:02d} " + ("restored" if restored else "saved") if setup else "No saved setup yet", "ok" if restored else "off")
        newer = bool(active) and sim._lane_file_is_new()
        w.chip((f"Graph r{active['number']} active" + (": older lanes, Start brings the new ones" if newer else "")) if active else
               "No active graph yet", "warn" if newer else "ok" if active else "off")
        w.chip(f"{len(rows)} vehicles", "ok" if rows else "warn")
        w.info_line("Reload restores the saved setup. It never reseeds inventory or duplicates loads.")


def _start_and_test(sim, stage, rows):
    title, text, fine = _guide(sim)
    counts = sim._setup_view.summary(stage)
    checks = sim._run_control.checklist(sim._run, error=sim._start_error(), vehicles=counts["vehicles"], ports=counts["access_points"],
                                        setup_ready=sim._setup_ready(), active=(sim._active_revision or {}).get("number"))
    done = [ok for _, ok in checks]
    current = done.index(False) if False in done and sim._starting is not None else None
    with ui.VStack(spacing=10, height=0):
        with w.panel(title, height=200):
            with ui.HStack(height=64, spacing=14):
                w.label(text, "" if fine else "amber", word_wrap=True, height=64)
                button = w.IconButton(sim._start_button.text, "play", sim._start_pressed, primary=True, width=170, height=40)
                button.enabled = sim._start_button.enabled
                button.build()
            w.stepper([(name, "done" if ok else "current" if i == current else "pending")
                       for i, (name, ok) in enumerate(zip(START_STEPS, done))])
        sim._disruptions_view.attention_panel(sim)
        with w.panel("Test one type of robot", height=206, subtitle="one robot drives its journey empty and goes back to its place; no order is touched"):
            with ui.HStack(height=150, spacing=10):
                tests = _robot_tests()
                for role, name, journey in ROBOT_TESTS:
                    _test_card(sim, role, name, journey, [row[0] for row in rows if row[1] == role], tests.get(role))


def _test_card(sim, role, name, journey, vehicles, test):
    kind, text = test or (None, "Not tested yet")
    with ui.ZStack(height=150):
        ui.Rectangle(name="input")
        with w.inset(12, 8, 12, spacing=4):
            with ui.HStack(height=24, spacing=8):
                w.label(name, "section", height=24)
                w.label(", ".join(vehicles), "small", height=24, alignment=ui.Alignment.RIGHT_CENTER)
            w.label(journey, "muted", height=20)
            w.label(text, {"ok": "green", "bad": "amber"}.get(kind, "small"), word_wrap=True, height=34)
            button = w.IconButton("Testing..." if kind == "busy" else "Test again" if kind else "Test", "play", lambda: sim._test_robot(role), width=130)
            button.enabled = kind != "busy" and bool(vehicles)
            button.build()


def inventory_page(sim, stage):
    """Where loads come from: the source access points that may create a load, and the inventory owner."""
    import carb.settings

    rows = [row for row in sim._setup_view.access_point_rows(stage) if row[2] == "Allowed"]
    csv = carb.settings.get_settings().get_as_string("/exts/warehouse.wms/inventoryCsv") or "not set"
    with w.panel("Inventory sources", height=w.table_height(len(rows) or 1, 32, 70)):
        w.table([("Source point", 220), ("System", 260), ("Creates", 0)],
                [[name, sim._setup_view.point_form(stage, name, sim._slots)["System"], "one identified load per approved release"]
                 for name, _, _ in rows] or [["no source may create loads", "", ""]], row_height=32)
        w.info_line(f"Inventory owner: WMS ledger   |   inventory sheet: {Path(csv).name if csv != 'not set' else csv}", "doc")
        w.info_line("A sheet with problem rows blocks initialization. Choose and check it under Orders & inventory > Inventory.")


def traffic_page(sim, stage):
    """The traffic rule profile in force (FMS). Rules are scenario inputs; physical limits and exclusive zones stay enforced."""
    from warehouse_ui import hub

    fms = hub.get("FMS")
    rows = fms.traffic_profile() if fms is not None and hasattr(fms, "traffic_profile") else []
    with w.panel("Traffic profile · Phase 1 default", height=w.table_height(len(rows) or 1, 32, 48)):
        w.table([("Rule", 230), ("Value", 200), ("What it does", 0)], [list(row) for row in rows] or [["FMS not enabled", "", ""]],
                row_height=32)
        w.info_line("Editable rule profiles and policy toggles come with W1.17; numeric values need commissioning on the target layout.")
    chargers = fms.charger_rows() if fms is not None and hasattr(fms, "charger_rows") else []
    with w.panel("Chargers", height=w.table_height(len(chargers) or 1, 32, 48), subtitle="one compatible vehicle per charging position"):
        for name, role, state, vehicle, enabled in chargers:
            with ui.HStack(height=32, spacing=10):
                w.label(name, "", width=ui.Pixel(190), height=32)
                w.label(ROLE_LABELS.get(role, role), "muted", width=ui.Pixel(230), height=32)
                w.label(f"{state} {vehicle}".strip(), "", height=32)
                w.IconButton("Disable" if enabled else "Enable", "stop" if enabled else "play",
                             lambda n=name, on=not enabled: (fms.enable_charger(n, on), sim._setup_frame.rebuild()), width=110).build()
        if not chargers:
            w.info_line("The chargers appear once a run is running on an active route graph.")


def configurations_page(sim, stage):
    """Saved setups: the active graph and traffic profile a reload restores."""
    rows = [[f"{c['number']:02d}", f"r{c['routeNumber']}" if c.get("routeNumber") else "none", c["profile"].get("traffic", "default"),
             (c.get("createdAt") or "")[:16].replace("T", " ")] for c in sim._configurations]
    with w.panel("Configurations", height=w.table_height(len(rows) or 1, 32, 48)):
        w.table([("Setup", 90), ("Graph", 110), ("Traffic profile", 220), ("Saved", 0)], rows or [["none saved yet", "", "", ""]],
                row_height=32)
        with ui.HStack(height=34, spacing=10):
            w.IconButton("Save current setup", "doc", sim._save_setup, primary=True).build()
            w.info_line("A reload restores the newest setup. Activating a route revision updates it; inventory is seeded only for a new scenario.")


def loads_and_stations_tab(sim, stage):
    """Both halves of the ledger: where each load is, and which station slot holds it."""
    stations_tab(sim, stage)
    sim._results_view.operations_panel(sim)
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


def overview_tab(sim, stage):
    sv = sim._setup_view
    counts = sv.summary(stage)
    chip = sim._run_control.run_chip(sim._run, sim._run_error, sim._clock())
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
    with w.panel("Run", height=134, subtitle="single steps, for diagnosis: Start simulation does them all"):
        w.info_line(chip.label, "ok_circle" if chip.ok else "bad_circle", "#FFFFFF")
        with ui.HStack(height=34, spacing=8):
            for button in (sim._discover_button, sim._initialize_button, sim._reset_run_button):
                button.build()
    with w.panel("Loads by state", height=w.table_height(len(by_state) or 1, 32)):
        w.table([("State", 260), ("Loads", 0)], [[("chip", str(state), None), str(count)] for state, count in sorted(by_state.items(), key=str)]
                or [["none reported", ""]], row_height=32)


def fleet_tab(sim, stage):
    from warehouse_ui import hub

    rows, fms = sim._setup_view.vehicle_rows(stage), hub.get("FMS")
    with w.panel("Fleet vehicles", height=w.table_height(len(rows) or 1, 32, 48)):
        w.table([("Vehicle", 160), ("Role", 160), ("ROS namespace", 220), ("Dispatch", 0)],
                [[name, role, ns, ("chip", approval, "ok" if approval == "Approved" else "off")] for name, role, ns, approval in rows]
                or [["no vehicles discovered", "", "", ""]], row_height=32)
        if rows and hasattr(fms, "take_out"):
            with ui.HStack(height=34, spacing=8):
                w.label("Stop a vehicle and take it out of service (it comes back under Run & results > Disruptions):", "small", height=34)
                for name, *_ in rows:
                    w.IconButton(name, "stop", lambda v=name: sim._disruptions_view.act(sim, fms.take_out, v), width=100).build()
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
    from warehouse_ui import hub

    rows = []
    for slot in sim._slots:
        owner = slot.get("loadId") or "—"
        owner += f" ({slot['vehicle']})" if slot.get("vehicle") else ""
        state = str(slot.get("state"))
        rows.append([slot["port"], str(slot.get("role")), ("chip", state, SLOT_KINDS.get(state, "off")), owner,
                     f"out of service: {slot.get('note') or 'no reason given'}" if slot.get("blocked") else "yes"])
    with w.panel("Station slots", height=w.table_height(len(rows) or 1, 32, 48)):
        w.table([("Port", 190), ("Role", 230), ("State", 160), ("Owner", 230), ("In service", 0)], rows or [["No slots reported yet.", "", "", "", ""]], row_height=32)
        fms = hub.get("FMS")
        if rows and hasattr(fms, "set_station"):
            with ui.HStack(height=34, spacing=8):
                choice = getattr(sim, "_station_choice", 0)
                box = ui.ComboBox(min(choice, len(rows) - 1), *[row[0] for row in rows], height=34, width=ui.Pixel(260))
                box.model.get_item_value_model().add_value_changed_fn(lambda m: setattr(sim, "_station_choice", m.as_int))
                port = lambda: rows[min(getattr(sim, "_station_choice", 0), len(rows) - 1)][0]
                w.IconButton("Take out of service", "stop", lambda: fms.set_station(port(), False)).build()
                w.IconButton("Back in service", "play", lambda: fms.set_station(port(), True)).build()
                ui.Spacer()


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
