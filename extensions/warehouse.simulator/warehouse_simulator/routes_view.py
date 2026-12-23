"""Kit layer of Setup > Routes: the approved wireframe walkthrough R01 (routes library), R02A endpoints, R02B holding point, R02 geometry,
R03 rules, R04/R04B issues and the fix, R05 validation passed, R06 saved, R07 activation waiting, R08 active and the guided test.
The logic lives in route_workspace (authoring, checks, status line), route_editor (validation run), the ledger (revisions, events)
and the FMS (activation gates, guided test); this file lays it out and wires the buttons. Never imported by tests."""
from pathlib import Path
from types import SimpleNamespace

import omni.ui as ui

from warehouse_ui import widgets as w

STEPS = (("endpoints", "Endpoints"), ("holding", "Holding point"), ("geometry", "Geometry"), ("rules", "Rules"), ("validate", "Validation"))
GUIDES = "/World/Fleet/RouteGuides"
MAP_W, MAP_H = 900, 520
TOOLS = (("move", "Move / select"), ("bend", "Add bend"), ("draw", "Draw lane"), ("junction", "Add junction"))
HINTS = {"move": "Click a point or lane to choose it; drag a point to move it. Drag with the right button to pan.",
         "bend": "Press on a lane where it should bend and drag the new bend into place.",
         "junction": "Click on a lane where another one should branch off: it gets a controlled area and a holding point on each side.",
         "draw": "Click the point to start from, then where the lane goes: another point, or free floor for a holding point."}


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
                             "y": ui.SimpleFloatModel(0.0), "px": ui.SimpleFloatModel(0.0), "py": ui.SimpleFloatModel(0.0),
                             "speed": ui.SimpleFloatModel(1.0), "path": ui.SimpleStringModel(str(Path.home() / "warehouse_routes.json")),
                             "source": 0, "destination": 0, "role": 0, "direction": 0, "resource": 0}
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
    _map(sim).undo = [*_map(sim).undo[-49:], sim._draft.network]
    sim._draft = sim._route_editor.draft_of(net)
    draw_guides(sim)
    _say(sim, message)


def draw_guides(sim):
    """Non-colliding guides of the AGV lanes in the session layer (never the scene file): green one-way, blue two-way, amber controlled
    areas (slide 20). Excluded from the Nav2 map, so the FMS still requires reservations."""
    stage, net = sim._stage, _net(sim)
    if stage is None or net is None:
        return
    from pxr import Gf, Usd, UsdGeom, Vt

    owned = {e for named in net.get("routes", []) for e in named["edges"]}
    lanes = [e for e in net["edges"] if "pallet" in e["roles"] or e["id"] in owned]
    boxes = [r["bounds"] for r in net["resources"] if r["kind"] == "junction"]
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        if stage.GetPrimAtPath(GUIDES):
            stage.RemovePrim(GUIDES)
        for name, colour, width, curves in (
                ("OneWay", (0.46, 0.73, 0.0), 0.12, [e["points"] for e in lanes if e["one_way"]]),
                ("TwoWay", (0.2, 0.5, 1.0), 0.12, [e["points"] for e in lanes if not e["one_way"]]),
                ("ControlledAreas", (0.95, 0.6, 0.1), 0.06, [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)] for x0, y0, x1, y1 in boxes])):
            if not curves:
                continue
            curve = UsdGeom.BasisCurves.Define(stage, f"{GUIDES}/{name}")
            curve.CreateTypeAttr(UsdGeom.Tokens.linear)
            curve.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(x, y, 0.05) for points in curves for x, y in points]))
            curve.CreateCurveVertexCountsAttr(Vt.IntArray([len(points) for points in curves]))
            curve.CreateWidthsAttr(Vt.FloatArray([width]))
            curve.SetWidthsInterpolation(UsdGeom.Tokens.constant)
            curve.CreateDisplayColorAttr(Vt.Vec3fArray([Gf.Vec3f(*colour)]))


# ---- actions ------------------------------------------------------------------------------------------------------------------

