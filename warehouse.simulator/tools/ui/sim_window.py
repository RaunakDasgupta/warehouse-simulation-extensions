"""Kit smoke for the Simulator window: builds it with the real window layer and the real scene's data, then saves one screenshot per tab.

Run through warehouse.ui/tools/shoot.py (GALLERY_SHOT is the base PNG path; each tab adds its name). Slot and load rows below are
sample ledger data because no storefront is attached; everything else is read from Final_Assembly.usd.
"""
import asyncio
import importlib
import importlib.util
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import omni.kit.app
import omni.kit.renderer_capture
import omni.ui as ui
from pxr import Usd

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "warehouse_simulator"
EXTS = ROOT.parent
TABS = ("Overview", "WMS", "FMS", "Fleet", "Logs", "Setup", "Loads and stations", "Vehicles")
for folder in (EXTS / "warehouse.wms", EXTS / "warehouse.wms" / "tools" / "ui", EXTS / "warehouse.fms", EXTS / "warehouse.fms" / "tools" / "ui"):
    sys.path.insert(0, str(folder))


def beat():
    """Touch the heartbeat file shoot.py watches, so it can tell this script is still making progress."""
    path = os.environ.get("SHOT_HEARTBEAT")
    if path:
        Path(path).touch()


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, PKG / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


async def frames(count):
    app = omni.kit.app.get_app()
    for _ in range(count):
        await app.next_update_async()
        beat()


def vehicles_owner(stage):
    """The real FleetPanel (roster, readiness, approve/commission buttons) on the real scene, with a stopped timeline and no commissioning."""
    package = types.ModuleType("nav2_ui")
    package.__path__ = [str(EXTS / "warehouse.vehicles" / "forklift_nav2")]
    sys.modules["nav2_ui"] = package
    panel_module = importlib.import_module("nav2_ui.fleet_panel")
    panel = panel_module.FleetPanel(SimpleNamespace(get_stage=lambda: stage, get_selection=lambda: None), SimpleNamespace(is_stopped=lambda: True))

    def build_page():
        panel.attach(ui.Frame())
        panel.refresh(stage)

    return SimpleNamespace(build_page=build_page)


