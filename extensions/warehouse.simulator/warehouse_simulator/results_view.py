"""Panels with numbers that run along, each in a frame of its own, so that the page around it is not drawn again (an open drop-down would
close). Run & results > Results of this run: what the FMS measured, beside slide 16's values, to be read from one photo. Stations > What the
stations do: each slot's operation with its time and reason (arch slide 98)."""
import omni.ui as ui

from warehouse_ui import hub, widgets as w


def _results():
    fms = hub.get("FMS")
    return fms.run_results() if hasattr(fms, "run_results") else {}


def _beside(pair):
    """A measured value beside the slide's: within a tenth of it is right; slower is a robot that had no room, faster a fault."""
    measured, slide = pair
    if not measured:
        return ("dot", "off", "not driven")
    return ("dot", "ok" if abs(measured - slide) <= 0.1 * slide else "warn", f"{measured:.2f} of {slide:g}")


def rows(results):
    return [[name, f"{metres} m", _beside(empty), _beside(loaded), _beside(gain), f"{100 * busy:.0f} %"]
            for name, metres, empty, loaded, gain, busy in results.get("robots", [])]


def summary(results):
    number, average, p95, hourly = results["deliveries"]
    text = f"{results['run']}: {results['seconds']:.0f} s of simulation, {number} deliveries"
    if number:
        text += f", {hourly:.1f} an hour, {average:.0f} s on average, P95 {p95:.0f} s"
    return text + (". Fast test motion is on: the speeds are not the slide's" if results["test"] else "")


def panel(sim):
    sim._results_shown = None
    sim._results = ui.Frame(height=0)
    sim._results.set_build_fn(lambda: build(sim))


def build(sim):
    results = _results()
    table = rows(results)
    with w.panel("Results of this run", height=w.table_height(len(table) or 1, 32, 48), subtitle="measured beside slide 16 of the layout deck, m/s and m/s²"):
        w.table([("Robot", 130), ("Driven", 110), ("Speed empty", 170), ("Speed loaded", 170), ("Acceleration", 170), ("Has a job", 0)],
                table or [["no run yet", "", "", "", "", ""]], row_height=32)
        w.label(summary(results) if table else "The table fills while the simulation runs.", "muted", height=34)


def operations():
    """[[port, phase, seconds in it, detail]]"""
    fms = hub.get("FMS")
    kinds = {"Idle": "off", "Blocked": "bad", "Unresolved": "warn"}
    return [[port, ("chip", phase, kinds.get(phase, "ok")), f"{seconds:.0f} s", detail or "-"]
            for port, (phase, detail, seconds) in sorted(fms.station_operations().items())] if hasattr(fms, "station_operations") else []


def operations_panel(sim):
    sim._operations_shown = None
    sim._operations = ui.Frame(height=0)
    sim._operations.set_build_fn(build_operations)


def build_operations():
    table = operations()
    with w.panel("What the stations do", height=w.table_height(len(table) or 1, 32), subtitle="seconds of simulation in this phase"):
        w.table([("Port", 190), ("Operation", 200), ("For", 100), ("Detail", 0)], table or [["no run yet", "", "", ""]], row_height=32)


def refresh(sim):
    """Draw the panel on the open tab again when a number on it changed."""
    if getattr(sim, "_operations", None) is not None and sim._tab_name == "Stations" and operations() != sim._operations_shown:
        sim._operations_shown = operations()
        sim._operations.rebuild()
    if getattr(sim, "_results", None) is None or sim._tab_name != "Run & results":
        return
    results = _results()
    shown = (rows(results), summary(results) if results.get("robots") else "")
    if shown != sim._results_shown:
        sim._results_shown = shown
        sim._results.rebuild()