def _open(sim, step, name=None):
    if name != sim._route_name:  # another route: frame it anew
        _map(sim).view = _map(sim).selected = _map(sim).start = None
    sim._route_step, sim._route_name = step, name
    _say(sim, "")


def _edit_lanes(sim):
    """The forklift lanes as they are, without naming a route first."""
    _open(sim, "geometry")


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
    journeys = sim._route_editor.prepare(sim._stage).spec.journeys
    set_candidate(sim, _ws(sim).from_missions(_net(sim), journeys), "One route per scene mission, over the existing lanes")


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


def _running(sim):
    return (sim._run or {}).get("state") == "running"


def _use(sim):
    """One press for R04 to R08: validate, save and activate the draft, starting the simulation first when it does not run."""
    sim._use_lanes()
    _open(sim, "validate", sim._route_name)


def _use_button(sim, enabled=True):
    busy = sim._starting is not None
    _button("Working..." if busy else "Use these lanes", "play", lambda: _act(sim, _use), primary=True, enabled=enabled and not busy)


def _cancel_activation(sim):
    _fms().cancel_activation()
    _say(sim, "Activation cancelled: the saved revision is kept and the active graph is unchanged")


def _guided_test(sim, number, named):
    started = _fms().guided_test(number, named)
    _say(sim, f"Guided route test of {named['name']}: {', '.join(started)} driving it empty")


# ---- the lane map: what the mouse does on it -----------------------------------------------------------------------------------

def _map(sim):
    if getattr(sim, "_route_map", None) is None:
        sim._route_map = SimpleNamespace(view=None, tool="move", selected=None, start=None, drag=None, undo=[], floor=None, loading=None,
                                         provider=None, widget=None)
    return sim._route_map


def _role(sim):
    return _ws(sim).route(_net(sim), sim._route_name)["role"] if sim._route_name else "pallet"


def _floor(sim):
    """The occupancy map behind the lanes, read off the Kit thread; None until it is there. Without it the lanes can still be edited: the
    validation names a missing map."""
    state = _map(sim)
    try:
        if state.floor is None and state.loading is None and sim._stage is not None:
            state.loading = sim._executor.submit(sim._route_editor.floor, sim._route_editor.prepare(sim._stage).map_path)
        if state.floor is None and state.loading is not None and state.loading.done():
            state.floor = state.loading.result()
    except (ValueError, OSError):
        pass
    return state.floor


def _paint(sim, net=None):
    import numpy as np

    state, issue = _map(sim), _issue(sim)
    image = sim._route_schematic.render(net or _net(sim), sim._route_name, issue_at=issue and tuple(issue["at"]), width=MAP_W, height=MAP_H,
                                        view=state.view, role=_role(sim), selected=state.selected, floor=state.floor)
    if state.provider is None:
        state.provider = ui.ByteImageProvider()
    state.provider.set_bytes_data(list(np.ascontiguousarray(image).tobytes()), [MAP_W, MAP_H])


def _shaped(sim, x, y):
    """The candidate with what is being dragged dropped at map pixel (x, y), and what is chosen then."""
    state, ws, net = _map(sim), _ws(sim), _net(sim)
    at = state.view.world(x, y)
    if state.drag[0] == "bend":
        net, index = ws.add_point(net, state.drag[3], at)
        return net, ("point", state.drag[3], index)
    return _placed(ws, net, state.selected, at), state.selected


def _placed(ws, net, chosen, at):
    if chosen[0] == "point":
        return ws.move_point(net, chosen[1], chosen[2], at)
    node = ws.node(net, chosen[1])
    return ws.move_node(net, chosen[1], at[0] - node["x"], at[1] - node["y"])


def _press(sim, x, y, button):
    state, net = _map(sim), _net(sim)
    if button == 1:
        state.drag = ("pan", x, y, state.view)
        return
    if button != 0:
        return
    at = state.view.world(x, y)
    hit = _ws(sim).pick(net, at, 9 / state.view.scale, _role(sim))
    if state.tool == "draw":
        _act(sim, _draw, hit[1] if hit and hit[0] == "node" else None, at)
    elif state.tool == "junction":
        if hit and hit[0] != "node":
            _act(sim, _junction, hit[1], at)
    elif state.tool == "bend":
        if hit and hit[0] in ("lane", "point"):
            state.drag = ("bend", x, y, hit[1])
    else:
        state.selected = hit
        state.drag = ("item", x, y) if hit and hit[0] != "lane" else ("choose", x, y)
        _paint(sim)


