"""Kit layer of Setup > Routes: the approved wireframe walkthrough R01 (routes library), R02A endpoints, R02B holding point, R02 geometry,
R03 rules, R04/R04B issues and the fix, R05 validation passed, R06 saved, R07 activation waiting, R08 active and the guided test.
The logic lives in route_workspace (authoring, checks, status line), route_editor (validation run), the ledger (revisions, events)
and the FMS (activation gates, guided test); this file lays it out and wires the buttons. Never imported by tests."""
from pathlib import Path

import omni.ui as ui

from warehouse_ui import widgets as w

STEPS = (("endpoints", "Endpoints"), ("holding", "Holding point"), ("geometry", "Geometry"), ("rules", "Rules"), ("validate", "Validation"))
GUIDES = "/World/Fleet/RouteGuides"


def _ws(sim):
    return sim._route_workspace


def _fms():
    from warehouse_ui import hub

    return hub.get("FMS")


def _net(sim):
    return sim._draft.network if sim._draft is not None else None


def _say(sim, message):
    sim._route_message = message
    sim._setup_frame.rebuild()


def _act(sim, action, *args):
    try:
        action(sim, *args)
    except (ValueError, KeyError, TypeError, RuntimeError, OSError) as error:
        _say(sim, str(error))


# ---- inputs that survive the page rebuilding every few seconds --------------------------------------------------------------

def _inputs(sim):
    if getattr(sim, "_route_inputs", None) is None:
        sim._route_inputs = {"name": ui.SimpleStringModel("Inbound to Stingray"), "x": ui.SimpleFloatModel(0.0),
                             "y": ui.SimpleFloatModel(0.0), "dx": ui.SimpleFloatModel(-0.8), "dy": ui.SimpleFloatModel(0.0),
                             "speed": ui.SimpleFloatModel(1.0), "path": ui.SimpleStringModel(str(Path.home() / "warehouse_routes.json")),
                             "source": 0, "destination": 0, "role": 0, "direction": 0, "resource": 0, "from": 0, "to": 0, "move": 0}
    return sim._route_inputs


def _combo(sim, key, items, width=None):
    """A drop-down whose choice is kept on the Simulator; returns the chosen item."""
    inputs = _inputs(sim)
    if not items:
        w.label("nothing to choose", "muted", height=34)
        return None
    index = min(inputs[key], len(items) - 1)
    box = ui.ComboBox(index, *items, height=34, **({"width": width} if width else {}))
    box.model.get_item_value_model().add_value_changed_fn(lambda m, k=key: inputs.__setitem__(k, m.as_int))
    return items[index]


def _field(model, kind="string", width=None):
    with ui.ZStack(height=34, **({"width": width} if width else {})):
        ui.Rectangle(name="input")
        (ui.FloatField if kind == "float" else ui.StringField)(model=model, height=34, style={"background_color": 0x00000000})


def _row(name, build, name_width=150):
    with ui.HStack(height=34, spacing=10):
        w.label(name, "muted", width=ui.Pixel(name_width), height=34)
        build()


def _button(text, icon, fn, primary=False, enabled=True):
    button = w.IconButton(text, icon, fn, primary=primary)
    button.enabled = enabled
    button.build()


# ---- the candidate network: every edit makes a new candidate and redraws its guides --------------------------------------------

def set_candidate(sim, net, message=""):
    sim._draft = sim._route_editor.draft_of(net)
    draw_guides(sim)
    _say(sim, message)


