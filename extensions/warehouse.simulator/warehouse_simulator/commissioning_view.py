"""The 'Commissioning (simulation)' panel of the Simulator's Fleet tab. Data comes from `sim_commissioning.status`; the buttons call the
Simulator's commissioning methods, which write the session layer only. Loaded lazily by window.py, never imported by tests."""
import importlib.util
import sys
from pathlib import Path

import omni.ui as ui

from warehouse_ui import widgets as w

ROW = 32
COLUMNS = [("Vehicle", 140), ("Ready", 150), ("Loaded radius", 190), ("Source", 120), ("Manual", 0)]
NOTE_LINES = ("Start simulation does all of this by itself. Use this page only to set a vehicle by hand or to look at the values.",
              "Simulation-derived: loaded radii are geometric estimates, not measurements, and are not live docking evidence.",
              "Everything is written to the session layer only; the scene file is never changed.")
SOURCES = {"simulation": "simulation", "manual": "manual"}


def _sibling(name, filename):
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def model():
    return _sibling("warehouse_simulator_sim_commissioning", "sim_commissioning.py")


def act(sim, fn, *args):
    """Run a Simulator commissioning method, then redraw the tab so it shows the new session-layer values."""
    fn(*args)
    frame = getattr(sim, "_setup_frame", None)
    if frame is not None:
        frame.rebuild()


def _cell(text, width, chip_kind=None):
    if chip_kind is None:
        w.label(text, height=ROW, width=ui.Pixel(width) if width else ui.Fraction(1))
        return
    with ui.HStack(width=ui.Pixel(width)):
        with ui.VStack(width=ui.Pixel(w.chip_width(text))):
            ui.Spacer()
            w.chip(text, chip_kind)
            ui.Spacer()
        ui.Spacer()


def _radius_text(info):
    if info["radius"] is None:
        return "not set"
    return f"{info['radius']:.2f} m" + (" (estimate)" if info["source"] == "simulation" else "")


def _vehicle_row(sim, name, info):
    with ui.ZStack(height=ROW):
        ui.Rectangle(name="row")
        with ui.HStack(spacing=0):
            ui.Spacer(width=10)
            _cell(name, COLUMNS[0][1])
            _cell("Ready" if info["ready"] else "Not ready", COLUMNS[1][1], "ok" if info["ready"] else "off")
            _cell(_radius_text(info), COLUMNS[2][1])
            _cell(SOURCES.get(info["source"], "-"), COLUMNS[3][1])
            with ui.HStack(spacing=8):
                for text, ready in (("Mark ready", True), ("Clear", False)):
                    with ui.VStack(width=ui.Pixel(100 if ready else 84)):
                        ui.Spacer()
                        button = w.IconButton(text, None, lambda n=name, r=ready: act(sim, sim._set_vehicle_ready, n, r),
                                              height=26, width=100 if ready else 84)
                        button.enabled = info["ready"] != ready
                        button.build()
                        ui.Spacer()
                ui.Spacer()


def section(sim, stage):
    state = model().status(stage)
    vehicles, ports = state["vehicles"], state["ports"]
    validated = sum(1 for p in ports.values() if p["valid"])
    extra = 22 * len(NOTE_LINES) + 34 + 22 + 8 * (len(NOTE_LINES) + 2)
    with w.panel("Commissioning (simulation)", height=w.table_height(len(vehicles) or 1, ROW, extra)):
        for line in NOTE_LINES:
            w.info_line(line, "info")
        with ui.HStack(height=34, spacing=8):
            w.IconButton("Auto-commission fleet", "play", lambda: act(sim, sim._commission_auto)).build()
            w.IconButton("Clear commissioning", "reset", lambda: act(sim, sim._commission_clear)).build()
        with ui.VStack(spacing=2):
            with ui.ZStack(height=30):
                ui.Rectangle(name="header")
                with ui.HStack():
                    ui.Spacer(width=10)
                    for title, width in COLUMNS:
                        w.label(title, "muted", width=ui.Pixel(width) if width else ui.Fraction(1), height=30)
            for name, info in vehicles.items():
                _vehicle_row(sim, name, info)
            if not vehicles:
                with ui.ZStack(height=ROW):
                    ui.Rectangle(name="row")
                    w.label("  no vehicles discovered", height=ROW)
        w.info_line(f"Docking validated on {validated} of {len(ports)} access points", "ok_circle" if ports and validated == len(ports) else "info")