def _drag(sim, x, y):
    state = _map(sim)
    if state.drag is None:
        return
    if state.drag[0] == "pan":
        state.view = state.drag[3].pan(x - state.drag[1], y - state.drag[2])
        _paint(sim)
    elif state.drag[0] in ("item", "bend"):
        try:
            _paint(sim, _shaped(sim, x, y)[0])
        except ValueError:
            pass  # a port stays where it is; the release says why


def _release(sim, x, y):
    """Dropping makes the new candidate; the page is only rebuilt now, never under a pressed mouse."""
    state = _map(sim)
    drag = state.drag
    if drag is None:
        return
    moved = max(abs(x - drag[1]), abs(y - drag[2])) > 3
    if drag[0] == "bend" or drag[0] == "item" and moved:
        _act(sim, _drop, x, y)
    state.drag = None
    _fill_place(sim)
    sim._setup_frame.rebuild()


def _drop(sim, x, y):
    net, chosen = _shaped(sim, x, y)
    _map(sim).selected = chosen
    set_candidate(sim, net, _verdict(sim, net, chosen))


def _draw(sim, node_id, at):
    state = _map(sim)
    if state.start is None:
        if node_id is None:
            raise ValueError("Start the lane at a point: a port, a junction or a holding point")
        state.start, state.selected = node_id, ("node", node_id)
        return _say(sim, f"From {node_id}: click where the lane goes")
    begin = state.start
    net, reached = _ws(sim).draw_lane(_net(sim), sim._route_name, begin, node_id or at)
    state.start = None if _ws(sim).node(net, reached)["kind"] in ("port", "junction") else reached
    state.selected = ("lane", f"L_{begin}_{reached}")
    set_candidate(sim, net, _verdict(sim, net, state.selected))


def _junction(sim, lane_id, at):
    net, name = _ws(sim).add_junction(_net(sim), lane_id, at)
    _map(sim).selected = ("node", name)
    set_candidate(sim, net, f"{name} added. Use Draw lane from it; put the first point outside its amber area.")


def _verdict(sim, net, chosen):
    """What the edit did to the room beside the lanes it touched, at once; the validation checks everything."""
    grid, role = _floor(sim), _role(sim)
    lanes = [e for e in net["edges"] if chosen[1] in (e["id"], e["a"], e["b"]) and role in e["roles"]]
    text = f"Candidate changed: {chosen[1]}. Revalidate before saving."
    if grid is None or not lanes:
        return text
    free, needs = min(sim._route_editor.room(grid, e["points"], role) for e in lanes)
    return f"{text} {free:.2f} m free beside the lane, the loaded vehicle needs {needs:.2f} m" + ("" if free >= needs else ": TOO NARROW")


def _place(sim):
    inputs, state = _inputs(sim), _map(sim)
    net = _placed(_ws(sim), _net(sim), state.selected, (inputs["px"].as_float, inputs["py"].as_float))
    set_candidate(sim, net, _verdict(sim, net, state.selected))


def _spot(sim):
    """Where the chosen point is, or None."""
    chosen, net = _map(sim).selected, _net(sim)
    if chosen and chosen[0] == "node":
        found = next((n for n in net["nodes"] if n["id"] == chosen[1]), None)
        return found and (found["x"], found["y"])
    if chosen and chosen[0] == "point":
        edge = next((e for e in net["edges"] if e["id"] == chosen[1]), None)
        return tuple(edge["points"][chosen[2]]) if edge and chosen[2] < len(edge["points"]) - 1 else None
    return None


def _fill_place(sim):
    spot = _spot(sim)
    if spot:
        _inputs(sim)["px"].set_value(round(spot[0], 2))
        _inputs(sim)["py"].set_value(round(spot[1], 2))