def draw_guides(sim):
    """Non-colliding guide curves of the candidate's routes in the session layer (never the scene file); excluded from the Nav2 map,
    so the FMS still requires reservations."""
    stage, net = sim._stage, _net(sim)
    if stage is None or net is None:
        return
    from pxr import Gf, Sdf, Usd, UsdGeom, Vt

    with Usd.EditContext(stage, stage.GetSessionLayer()):
        if stage.GetPrimAtPath(GUIDES):
            stage.RemovePrim(GUIDES)
        lanes = {e["id"]: e for e in net["edges"]}
        for index, named in enumerate(net.get("routes", [])):
            owned = [lanes[e]["points"] for e in named["edges"] if e in lanes]
            if not owned:
                continue
            curve = UsdGeom.BasisCurves.Define(stage, f"{GUIDES}/Route_{index:02d}")
            curve.CreateTypeAttr(UsdGeom.Tokens.linear)
            curve.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(x, y, 0.05) for points in owned for x, y in points]))
            curve.CreateCurveVertexCountsAttr(Vt.IntArray([len(points) for points in owned]))
            curve.CreateWidthsAttr(Vt.FloatArray([0.12]))
            curve.CreateDisplayColorAttr(Vt.Vec3fArray([Gf.Vec3f(0.46, 0.73, 0.0)]))
            curve.GetPrim().CreateAttribute("warehouse:routeName", Sdf.ValueTypeNames.String).Set(named["name"])


# ---- actions ------------------------------------------------------------------------------------------------------------------

def _open(sim, step, name=None):
    sim._route_step, sim._route_name = step, name
    _say(sim, "")


def _new(sim):
    _open(sim, "endpoints")


def _modify(sim, name):
    _open(sim, "holding", name)


def _duplicate(sim, name):
    set_candidate(sim, _ws(sim).duplicate_route(_net(sim), name, f"{name} copy"), f"Duplicated {name}: the copy has its endpoints and rules")


def _delete(sim, name):
    named = _ws(sim).route(_net(sim), name)
    fms = _fms()
    users = fms.area_users(_net(sim), named["edges"], named["resource"]) if fms and hasattr(fms, "area_users") else []
    referenced = [mission for mission, role, source, destination in sim._route_editor.prepare(sim._stage).spec.journeys
                  if (source, destination, role) == (named["source"], named["destination"], named["role"])] if sim._stage else []
    if users or referenced:
        raise ValueError(f"{name} is occupied or referenced: {', '.join(users + [f'mission {m}' for m in referenced])}")
    set_candidate(sim, _ws(sim).delete_route(_net(sim), name), f"Deleted {name} from the draft; save a revision to make it last")


def _from_missions(sim):
    net = _net(sim)
    for mission, role, source, destination in sim._route_editor.prepare(sim._stage).spec.journeys:
        if source in {n["id"] for n in net["nodes"]} and destination in {n["id"] for n in net["nodes"]}:
            net = _ws(sim).new_route(net, mission, source, destination, role)
    set_candidate(sim, net, "One route per scene mission, over the existing lanes")


def _export(sim):
    path, text = Path(_inputs(sim)["path"].as_string).expanduser(), _ws(sim).export_text(_net(sim))
    sim._executor.submit(path.write_text, text, "utf-8")  # files go through the executor, never the Kit thread
    _say(sim, f"Exporting the draft to {path}")


def _import(sim):
    path = Path(_inputs(sim)["path"].as_string).expanduser()
    sim._route_future, sim._route_job = sim._executor.submit(lambda: _ws(sim).import_text(path.read_text("utf-8"))), "import"
    _say(sim, f"Importing {path}")


def _confirm_endpoints(sim, ports):
    inputs = _inputs(sim)
    source, destination = ports[min(inputs["source"], len(ports) - 1)], ports[min(inputs["destination"], len(ports) - 1)]
    name = inputs["name"].as_string.strip()
    set_candidate(sim, _ws(sim).new_route(_net(sim), name, source, destination), f"Endpoints confirmed: {source} to {destination}")
    sim._route_name, sim._route_step = name, "holding"
    _suggest_holding(sim)


def _suggest_holding(sim):
    """Start the holding point a third of the way from the source to the destination; the operator moves it."""
    net, named = _net(sim), _ws(sim).route(_net(sim), sim._route_name)
    a, b = _ws(sim).node(net, named["source"]), _ws(sim).node(net, named["destination"])
    _inputs(sim)["x"].set_value(round(a["x"] + (b["x"] - a["x"]) / 3, 2))
    _inputs(sim)["y"].set_value(round(a["y"] + (b["y"] - a["y"]) / 3, 2))


