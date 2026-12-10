import importlib.util
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
import sys
from unittest.mock import Mock, patch

import pytest
from pxr import Usd, UsdGeom


@pytest.fixture
def simulator(monkeypatch):
    root = Path(__file__).parents[2]
    for package in ("warehouse.fms", "warehouse.stations", "warehouse.wms"):
        monkeypatch.syspath_prepend(str(root / package))
    omni = ModuleType("omni")
    modules = {"omni": omni, "carb": Mock(), "forklift_nav2": ModuleType("forklift_nav2")}
    for submodule in ("ext", "kit", "timeline", "ui", "usd"):
        module = ModuleType("omni." + submodule)
        setattr(omni, submodule, module)
        modules[module.__name__] = module
    omni.ext.IExt = object
    modules["omni.kit.app"] = Mock()
    modules["forklift_nav2.process"] = SimpleNamespace(RosProcess=Mock())
    modules["forklift_nav2.runtime"] = SimpleNamespace(VehicleRuntime=Mock())
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location(
            "mission_runtime", root / "warehouse.simulator" / "warehouse_simulator" / "extension.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sim = module.WarehouseSimulatorExtension()
        sim._worker = None
        sim._fms = module.FmsDispatch()
        sim._mission = {"missionId": 4}
        sim._vehicles = Mock()
        sim._timeline = Mock()
        sim._set_ui = Mock()
        sim._reports = []
        sim._poll_elapsed = 0
        sim._awaiting_nav2 = True
        sim._nav_future = Future()
        sim._nav_future.set_result({"missionId": 4, "status": "nav2_arrived", "progress": 90})
        yield sim


def test_pickup_acknowledgement_is_required_after_transfer(simulator):
    sim = simulator
    sim._vehicles.load_carton.return_value = ([3, 5, 0], [3, 5, 1])
    ack = Future()
    sim._report = Mock(side_effect=lambda *args: sim._reports.append(ack))
    sim._poll_nav2_handoff(0.1)
    sim._report.assert_called_once_with("pickup_complete", 1.0, [3, 5, 0], [3, 5, 1])
    event = SimpleNamespace(payload={})
    sim._on_update_safe(event)
    assert sim._finishing and sim._mission
    ack.set_result(None)
    sim._on_update_safe(event)
    sim._set_ui.assert_called_with("Pickup complete — storefront confirmed", "100%")
    assert sim._mission is None


def test_no_success_when_storefront_acknowledges_a_different_mission(simulator):
    simulator._wms = Mock()
    simulator._wms.update_mission.return_value = {"missionId": 5, "status": "pickup_complete"}
    with pytest.raises(RuntimeError, match="did not acknowledge"):
        simulator._publish_report("4", {"status": "pickup_complete"})


def test_reset_authors_float_orientation_on_new_carter(simulator):
    stage = Usd.Stage.CreateInMemory()
    robot = UsdGeom.Xform.Define(stage, "/Carter").GetPrim()
    simulator._set_orientation(robot, 0)
    assert robot.GetAttribute("xformOp:orient").Get().GetReal() == 1


def test_fleet_ui_checks_real_legs_without_claiming_demo_order(simulator):
    root = Path(__file__).parents[1]
    simulator._stage = Usd.Stage.OpenMasked(str(root / "Final_Assembly.usd"),
        Usd.StagePopulationMask(["/World/Fleet/Missions", "/World/Fleet/Ports"]), Usd.Stage.LoadNone)
    simulator._stage.ExpandPopulationMask()
    simulator._fleet_details = Mock()
    simulator._poll_api = Mock()
    simulator._run_from_ui()
    simulator._poll_api.assert_not_called()
    simulator._set_ui.assert_called_once_with("Phase 1 transport legs — no motion commands sent",
                                              "Docking preflight: 0/6 passed")
    assert "RetailToShipping: PACKING_OUT → SHIPPING_IN" in simulator._fleet_details.text
    assert "TrolleyToStaging: SORTING_OUT → TROLLEY_STAGING" in simulator._fleet_details.text


def test_discovery_refresh_and_selection_follow_stage_edits_without_writes(simulator):
    from pxr import Sdf

    sim = simulator
    stage = sim._stage = Usd.Stage.CreateInMemory()
    port = stage.DefinePrim("/World/Fleet/Ports/Dock", "Xform")
    port.CreateAttribute("warehouse:allowsNewLoad", Sdf.ValueTypeNames.Bool).Set(False)
    port.CreateRelationship("warehouse:station").SetTargets(["/Missing"])
    route = stage.DefinePrim("/World/Fleet/Missions/CustomLeg", "Scope")
    route.CreateRelationship("warehouse:source").SetTargets([port.GetPath()])
    sim._usd = Mock()
    sim._usd.get_stage.return_value = stage
    sim._setup_frame = Mock()
    sim._fleet_details = Mock()
    sim._selected_prim = None
    sim._wms = Mock()
    before = stage.GetRootLayer().ExportToString()
    sim._refresh_setup()
    assert len(sim._records) == 1
    assert "Existing-load handoff" in sim._records[0][2]
    assert "/Missing (unresolved)" in sim._records[0][2]
    assert stage.GetRootLayer().ExportToString() == before
    vehicle = stage.DefinePrim("/World/Fleet/Vehicles/Visitor", "Xform")
    vehicle.CreateAttribute("warehouse:role", Sdf.ValueTypeNames.Token).Set("carton")
    sim._refresh_setup()
    assert len(sim._records) == 2 and "Role: carton" in sim._records[1][2]
    sim._choose_record(SimpleNamespace(get_item_value_model=lambda: SimpleNamespace(as_int=1)), None)
    sim._select_in_scene()
    selection = sim._usd.get_selection.return_value.set_selected_prim_paths
    selection.assert_called_once_with([str(vehicle.GetPath())], True)
    sim._usd.get_stage.return_value = Usd.Stage.CreateInMemory()
    sim._select_in_scene()
    assert sim._records == [] and selection.call_count == 1
    assert not sim._wms.mock_calls


def test_run_controls_follow_the_api_and_drive_the_timeline(simulator):
    sim = simulator
    sim._fleet_scene = True
    sim._records = [("Port", "/p", ""), ("Vehicle", "/v", "")]
    sim._run, sim._run_error, sim._run_elapsed = None, None, 0.0
    sim._run_notice, sim._run_pending = None, "start"
    for name in ("_run_label", "_initialize_button", "_start_button", "_pause_run_button", "_stop_button", "_reset_run_button"):
        setattr(sim, name, SimpleNamespace(text="", enabled=None, style=None))
    sim._api_url = lambda: "http://api"
    sim._timeline.is_playing.return_value = False
    sim._executor = Mock()

    sim._render_run()
    assert sim._initialize_button.enabled and not sim._start_button.enabled
    assert sim._run_label.text.startswith("○ No run")

    done = Future()
    done.set_result(("start", {"runId": "RUN_1", "state": "running", "epoch": 1, "inFlightMissions": []}))
    sim._run_future = done
    sim._poll_run(0.1)
    sim._timeline.play.assert_called_once()
    assert sim._pause_run_button.enabled and not sim._initialize_button.enabled
    assert sim._run_label.text == "● Run RUN_1 running (epoch 1)   |   Start done: run RUN_1 is running"

    sim._timeline.is_playing.return_value = True
    held = Future()
    held.set_result(("refresh", {"runId": "RUN_1", "state": "recovery_hold", "epoch": 2, "inFlightMissions": [3]}))
    sim._run_future = held
    sim._poll_run(0.1)
    sim._timeline.pause.assert_called_once()
    assert not sim._start_button.enabled and "RecoveryHold" in sim._run_label.text

    failed = Future()
    failed.set_exception(RuntimeError("HTTP 503"))
    sim._run_future = failed
    sim._poll_run(0.1)
    assert "HTTP 503" in sim._run_label.text and sim._run is not None

    sim._executor.submit.return_value = pressed = Future()
    sim._run_action("initialize")  # a failed button press stays on screen; the background refresh does not wipe it
    pressed.set_exception(RuntimeError("HTTP 409"))
    sim._poll_run(0.1)
    assert "Initialize Run failed: HTTP 409" in sim._run_label.text
    sim._run_future, sim._run_elapsed = None, 2.0
    sim._poll_run(0.1)
    assert "Initialize Run failed: HTTP 409" in sim._run_label.text
    sim._executor.submit.assert_called_with(sim._call_run_api, "refresh")


class _Inline:
    """Runs submitted work immediately and keeps the outcome in a Future, like the one-worker executor."""

    def submit(self, fn, *args):
        future = Future()
        try:
            future.set_result(fn(*args))
        except Exception as error:
            future.set_exception(error)
        return future


class _Api:
    def __init__(self, conflict=None):
        self.calls, self.conflict = [], conflict

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append(name)
            if self.conflict and name == "slot_reserve":
                raise self.conflict
            return []
        return call


def _station_sim(sim, api):
    scene = Usd.Stage.OpenMasked(str(Path(__file__).parents[1] / "Final_Assembly.usd"),
                                 Usd.StagePopulationMask(["/World/Fleet", "/World/Loads"]), Usd.Stage.LoadNone)
    scene.ExpandPopulationMask()
    scene.SetEditTarget(scene.GetSessionLayer())
    sim._stage, sim._setup_frame, sim._executor, sim._wms = scene, Mock(), _Inline(), api
    sim._api_url = lambda: "http://api"
    sim._run = {"state": "running", "epoch": 3}
    sim._loads = [{"id": "CARTON_1001", "orderId": "ORD_1001", "state": "planned", "contents": [{"sku": "R-1"}]}]
    sim._slots, sim._slots_synced, sim._spawn, sim._spawn_message = [], False, None, ""
    sim._station_future, sim._station_elapsed, sim._station_error = None, 0.0, None
    sim._route_future, sim._route_history = None, []
    return scene


def test_creating_a_load_runs_network_then_scene_then_network(simulator):
    api = _Api()
    scene = _station_sim(simulator, api)
    simulator._start_spawn("AUTOSTORE_OUT")
    assert simulator._spawn["phase"] == "reserve" and api.calls == ["slot_reserve", "record_effect"]
    simulator._advance_spawn()  # reservation done: the scene edit happens now
    assert scene.GetPrimAtPath("/World/Loads/CARTON_1001") and simulator._spawn["phase"] == "confirm"
    simulator._advance_spawn()
    assert simulator._spawn is None and simulator._spawn_message == "CARTON_1001 created at AUTOSTORE_OUT"
    assert api.calls == ["slot_reserve", "record_effect", "verify_effect", "slot_spawn"]
    assert simulator._station_elapsed == 99.0  # refresh the ledger view at once


def test_an_occupied_source_makes_the_load_wait_and_a_held_run_creates_nothing(simulator):
    class ConflictError(RuntimeError):
        pass

    api = _Api(conflict=ConflictError("AUTOSTORE_OUT is held for CARTON_1."))
    scene = _station_sim(simulator, api)
    simulator._start_spawn("AUTOSTORE_OUT")
    simulator._advance_spawn()
    assert "waits: AUTOSTORE_OUT is held" in simulator._spawn_message and not scene.GetPrimAtPath("/World/Loads")
    api.calls.clear()
    simulator._run = {"state": "recovery_hold", "epoch": 4}
    simulator._start_spawn("AUTOSTORE_OUT")
    assert api.calls == [] and simulator._spawn is None


def test_the_fms_can_name_the_load_to_create_and_a_busy_simulator_says_no(simulator):
    api = _Api()
    scene = _station_sim(simulator, api)
    simulator._fleet_scene = True
    simulator._loads = [{"id": "CARTON_1001", "orderId": "ORD_1001", "state": "planned", "contents": []},
                        {"id": "CARTON_1002", "orderId": "ORD_1002", "state": "planned", "contents": []}]
    assert simulator.request_spawn("AUTOSTORE_OUT", "CARTON_1002") is True  # not the oldest: the FMS chose it
    assert simulator._spawn["load"] == "CARTON_1002"
    assert simulator.request_spawn("AUTOSTORE_OUT", "CARTON_1001") is False  # one creation at a time
    assert simulator.request_spawn("AUTOSTORE_OUT", "CARTON_9") is False or simulator._spawn["load"] == "CARTON_1002"
    assert not scene.GetPrimAtPath("/World/Loads/CARTON_1001")


def test_the_first_start_derives_the_flags_installs_the_controls_and_starts_the_stacks(simulator):
    api = _Api()
    scene = _station_sim(simulator, api)
    simulator._timeline.is_stopped.return_value = True
    calls = []
    vehicles = SimpleNamespace(commission_all=lambda **kw: calls.append("commission") or "Commissioned AMR_01",
                               start_stacks=lambda: calls.append("stacks") or "Nav2 starting", stop_stacks=lambda: calls.append("stop"))
    simulator._vehicles_page = lambda: vehicles
    simulator._prepare_fleet()
    assert calls == ["commission", "stacks"]
    assert scene.GetPrimAtPath("/World/Fleet/Vehicles/AMR_01").GetAttribute("warehouse:dispatchReady").Get() is True
    simulator._timeline.is_stopped.return_value = False
    with pytest.raises(ValueError, match="Stop the timeline"):
        simulator._prepare_fleet()
    simulator._stop_fleet()
    assert calls[-1] == "stop"


def test_a_replenishment_pallet_is_made_only_where_the_spot_is_free_and_only_once(simulator):
    scene = _station_sim(simulator, _Api())
    simulator._fleet_scene = True
    assert simulator.spawn_scene_object("INBOUND_OUT", "RPL_0001") is True and scene.GetPrimAtPath("/World/Loads/RPL_0001")
    assert simulator.spawn_scene_object("INBOUND_OUT", "RPL_0001") is True  # already there: no second object
    assert simulator.spawn_scene_object("INBOUND_OUT", "RPL_0002") is False  # the first pallet still stands on the spot
    assert not scene.GetPrimAtPath("/World/Loads/RPL_0002")


def test_the_first_start_leaves_flags_the_operator_set_by_hand(simulator):
    scene = _station_sim(simulator, _Api())
    simulator._timeline.is_stopped.return_value = True
    simulator._refresh_setup = Mock()
    simulator._set_vehicle_ready("AMR_01", True)
    simulator._vehicles_page = lambda: SimpleNamespace(commission_all=lambda **kw: "ok", start_stacks=lambda: "ok")
    simulator._prepare_fleet()
    assert scene.GetPrimAtPath("/World/Fleet/Vehicles/AMR_02").GetAttribute("warehouse:dispatchReady").Get() is not True


def test_station_snapshot_registers_ports_once_then_reads_slots_and_loads(simulator):
    api = _Api()
    _station_sim(simulator, api)
    simulator._station_elapsed = 3.0
    simulator._poll_station(0.1)  # submits the read
    simulator._poll_station(0.1)  # collects it
    assert api.calls == ["sync_slots", "slots", "loads", "route_history"] and simulator._slots_synced
    api.calls.clear()
    simulator._station_elapsed = 3.0
    simulator._poll_station(0.1)
    simulator._poll_station(0.1)
    assert api.calls == ["slots", "loads", "route_history"]


def _route_sim(sim, monkeypatch, outcome):
    api = _Api()
    scene = _station_sim(sim, api)
    sim._draft = SimpleNamespace(hash="h" * 64, nodes=2, edges=1, junctions=0, network={"nodes": [], "edges": []})
    sim._route_outcome, sim._route_history, sim._route_future, sim._route_job, sim._route_message = None, [], None, "", ""
    calls = []
    fake = SimpleNamespace(
        DRAFT_FILE="fleet_routes.usda", load_draft=lambda path: sim._draft, prepare=lambda stage: "prepared",
        run=lambda draft, prepared: (calls.append(("run", prepared)), outcome)[1],
        controls=sys.modules["warehouse_simulator_route_editor"].controls if "warehouse_simulator_route_editor" in sys.modules
        else None)
    glob = sim._validate_route.__func__.__globals__
    monkeypatch.setitem(glob, "route_editor", fake)
    return api, scene, calls, fake, glob


def test_validating_the_draft_runs_off_the_kit_thread_and_records_the_outcome(simulator, monkeypatch):
    real = sys.modules.get("warehouse_simulator_route_editor")
    outcome = SimpleNamespace(passed=False, issues=[{"code": "holding", "subject": "H1", "message": "x"}], hash="h" * 64)
    api, scene, calls, fake, glob = _route_sim(simulator, monkeypatch, outcome)
    fake.controls = glob["route_editor"].controls if real is None else real.controls
    simulator._validate_route()
    assert simulator._route_job == "validate" and calls == [("run", "prepared")]
    simulator._poll_route()
    assert simulator._route_outcome is outcome and "failed with 1 issue" in simulator._route_message


def test_saving_stores_the_revision_and_its_validation_and_refreshes_the_ledger(simulator, monkeypatch):
    outcome = SimpleNamespace(passed=True, issues=[], hash="h" * 64)
    api, scene, calls, fake, glob = _route_sim(simulator, monkeypatch, outcome)
    api.save_route = lambda network, digest: {"number": 4}
    saved = []
    api.validate_route = lambda number, digest, passed, issues: saved.append((number, digest, passed, issues))
    simulator._route_outcome = outcome
    fake.controls = lambda digest, result, history: SimpleNamespace(save=True, state="Validated")
    simulator._save_route()
    simulator._poll_route()
    assert saved == [(4, "h" * 64, True, [])] and "Saved as revision 4" in simulator._route_message
    assert simulator._station_elapsed == 99.0
    simulator._route_outcome = None
    fake.controls = lambda digest, result, history: SimpleNamespace(save=False, state="Not validated")
    simulator._save_route()  # not allowed: nothing is sent
    assert simulator._route_future is None