def _remove(sim):
    state, ws = _map(sim), _ws(sim)
    kind, name, *index = state.selected
    net = ws.remove_point(_net(sim), name, index[0]) if kind == "point" else ws.delete_lane(_net(sim), name)
    state.selected, state.start = None, None
    set_candidate(sim, net, f"Bend removed from {name}" if index else f"Deleted {name}. Validation tells whether every journey still has a way.")


def _direction(sim, direction):
    name = _map(sim).selected[1]
    set_candidate(sim, _ws(sim).set_lane(_net(sim), name, direction=direction), f"{name}: direction changed. Revalidate before saving.")


def _take_off(sim):
    name = _map(sim).selected[1]
    net = _ws(sim).set_lane(_net(sim), name, role=_role(sim), allowed=False)
    _map(sim).selected = None
    set_candidate(sim, net, f"{name} is closed to this vehicle type; the others keep it")


def _undo(sim):
    state = _map(sim)
    if state.undo:
        state.selected = state.start = None
        sim._draft = sim._route_editor.draft_of(state.undo.pop())
        draw_guides(sim)
        _say(sim, "Undone")


def _tool(sim, tool):
    _map(sim).tool, _map(sim).start = tool, None
    _say(sim, "")


def _zoom(sim, factor):
    state = _map(sim)
    state.view = state.view.zoom(factor, _spot(sim)) if factor else None  # None: fit again
    sim._setup_frame.rebuild()


def _issue(sim):
    outcome = sim._route_outcome
    if outcome is None or outcome.passed or outcome.hash != sim._draft.hash:
        return None
    return next((i for i in outcome.issues if i.get("at")), None)


def _fix(sim, issue):
    """R04 > R04B: the map, at the place that failed."""
    _open(sim, "geometry", sim._route_name)
    if issue and issue.get("at"):
        state, at = _map(sim), tuple(issue["at"])
        state.selected = _ws(sim).pick(_net(sim), at, 2.0, _role(sim))
        state.view = sim._route_schematic.fit(_net(sim), sim._route_name, MAP_W, MAP_H, _role(sim)).zoom(4, at)
        _fill_place(sim)


def _check_lanes(sim):
    _open(sim, "validate", sim._route_name)
    sim._validate_route()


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
            _button("Edit AGV lanes", "gear", lambda: _act(sim, _edit_lanes), primary=True)
            _button("New route", "pin", lambda: _act(sim, _new))
            _button("Load authored lanes", "file", sim._load_route_draft)  # after an update that changed them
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
            _button("Check step by step", "check", lambda: _open(sim, "validate"), enabled=changed)
            _use_button(sim, changed)
        w.info_line("These lanes are not in use yet. Use these lanes checks them, saves them and switches the robots to them." if changed
                    else "The robots use these lanes. Any change here is a draft until you press Use these lanes.")


def _stepper(sim):
    steps = STEPS if sim._route_name or sim._route_step == "endpoints" else [s for s in STEPS if s[0] in ("geometry", "validate")]
    order = [key for key, _ in steps]
    current = order.index(sim._route_step) if sim._route_step in order else len(order)
    w.stepper([(title, "done" if i < current else "current" if i == current else "pending") for i, (_, title) in enumerate(steps)])


def _schematic(sim, net, issue_at=None):
    import numpy as np

    key = (sim._draft.hash, sim._route_name, issue_at)
    if getattr(sim, "_schematic_key", None) != key:
        image = sim._route_schematic.render(net, sim._route_name, issue_at=issue_at, width=520, height=300, role=_role(sim), floor=_floor(sim))
        if getattr(sim, "_schematic_provider", None) is None:
            sim._schematic_provider = ui.ByteImageProvider()
        sim._schematic_provider.set_bytes_data(list(np.ascontiguousarray(image).tobytes()), [520, 300])
        sim._schematic_key = key
    with w.panel("Schematic", height=380, subtitle="green one-way, blue two-way, amber controlled areas"):
        ui.ImageWithProvider(sim._schematic_provider, height=300, fill_policy=ui.IwpFillPolicy.IWP_PRESERVE_ASPECT_FIT)