def _confirm_holding(sim):
    inputs = _inputs(sim)
    net, node_id = _ws(sim).place_holding(_net(sim), sim._route_name, (inputs["x"].as_float, inputs["y"].as_float))
    set_candidate(sim, net, f"{node_id} placed: draw the lanes through it")
    sim._route_step = "geometry"


def _add_lane(sim, a, b):
    set_candidate(sim, _ws(sim).add_lane(_net(sim), sim._route_name, a, b), f"Lane {a} to {b} added")


def _move(sim, node_id):
    inputs = _inputs(sim)
    dx, dy = inputs["dx"].as_float, inputs["dy"].as_float
    set_candidate(sim, _ws(sim).move_node(_net(sim), node_id, dx, dy), f"Candidate changed: {node_id} moved ({dx:+.1f}, {dy:+.1f}) m. Revalidate.")
    sim._route_step = "validate"


def _apply_rules(sim, resources, validate=False):
    inputs, ws = _inputs(sim), _ws(sim)
    roles = list(ws.PROFILES)
    resource = ([None] + resources)[min(inputs["resource"], len(resources))]
    speed = inputs["speed"].as_float
    set_candidate(sim, ws.set_rules(_net(sim), sim._route_name, role=roles[min(inputs["role"], len(roles) - 1)],
                                    one_way=inputs["direction"] == 0, max_speed=speed if speed > 0 else None, resource=resource),
                  "Rules applied: a changed rule invalidates the previous validation")
    if validate:
        sim._route_step = "validate"
        sim._validate_route()


def _save(sim):
    state = sim._route_editor.controls(sim._draft.hash, sim._route_outcome, sim._route_history)
    if not state.save:
        raise ValueError(state.state)
    sim._save_route()
    sim._route_step = "revision"


def _request_activation(sim, number):
    fms = _fms()
    if fms is None:
        raise ValueError("The FMS extension is not enabled: it holds the traffic and confirms the clearance")
    fms.request_activation(number)
    _say(sim, f"Activation of r{number} requested: the FMS holds new grants into the affected areas")


def _cancel_activation(sim):
    _fms().cancel_activation()
    _say(sim, "Activation cancelled: the saved revision is kept and the active graph is unchanged")


def _guided_test(sim, number, named):
    started = _fms().guided_test(number, named)
    _say(sim, f"Guided route test of {named['name']}: {', '.join(started)} driving it empty")


# ---- pages --------------------------------------------------------------------------------------------------------------------

def page(sim, stage):
    net = _net(sim)
    if net is None:
        with w.panel("Routes", height=120):
            w.label("Waiting for the active route revision from the ledger (or load the authored network).", "muted")
            _button("Load authored network", "file", sim._load_route_draft)
        return
    if sim._route_step is None:
        library(sim, net)
    else:
        editor(sim, stage, net)
    if sim._route_message:
        w.TextBlock(sim._route_message, "muted", 120)


def status(sim):
    """The footer line of the screen (R01-R08), and the activation state the FMS reports."""
    fms = _fms()
    activation = fms.activation_status() if fms and hasattr(fms, "activation_status") else None
    configuration = (sim._configuration or {}).get("number")
    return _ws(sim).status_line(sim._draft.hash if sim._draft else "", sim._route_outcome, sim._route_history, activation, configuration), activation


