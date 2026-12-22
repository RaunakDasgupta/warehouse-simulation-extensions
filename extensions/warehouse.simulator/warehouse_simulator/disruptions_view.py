"""Run & results > Disruptions: the operator closes an area, lets a pedestrian cross, or takes a station or vehicle out of service, and gives
it back after the checks (V8 slides 10, 18 and 19, arch slide 39). The rules are the FMS's; this only shows them and passes the clicks on."""
import omni.ui as ui

from warehouse_ui import hub, widgets as w


def _state(sim):
    """What the operator chose here, kept while the page is drawn again."""
    if getattr(sim, "_disruption", None) is None:
        sim._disruption = {"area": 0, "note": ""}
    return sim._disruption


def act(sim, action, *args, **kwargs):
    state = _state(sim)
    try:
        action(*args, **kwargs)
        state["note"] = ""
    except (ValueError, KeyError, RuntimeError, OSError) as error:
        state["note"] = str(error)
    sim._setup_frame.rebuild()


def fleet_state():
    """What the pages show of the FMS: they are drawn again when it changes."""
    fms = hub.get("FMS")
    if not hasattr(fms, "closure_rows"):
        return None
    return (fms.vehicle_states(), {v: round(p) for v, p in fms.battery_levels().items()}, fms.charger_rows(), fms.closure_rows(),
            fms.out_of_service(), fms.left_loads(), len(fms.closable_areas()))


def left_loads(fms):
    return fms.left_loads() if hasattr(fms, "left_loads") else {}


def attention():
    """What waits for the operator: (vehicles out of service, loads the last run left on a vehicle)."""
    fms = hub.get("FMS")
    return (fms.out_of_service() if hasattr(fms, "out_of_service") else {}), left_loads(fms)


def attention_panel(sim):
    """On the Overview, right under the box that points to it; nothing when nothing waits."""
    out, left = attention()
    if not out and not left:
        return
    note = _state(sim)["note"]
    with w.panel("Waits for you", height=60 + 34 * (len(out) + len(left) + bool(note))):
        out_rows(sim, hub.get("FMS"), out)
        if note:
            w.label(note, "amber", height=34)


def out_rows(sim, fms, out):
    """A row per vehicle out of service with the button that gives it back, and one per load that the last run left on a vehicle."""
    for load, (vehicle, port) in sorted(left_loads(fms).items()):
        with ui.HStack(height=34, spacing=8):
            w.label(load, "", width=ui.Pixel(200), height=34)
            w.label(f"was on {vehicle} when the last run ended; {port} is kept for it", "amber", height=34)
            w.IconButton("Put down there", "check", lambda l=load: act(sim, fms.put_down, l), width=190).build()
    for vehicle, why in sorted(out.items()):
        with ui.HStack(height=34, spacing=8):
            w.label(f"{vehicle}   out of service", "", width=ui.Pixel(200), height=34)
            w.label(why, "amber", height=34)
            w.IconButton("Inspected: go on", "check", lambda v=vehicle: act(sim, fms.bring_back, v, inspected=True), width=190).build()


def panel(sim):
    fms, state = hub.get("FMS"), _state(sim)
    if not hasattr(fms, "closure_rows"):
        return
    areas, rows, out = fms.closable_areas(), fms.closure_rows(), fms.out_of_service()
    with w.panel("Disruptions", height=120 + 34 * (len(rows) + len(out) + len(left_loads(fms))), subtitle="close an area for new traffic; what is inside leaves first"):
        with ui.HStack(height=34, spacing=8):
            if areas:
                index = min(state["area"], len(areas) - 1)
                box = ui.ComboBox(index, *areas, height=34, width=ui.Pixel(260))
                box.model.get_item_value_model().add_value_changed_fn(lambda m: state.update(area=m.as_int))
                chosen = lambda: areas[min(state["area"], len(areas) - 1)]
                w.IconButton("Close for maintenance", "stop", lambda: act(sim, fms.close_area, chosen())).build()
                w.IconButton("Pedestrian crossing", "target", lambda: act(sim, fms.close_area, chosen(), "crossing")).build()
            else:
                w.label("Junctions, stations and lanes can be closed once a route graph is active.", "muted", height=34)
        for name, kind, closed, detail in rows:
            with ui.HStack(height=34, spacing=8):
                w.label(f"{name}   {fms.closure_kind(kind)}", "", width=ui.Pixel(330), height=34)
                w.label("closed: nobody inside" if closed == "closed" else f"closing: {detail}", "muted", height=34)
                w.IconButton("Checked: open again", "check", lambda n=name: act(sim, fms.open_area, n), width=190).build()
        out_rows(sim, fms, out)
        w.label(state["note"] or "A vehicle that carries a load goes on with it from where it stands.", "amber" if state["note"] else "small", height=24)