def editor(sim, stage, net):
    with ui.HStack(height=34, spacing=8):
        _button("Routes", "reset", lambda: _open(sim, None))
        w.label(sim._route_name or ("New route" if sim._route_step == "endpoints" else "Forklift AGV lanes"), "section", height=34)
    if sim._route_step == "revision":
        revision(sim, net)
        return
    _stepper(sim)
    if sim._route_step == "geometry":
        geometry(sim, net)
        w.info_line(status(sim)[0], "doc", "#FFFFFF")
        return
    outcome = sim._route_outcome if sim._route_outcome is not None and sim._route_outcome.hash == sim._draft.hash else None
    issue = _issue(sim)
    with ui.HStack(spacing=12, height=0):
        with ui.VStack(spacing=10, height=0):
            {"endpoints": endpoints, "holding": holding, "rules": rules, "validate": validation}[sim._route_step](
                sim, stage, net, outcome)
        with ui.VStack(width=ui.Pixel(560), height=0):
            _schematic(sim, net, issue and tuple(issue["at"]))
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


def geometry(sim, net):
    """R02 and R04B: the lanes on the map of the floor, edited with the mouse; exact positions are typed below it."""
    state = _map(sim)
    _floor(sim)
    if state.view is None:
        state.view = sim._route_schematic.fit(net, sim._route_name, MAP_W, MAP_H, _role(sim))
    if state.drag is None:
        _paint(sim)
    with ui.HStack(height=34, spacing=8):
        for tool, text in TOOLS:
            _button(text, None, lambda t=tool: _tool(sim, t), primary=state.tool == tool)
        _button("Undo", "reset", lambda: _act(sim, _undo), enabled=bool(state.undo))
        ui.Spacer(width=16)
        _button("Zoom in", None, lambda: _zoom(sim, 1.6))
        _button("Zoom out", None, lambda: _zoom(sim, 1 / 1.6))
        _button("Fit", None, lambda: _zoom(sim, None))
    w.label(HINTS[state.tool] + (f" Drawing from {state.start}." if state.start else ""), "small", height=20)
    with ui.HStack(height=MAP_H):
        with ui.ZStack(width=ui.Pixel(MAP_W), height=MAP_H):
            ui.ImageWithProvider(state.provider, width=ui.Pixel(MAP_W), height=MAP_H, fill_policy=ui.IwpFillPolicy.IWP_STRETCH)
            state.widget = ui.Rectangle(style={"background_color": 0x00000000})
            state.widget.set_mouse_pressed_fn(lambda x, y, button, *_: _press(sim, *_pixel(state.widget, x, y), button))
            state.widget.set_mouse_moved_fn(lambda x, y, *_: _drag(sim, *_pixel(state.widget, x, y)))
            state.widget.set_mouse_released_fn(lambda x, y, *_: _release(sim, *_pixel(state.widget, x, y)))
        ui.Spacer()
    w.label("Green one-way, blue two-way, grey other vehicles only; amber controlled areas; yellow holding points, white junctions, violet ports",
            "small", height=20)
    _chosen(sim, net)
    with ui.HStack(height=34, spacing=8):
        if sim._route_name:
            _button("Configure rules", "gear", lambda: _open(sim, "rules", sim._route_name))
        _button("Check lanes", "check", lambda: _check_lanes(sim), enabled=sim._route_future is None)
        _use_button(sim, sim._active_revision is None or sim._draft.hash != sim._active_revision.get("networkHash"))
        w.info_line("A draft changes nothing on the floor until you press Use these lanes.")


def _pixel(widget, x, y):
    """Mouse callbacks report screen positions: the pixel of the map under the pointer."""
    scale = MAP_W / (widget.computed_width or MAP_W)
    return (x - widget.screen_position_x) * scale, (y - widget.screen_position_y) * scale