def library(sim, net):
    """R01: the routes of the candidate graph and what each will become."""
    ws = _ws(sim)
    rows = ws.route_rows(net, sim._active_revision)
    selected = min(getattr(sim, "_route_selected", 0) or 0, max(len(rows) - 1, 0))
    with w.panel("Routes", height=w.table_height(max(len(rows), 1), 32, 150), subtitle="graph revisions: draft, saved, active"):
        with ui.HStack(height=34, spacing=8):
            _button("New route", "pin", lambda: _act(sim, _new), primary=True)
            _button("Import", "folder", lambda: _act(sim, _import))
            _button("Export", "doc", lambda: _act(sim, _export))
            _field(_inputs(sim)["path"])
        w.table([("Route", 320), ("Direction", 160), ("Status", 0)],
                [[name, direction, ("chip", state, "ok" if state.startswith("Active") else "warn")] for name, direction, state in rows]
                or [["No named routes yet", "", ""]], selected=selected if rows else None,
                on_select=lambda i: (setattr(sim, "_route_selected", i), sim._setup_frame.rebuild()), row_height=32)
        with ui.HStack(height=34, spacing=8):
            if rows:
                name = rows[selected][0]
                live = rows[selected][2] != "Deleted in draft"
                _button("Modify", "gear", lambda: _act(sim, _modify, name), enabled=live)
                _button("Duplicate", "file", lambda: _act(sim, _duplicate, name), enabled=live)
                _button("Delete", "stop", lambda: _act(sim, _delete, name), enabled=live)
            else:
                _button("Create routes from the scene missions", "pin", lambda: _act(sim, _from_missions), enabled=sim._stage is not None)
            changed = sim._active_revision is None or sim._draft.hash != sim._active_revision.get("networkHash")
            _button("Validate and save the draft", "check", lambda: _open(sim, "validate"), enabled=changed)
        w.info_line("Structural edits use a validated replacement revision. Deletion is blocked while a route is occupied or referenced.")


def _stepper(sim):
    order = [key for key, _ in STEPS]
    current = order.index(sim._route_step) if sim._route_step in order else len(order)
    w.stepper([(title, "done" if i < current else "current" if i == current else "pending") for i, (_, title) in enumerate(STEPS)])


def _schematic(sim, net, issue_at=None):
    import numpy as np

    key = (sim._draft.hash, sim._route_name, issue_at)
    if getattr(sim, "_schematic_key", None) != key:
        image = sim._route_schematic.render(net, sim._route_name, issue_at=issue_at, width=520, height=300)
        if getattr(sim, "_schematic_provider", None) is None:
            sim._schematic_provider = ui.ByteImageProvider()
        sim._schematic_provider.set_bytes_data(list(np.ascontiguousarray(image).tobytes()), [520, 300])
        sim._schematic_key = key
    with w.panel("Schematic", height=380, subtitle="green: this route · amber: holding · blue: conflict resource"):
        ui.ImageWithProvider(sim._schematic_provider, height=300, fill_policy=ui.IwpFillPolicy.IWP_PRESERVE_ASPECT_FIT)


def editor(sim, stage, net):
    with ui.HStack(height=34, spacing=8):
        _button("Routes", "reset", lambda: _open(sim, None))
        w.label(sim._route_name or "New route", "section", height=34)
    if sim._route_step == "revision":
        revision(sim, net)
        return
    _stepper(sim)
    outcome = sim._route_outcome if sim._route_outcome is not None and sim._route_outcome.hash == sim._draft.hash else None
    issue_at = next((tuple(i["at"]) for i in outcome.issues if i.get("at")), None) if outcome and not outcome.passed else None
    with ui.HStack(spacing=12, height=0):
        with ui.VStack(spacing=10, height=0):
            {"endpoints": endpoints, "holding": holding, "geometry": geometry, "rules": rules, "validate": validation}[sim._route_step](
                sim, stage, net, outcome)
        with ui.VStack(width=ui.Pixel(560), height=0):
            _schematic(sim, net, issue_at)
    w.info_line(status(sim)[0], "doc", "#FFFFFF")