async def main():
    await frames(5)
    import wms_sample
    from warehouse_ui import hub
    setup_view = load("warehouse_simulator_setup_view", "setup_view.py")
    run_control = load("warehouse_simulator_run_control", "run_control.py")
    route_editor = load("warehouse_simulator_route_editor", "route_editor.py")
    load_spawn = load("load_spawn", "load_spawn.py")
    window = load("warehouse_simulator_window", "window.py")
    stage = Usd.Stage.OpenMasked(str(ROOT / "Final_Assembly.usd"), Usd.StagePopulationMask(["/World/Fleet"]), Usd.Stage.LoadNone)
    stage.ExpandPopulationMask()
    import fms_sample
    hub.register("WMS", wms_sample.owner())
    hub.register("FMS", fms_sample.owner(stage))
    hub.register("Vehicles", vehicles_owner(stage))

    sim = SimpleNamespace(
        _stage=stage, _fleet_scene=True, _tab_name="Overview", _selected_prim="/World/Fleet/Ports/AUTOSTORE_OUT", _records=[],
        _slots=[{"port": "AUTOSTORE_OUT", "role": "source_release", "state": "empty"},
                {"port": "PACKING_IN", "role": "delivery", "state": "reserved", "loadId": "CARTON_1001", "vehicle": "AMR_01"},
                {"port": "SHIPPING_IN", "role": "delivery", "state": "occupied", "loadId": "CARTON_1002"}],
        _loads=[{"id": "CARTON_1001", "orderId": "ORD_1001", "state": "in_transit", "vehicle": "AMR_01"},
                {"id": "CARTON_1002", "orderId": "ORD_1002", "state": "at_shipping", "location": "SHIPPING_IN"},
                {"id": "CARTON_1003", "orderId": "ORD_1003", "state": "planned"}],
        _run=None, _run_error=None, _spawn=None, _spawn_message="", _draft=None, _route_outcome=None, _route_history=[], _route_future=None,
        _route_message="", _fleet_details=SimpleNamespace(text="RetailToPacking: AUTOSTORE_OUT → PACKING_IN\n  Ports validated; no vehicle commissioned\nTrolleyToStaging: SORTING_OUT → TROLLEY_STAGING\n  Ports validated; no vehicle commissioned"),
        _setup_view=setup_view, _run_control=run_control, _route_editor=route_editor, _load_spawn=load_spawn,
        _api_url=lambda: "http://localhost:8001/api/v1", _station_error=None,
    )
    for name in ("_refresh_setup", "_discover", "_run_action", "_run_from_ui", "_toggle_pause", "_reset", "_open_prepared_scene", "_select_in_scene",
                 "_start_spawn", "_load_route_draft", "_validate_route", "_save_route"):
        setattr(sim, name, lambda *a, **k: None)
    sim._selected_port = lambda: sim._selected_prim.rsplit("/", 1)[-1] if (sim._selected_prim or "").startswith("/World/Fleet/Ports/") else None
    commissioning = load("warehouse_simulator_sim_commissioning", "sim_commissioning.py")  # the real session-layer writes, so the panel shows real state
    sim._commission_auto = lambda: commissioning.apply(stage)
    sim._commission_clear = lambda: commissioning.clear(stage)
    sim._set_vehicle_ready = lambda name, ready: commissioning.set_vehicle(stage, name, ready)
    sim._set_port_validated = lambda name, valid: commissioning.set_port(stage, name, valid)
    if os.environ.get("SIM_AUTO_COMMISSION"):
        sim._commission_auto()

    def set_tab(name):
        sim._tab_name = name
        window.show_tab(sim)
        sim._tab_row.rebuild()
        sim._setup_frame.rebuild()

    def build_setup():
        with ui.VStack(spacing=10, height=0):
            window.tab(sim, stage)

    sim._set_tab, sim._build_setup = set_tab, build_setup
    from warehouse_ui import logs  # sample rows for the Logs tab, the way the stacks and FMS report them
    for second in range(12):
        logs.report("AMR_02 Nav2", f"[lifecycle_manager-4] [INFO] [17970001{second:02d}.47] [amr_02.lifecycle_manager]: "
                    "Waiting for service map_server/get_state...")
    logs.report("FMS AMR_01", "Nav2 arrival disagrees with the live PhysX chassis position", "error")
    logs.report("AGV_01 Nav2", "[controller_server-3] [WARN] [1797000201.1] [agv_01.controller_server]: Failed to make progress")
    logs.report("warehouse.simulator", "[warehouse.simulator] Storefront unreachable: Connection refused", "error")
    sim._view = window
    window.build(sim, "Warehouse Simulator", TABS)
    sim._window.setPosition(0, 0)
    sim._window.width, sim._window.height = 1290, 900
    window.set_mode(sim, True)
    window.show_tab(sim)
    sim._status_label.text = "Phase 1 transport legs — no motion commands sent"
    sim._progress_label.text = "Docking preflight: 0/6"
    sim._run_label.text = "○ No run"
    sim._run_label.style = window.run_colors(False)
    enabled = run_control.controls(None, True)
    sim._initialize_button.enabled, sim._start_button.enabled = enabled.initialize, enabled.start
    sim._pause_run_button.enabled, sim._stop_button.enabled, sim._reset_run_button.enabled = enabled.pause, enabled.stop, enabled.reset
    capture = omni.kit.renderer_capture.acquire_renderer_capture_interface()
    base = Path(os.environ["GALLERY_SHOT"])
    only = os.environ.get("SIM_TABS")
    for tab in TABS:
        if only and tab not in only.split(","):
            continue
        set_tab(tab)
        print("DBG tab set", tab, flush=True)
        await frames(25)
        print("DBG frames done", tab, flush=True)
        if os.environ.get("SIM_SCROLL"):
            sim._setup_frame.scroll_y = float(os.environ["SIM_SCROLL"])
            await frames(10)
        capture.capture_next_frame_swapchain(str(base.with_name(f"{base.stem}-{tab.lower().replace(' ', '-')}{base.suffix}")))
        await frames(25)
    shots = [p for p in (base.with_name(f"{base.stem}-{t.lower()}{base.suffix}") for t in TABS) if p.exists()]
    if shots:
        base.write_bytes(shots[0].read_bytes())  # shoot.py looks for the base file to know the run finished
    omni.kit.app.get_app().post_quit()


async def guarded():
    try:
        await main()
    except BaseException:
        import traceback

        traceback.print_exc()
        sys.stdout.flush()
        omni.kit.app.get_app().post_quit()


asyncio.ensure_future(guarded())