def _chosen(sim, net):
    """The point or lane chosen on the map, and what can be done with it."""
    state = _map(sim)
    kind, name = (state.selected or (None, None))[:2]
    edge = next((e for e in net["edges"] if e["id"] == name), None)
    node = next((n for n in net["nodes"] if n["id"] == name), None)
    with w.panel("Chosen on the map", height=96):
        if kind == "node" and node and node["kind"] in ("port", "dock"):
            w.label(f"{name}: a {node['kind']}, fixed to its docking pose in the scene", "", height=34)
        elif kind in ("node", "point") and _spot(sim):
            with ui.HStack(height=34, spacing=8):
                w.label(f"{name} ({node['kind']})" if kind == "node" else f"Bend {state.selected[2]} of {name}", "", height=34)
                for axis in ("px", "py"):
                    w.label("x (m)" if axis == "px" else "y (m)", "muted", width=ui.Pixel(44), height=34)
                    _field(_inputs(sim)[axis], "float", width=ui.Pixel(90))
                _button("Place", "target", lambda: _act(sim, _place))
                if kind == "point":
                    _button("Remove bend", "stop", lambda: _act(sim, _remove))
        elif kind == "lane" and edge:
            with ui.HStack(height=34, spacing=8):
                w.label(f"{name}: {edge['a']} to {edge['b']}", "", height=34)
                _button("Two-way", None, lambda: _act(sim, _direction, "two-way"), primary=not edge["one_way"])
                _button(f"Only to {edge['b']}", None, lambda: _act(sim, _direction, "forward"), primary=edge["one_way"])
                _button(f"Only to {edge['a']}", None, lambda: _act(sim, _direction, "backward"))
                if len(edge["roles"]) > 1:
                    _button("Close to this vehicle", None, lambda: _act(sim, _take_off))
                _button("Delete lane", "stop", lambda: _act(sim, _remove))
        else:
            w.label("Nothing chosen yet", "muted", height=34)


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
            with ui.HStack(height=34, spacing=8):
                _use_button(sim, not busy)
                _button("Only save", "doc", lambda: _act(sim, _save), enabled=not busy and sim._starting is None)
        else:
            w.info_line("Save / activate remains blocked for this invalid candidate. Fix the issue and revalidate.", "bad_circle", "#F0AA28")
            _button("Fix in editor", "gear", lambda: _act(sim, _fix, _issue(sim)), primary=True)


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
        w.info_line(f"r{number} is saved but not in use. " + ("The robots switch to it once the changed lanes are clear." if _running(sim) else
                    "Use these lanes starts the simulation and switches the robots to it."))
        _use_button(sim)
    w.info_line(line, "doc", "#FFFFFF")


def _waiting(sim, pending, active):
    if not _running(sim):  # the gates read where the robots really stand, so nothing can clear before the run
        with w.panel(f"r{pending['number']} is saved and ready", height=120):
            w.label("The robots switch to these lanes by themselves once the simulation runs.", height=22)
            with ui.HStack(height=34, spacing=8):
                button = w.IconButton(sim._start_button.text, "play", sim._start_pressed, primary=True)
                button.enabled = sim._start_button.enabled
                button.build()
                _button("Cancel", "stop", lambda: _act(sim, _cancel_activation), enabled=pending["state"] != "recording")
        return
    area, vehicle = pending.get("waiting") or (None, None)
    title = f"Waiting for {area}" if area else "Recording the activation" if pending["state"] == "recording" else "Checking clearance"
    with w.panel(title, height=300, subtitle=f"affected: {', '.join(pending['areas']) or '…'}"):
        if vehicle:
            w.label(f"FMS holds new affected grants: running jobs finish on their lanes, new ones wait. {vehicle} still occupies {area}, so "
                    f"{('r' + str(active['number'])) if active else 'the active graph'} remains active while r{pending['number']} waits.",
                    "", word_wrap=True, height=0)
        w.label("Activation gates", "section", height=26)
        for index, (name, ok, detail) in enumerate(pending["gates"] or [], 1):
            w.check_chip(f"{index}  {name}", ok)
            if detail and not ok:
                w.label(f"        {detail}", "amber", word_wrap=True, height=0)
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