def endpoints(sim, stage, net, outcome):
    """R02A: choose the source and destination access points."""
    ports = sorted(n["id"] for n in net["nodes"] if n["kind"] == "port")
    if sim._route_name:
        named = _ws(sim).route(net, sim._route_name)
        ports = [named["source"], named["destination"]]
    with w.panel("Choose route endpoints", height=330):
        if not sim._route_name:
            _row("Route name", lambda: _field(_inputs(sim)["name"]))
            source = _row_combo(sim, "FROM source approach", "source", ports)
            destination = _row_combo(sim, "TO destination approach", "destination", ports)
        else:
            source, destination = ports
            w.form_row("FROM source approach", source, 150)
            w.form_row("TO destination approach", destination, 150)
        for end in (source, destination):
            if end and stage is not None:
                form = sim._setup_view.point_form(stage, end, sim._slots)
                w.label(f"{end}: {form['System']} · {form['Role']} · approach node at the docking pose · load placement {form['Placement Xform']}",
                        "small", word_wrap=True, height=0)
        w.info_line("The Simulator resolves the authored ApproachPose and its linked DockPose; docking and load placement are separate poses.")
        if sim._route_name:
            _button("Next: holding point", "play", lambda: _open(sim, "holding", sim._route_name), primary=True)
        else:
            _button("Confirm endpoints", "check", lambda: _act(sim, _confirm_endpoints, ports), primary=True, enabled=bool(ports))


def _row_combo(sim, name, key, items):
    chosen = []
    _row(name, lambda: chosen.append(_combo(sim, key, items)))
    return chosen[0] if chosen else None


def holding(sim, stage, net, outcome):
    """R02B: place the holding point before the junction, outside the controlled zone, with the loaded footprint."""
    inputs = _inputs(sim)
    x, y = inputs["x"].as_float, inputs["y"].as_float
    junctions = [n for n in net["nodes"] if n["kind"] == "junction"]
    near = min(junctions, key=lambda n: (n["x"] - x) ** 2 + (n["y"] - y) ** 2)["id"] if junctions else "none"
    inside = [r["name"] for r in net["resources"] if r["bounds"][0] <= x <= r["bounds"][2] and r["bounds"][1] <= y <= r["bounds"][3]]
    taken = {n["id"] for n in net["nodes"]}
    next_id = next(f"H{i:02d}" for i in range(1, 1000) if f"H{i:02d}" not in taken)
    with w.panel("Place holding point", height=300, subtitle="placement mode"):
        _row("x (m)", lambda: _field(inputs["x"], "float"))
        _row("y (m)", lambda: _field(inputs["y"], "float"))
        w.label(f"Holding point {next_id} — before junction {near}", "", height=24)
        w.label("Inside " + ", ".join(inside) + ": move it out" if inside else "Outside every controlled zone", "amber" if inside else "green",
                height=24)
        w.label("Loaded footprint: checked against the occupancy map when the route is validated", "small", height=22)
        with ui.HStack(height=34, spacing=8):
            _button(f"Confirm {next_id}", "check", lambda: _act(sim, _confirm_holding), primary=True, enabled=not inside)
            _button("No holding point", "play", lambda: _open(sim, "geometry", sim._route_name))


def geometry(sim, stage, net, outcome):
    """R02: draw the route's own lanes (source, holding point, junction) and join the existing trunk; R04B moves a node."""
    named = _ws(sim).route(net, sim._route_name)
    nodes = sorted(n["id"] for n in net["nodes"] if n["kind"] in ("port", "holding", "junction", "via"))
    with w.panel("Draw route geometry", height=420):
        with ui.HStack(height=34, spacing=8):
            w.label("Lane from", "muted", width=ui.Pixel(80), height=34)
            a = _combo(sim, "from", nodes)
            w.label("to", "muted", width=ui.Pixel(24), height=34)
            b = _combo(sim, "to", nodes)
            _button("Add lane", "pin", lambda: _act(sim, _add_lane, a, b))
        w.label("Lanes of this route: " + (", ".join(named["edges"]) or "none yet (it runs over shared lanes)"), "small", word_wrap=True,
                height=0)
        w.label("Legend: green one-way lane of this route · grey two-way trunk · blue controlled zone", "small", height=22)
        w.info_line("Guides in the scene are non-colliding and excluded from occupancy; the FMS still requires reservations.")
        w.rule()
        with ui.HStack(height=34, spacing=8):
            w.label("Move", "muted", width=ui.Pixel(80), height=34)
            moving = _combo(sim, "move", nodes)
            w.label("dx", "muted", width=ui.Pixel(24), height=34)
            _field(_inputs(sim)["dx"], "float", width=ui.Pixel(70))
            w.label("dy", "muted", width=ui.Pixel(24), height=34)
            _field(_inputs(sim)["dy"], "float", width=ui.Pixel(70))
            _button("Move", "target", lambda: _act(sim, _move, moving))
        _button("Configure rules", "gear", lambda: _open(sim, "rules", sim._route_name), primary=True)


def rules(sim, stage, net, outcome):
    """R03: vehicle and load profile, direction, maximum loaded speed and conflict resource."""
    ws, inputs = _ws(sim), _inputs(sim)
    named = ws.route(net, sim._route_name)
    resources = sorted(r["name"] for r in net["resources"])
    with w.panel("Configure route rules", height=360):
        _row("Vehicle + load profile", lambda: _combo(sim, "role", list(ws.PROFILES.values())))
        _row("Direction", lambda: _combo(sim, "direction", [f"One-way · {named['source']} → {named['destination']}", "Two-way"]))
        _row("Maximum loaded speed", lambda: _field(inputs["speed"], "float"))
        _row("Conflict resource", lambda: _combo(sim, "resource", ["none"] + [f"{r} · exclusive entry" for r in resources]))
        w.label(f"Now: {ws.PROFILES.get(named['role'], named['role'])} · {'one-way' if named['one_way'] else 'two-way'} · "
                f"{named['max_speed'] or 'no'} m/s cap · {named['resource'] or 'no'} conflict resource", "small", height=22)
        w.info_line("Example values require commissioning on the target robot and layout.", "bad_circle", "#F0AA28")
        w.info_line("A changed rule or geometry invalidates the previous validation result.")
        with ui.HStack(height=34, spacing=8):
            _button("Apply rules", "check", lambda: _act(sim, _apply_rules, resources))
            _button("Validate route", "play", lambda: _act(sim, _apply_rules, resources, True), primary=True)


def validation(sim, stage, net, outcome):
    """R04 (failed, with the located issue and Fix in editor), R04B (candidate changed: revalidate) and R05 (all checks passed)."""
    ws = _ws(sim)
    busy = sim._route_future is not None
    with w.panel("Route validation", height=420):
        if outcome is None:
            w.chip("Candidate changed" if sim._route_outcome is not None else "Not validated", "warn")
            w.label("Simulator combines the route, vehicle/load profile, station links and map revision into one validation request.",
                    "small", word_wrap=True, height=0)
            w.label("Passing the turn check alone is insufficient: connectivity, clearances, rules and station links are rechecked.",
                    "small", word_wrap=True, height=0)
            _button("Validating…" if busy else "Revalidate" if sim._route_outcome is not None else "Validate route", "play",
                    sim._validate_route, primary=True, enabled=not busy)
            return
        w.chip("All checks passed" if outcome.passed else "Validation failed", "ok" if outcome.passed else "bad")
        for title, ok, messages in ws.check_groups(outcome.issues):
            w.check_chip(title, ok)
            for message in messages[:3]:
                w.label("    " + message, "amber", word_wrap=True, height=0)
        if outcome.passed:
            w.info_line("An edit after validation clears the passed status. Return to validation before saving or activation.")
            _button("Save revision", "doc", lambda: _act(sim, _save), primary=True, enabled=not busy)
        else:
            located = next((i for i in outcome.issues if i.get("at")), None)
            if located:
                nodes = sorted(n["id"] for n in net["nodes"] if n["kind"] in ("port", "holding", "junction", "via"))
                if located["subject"] in nodes:
                    _inputs(sim)["move"] = nodes.index(located["subject"])
            w.info_line("Save / activate remains blocked for this invalid candidate. Fix the issue and revalidate.", "bad_circle", "#F0AA28")
            _button("Fix in editor", "gear", lambda: _open(sim, "geometry", sim._route_name), primary=True)


def revision(sim, net):
    """R06 saved (activation not requested), R07 waiting for the affected area, R08 active with the guided route test."""
    line, activation = status(sim)
    saved = next((r for r in sim._route_history if r.get("networkHash") == sim._draft.hash and r.get("status") != "retired"), None)
    active = next((r for r in sim._route_history if r.get("status") == "active"), None)
    if saved is None:
        with w.panel("Revision", height=110):
            w.label(sim._route_message or "Saving the validated draft…", "muted")
        w.info_line(line, "doc", "#FFFFFF")
        return
    number = saved["number"]
    pending = activation if activation and activation.get("number") == number and activation.get("state") != "active" else None
    if saved["status"] == "active":
        _active(sim, net, number)
    elif pending:
        _waiting(sim, pending, active)
    else:
        with ui.HStack(height=170, spacing=12):
            with w.panel("SAVED", height=170):
                w.label(f"r{number}", "number", height=34)
                w.label(f"Configuration {(sim._configuration or {}).get('number', 0):02d}", "muted", height=24)
                w.label("Route, rules, profile references and validation evidence are stored. Reload restores this saved revision.",
                        "small", word_wrap=True, height=0)
            with w.panel("CURRENTLY ACTIVE", height=170):
                w.label(f"r{active['number']}" if active else "none", "number", height=34)
                w.label("Existing traffic continues", "muted", height=24)
        w.info_line(f"Graph {('r' + str(active['number'])) if active else 'none'} remains active. The new graph becomes eligible only after "
                    "the controlled activation gate.")
        w.info_line("Reload restores the saved configuration. Inventory is seeded only for a new scenario.")
        _button("Request activation", "play", lambda: _act(sim, _request_activation, number), primary=True)
    w.info_line(line, "doc", "#FFFFFF")


def _waiting(sim, pending, active):
    area, vehicle = pending.get("waiting") or (None, None)
    title = f"Waiting for {area}" if area else "Recording the activation" if pending["state"] == "recording" else "Checking clearance"
    with w.panel(title, height=300, subtitle=f"affected: {', '.join(pending['areas']) or '…'}"):
        if vehicle:
            w.label(f"FMS holds new affected grants. {vehicle} still occupies {area}, so "
                    f"{('r' + str(active['number'])) if active else 'the active graph'} remains active while r{pending['number']} waits.",
                    "", word_wrap=True, height=0)
        w.label("Activation gates", "section", height=26)
        for index, (name, ok, detail) in enumerate(pending["gates"] or [], 1):
            w.check_chip(f"{index}  {name}" + (f" — {detail}" if detail and not ok else ""), ok)
        if pending.get("error"):
            w.label(pending["error"], "amber", word_wrap=True, height=0)
        w.info_line("Proceeds only after the full vehicle/load footprint clears, reservations release and state is reconciled. "
                    "A timeout or a pause never releases an occupied zone.")
        with ui.HStack(height=34, spacing=8):
            _button("Refresh status", "reset", sim._setup_frame.rebuild)  # only reads the status
            _button("Cancel activation", "stop", lambda: _act(sim, _cancel_activation), enabled=pending["state"] != "recording")


def _active(sim, net, number):
    names = [r["name"] for r in net.get("routes", [])]
    named = _ws(sim).route(net, sim._route_name) if sim._route_name in names else None
    fms = _fms()
    results = fms.route_test_results(number) if fms and hasattr(fms, "route_test_results") else []
    with w.panel(f"Graph r{number} active", height=330):
        w.label("FMS plans new work against this graph. Vehicles execute continuous motion and station docking handshakes.", "small",
                word_wrap=True, height=0)
        w.label("Activation confirmed", "section", height=26)
        for text in ("Affected zone clear", "Reservations reconciled", "Graph revision recorded"):
            w.check_chip(text, True)
        w.info_line("No teleporting or abrupt mid-route redirection: jobs already driving keep their paths.")
        for route_name, vehicle, result in results:
            w.check_chip(f"Guided test {route_name} · {vehicle}: " + ("driving…" if result is None else result[1]), result is None or result[0])
        _button("Guided route test", "play", lambda: _act(sim, _guided_test, number, named), primary=True, enabled=named is not None)
        w.label("Check loaded clearance, junction behaviour and docking. The activation event and test results stay with the revision.",
                "small", word_wrap=True, height=0)
