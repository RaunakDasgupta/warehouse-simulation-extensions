"""Per-vehicle Nav2 stack bookkeeping and its Vehicles-window entry points, without ROS or a running Kit."""

import importlib
import importlib.util
import queue
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from pxr import Sdf, Usd

import test_extension

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "maps" / "map-20261202-112654-808738" / "map.yaml"


def stacks_module():
    package = types.ModuleType("fleet_stacks_pkg")
    package.__path__ = [str(ROOT / "forklift_nav2")]
    sys.modules["fleet_stacks_pkg"] = package
    return importlib.import_module("fleet_stacks_pkg.fleet_stacks")


module = stacks_module()


def load_launch():
    path = Path(module.SCRIPT)
    loaded = importlib.util.spec_from_file_location("fleet_nav2_launch_under_test", path)
    launch = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(launch)
    return launch


def fleet(map_path=MAP, radii=None):
    stage = Usd.Stage.CreateInMemory()
    fleet_prim = stage.DefinePrim("/World/Fleet", "Xform")
    if map_path is not None:
        fleet_prim.CreateAttribute("warehouse:map", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(str(map_path), str(map_path)))
    for name in ("AGV_01", "AMR_01", "AMR_03"):
        record = stage.DefinePrim(f"/World/Fleet/Vehicles/{name}", "Xform")
        if radii and name in radii:
            record.CreateAttribute("warehouse:loadedRadius", Sdf.ValueTypeNames.Double).Set(radii[name])
    return stage


class FakeProcess:
    def __init__(self):
        self.events = queue.Queue()
        self.closed = False

    def close(self):
        self.closed = True


class Spawner:
    def __init__(self, refuse=()):
        self.calls, self.processes, self.refuse = [], {}, set(refuse)

    def __call__(self, script, arguments):
        vehicle = arguments[arguments.index("--vehicle") + 1]
        self.calls.append((script, arguments))
        if vehicle in self.refuse:
            raise ValueError("pixi missing")
        self.processes[vehicle] = FakeProcess()
        return self.processes[vehicle]


def spec(vehicle):
    return {"vehicle": vehicle, "namespace": vehicle.lower(), "map": str(MAP), "radius": 1.0, "role": "carton"}


def test_spec_reads_map_namespace_and_radius_with_role_fallback():
    stage = fleet(radii={"AMR_01": 0.9})
    assert module.spec_for(stage, "AMR_01") == {
        "vehicle": "AMR_01", "namespace": "amr_01", "map": str(MAP), "radius": 0.9, "role": "carton", "turning_radius": 0.5, "reverse": True,
        "drive": "diff"}
    assert module.spec_for(stage, "AGV_01")["turning_radius"] == 2.0
    assert module.spec_for(stage, "AGV_01")["reverse"] is True and module.spec_for(stage, "AGV_01")["drive"] == "ackermann"
    assert module.spec_for(stage, "AGV_01")["radius"] == 1.94
    assert module.spec_for(stage, "AMR_03")["radius"] == 1.4
    assert module.spec_for(fleet(radii={"AMR_01": 0.0}), "AMR_01")["radius"] == 0.8


@pytest.mark.parametrize("stage,vehicle,message", [
    (fleet(), "AMR_02", "no record"),
    (fleet(map_path=None), "AMR_01", "warehouse:map"),
    (fleet(map_path=ROOT / "maps" / "missing.yaml"), "AMR_01", "does not exist"),
])
def test_spec_refuses_missing_inputs(stage, vehicle, message):
    with pytest.raises(ValueError, match=message):
        module.spec_for(stage, vehicle)


def test_stacks_plan_on_the_coarse_map_when_given_one():
    spawn = Spawner()
    module.FleetStacks(spawn, coarsen=lambda path: path + ".coarse", stagger=0).start(
        [{**spec("AMR_01"), "turning_radius": 0.5}, {**spec("AGV_01"), "turning_radius": 2.0, "reverse": False}])
    arguments = spawn.calls[0][1]
    assert arguments[arguments.index("--map") + 1] == str(MAP) + ".coarse"
    assert arguments[-2:] == ["--turning-radius", "0.5"]
    assert spawn.calls[1][1][-3:] == ["--turning-radius", "2.0", "--no-reverse"]


def test_drive_type_reaches_the_stack():
    spawn = Spawner()
    module.FleetStacks(spawn, stagger=0).start([{**spec("AMR_01"), "drive": "diff"}, {**spec("AGV_01"), "drive": "ackermann"}])
    assert spawn.calls[0][1][-2:] == ["--drive", "diff"] and spawn.calls[1][1][-2:] == ["--drive", "ackermann"]


def test_cruise_speed_reaches_the_stack_and_its_controller():
    spawn = Spawner()
    module.FleetStacks(spawn, stagger=0).start([{**spec("AMR_01"), "turning_radius": 0.5, "speed": 2.0}])
    assert spawn.calls[0][1][-2:] == ["--speed", "2.0"]
    launch = load_launch()
    rewrites = launch.parameter_rewrites("amr_01", MAP, 0.8, "bt.xml", 0.5, speed=2.0)
    follow = "controller_server.ros__parameters.FollowPath."
    assert rewrites[follow + "desired_linear_vel"] == "2.0"
    assert rewrites[follow + "regulated_linear_scaling_min_radius"] == "1.25"
    assert rewrites[follow + "approach_velocity_scaling_dist"] == "5.0"  # 2 m/s braking at 0.8 m/s2
    assert rewrites[follow + "use_fixed_curvature_lookahead"] == "false"
    assert 2.0 * float(rewrites[follow + "lookahead_time"]) > 1.4  # at cruise speed it looks further ahead than the wheelbase
    assert launch.parameter_rewrites("agv_01", MAP, 1.94, "bt.xml", 2.0)[follow + "desired_linear_vel"] == "1.5"


def test_global_costmap_takes_the_planning_map_resolution(tmp_path):
    """Smac sizes its turning radius in cells at configure time, before the map arrives; it must already know the map's resolution."""
    coarse = tmp_path / "map.yaml"
    coarse.write_text("image: map.pgm\nresolution: 0.15\norigin: [0, 0, 0]\n")
    rewrites = load_launch().parameter_rewrites("agv_01", coarse, 1.94, "bt.xml", 2.0)
    assert rewrites["global_costmap.global_costmap.ros__parameters.resolution"] == "0.15"


def test_differential_drive_stacks_use_mppi_with_reverse_and_a_2d_planner():
    launch = load_launch()
    rewrites = launch.parameter_rewrites("amr_01", MAP, 0.8, "bt.xml", 0.5, speed=2.0, drive="diff")
    follow = "controller_server.ros__parameters.FollowPath."
    assert rewrites[follow + "vx_max"] == "2.0" and float(rewrites[follow + "vx_min"]) < 0
    assert follow + "desired_linear_vel" not in rewrites and "planner_server.ros__parameters.GridBased.minimum_turning_radius" not in rewrites
    import yaml
    data = yaml.safe_load(Path(launch.fleet_source(ROOT / "config" / "nav2.yaml", "diff")).read_text())
    assert data["controller_server"]["ros__parameters"]["FollowPath"]["motion_model"] == "DiffDrive"
    assert data["planner_server"]["ros__parameters"]["GridBased"]["plugin"] == "nav2_smac_planner::SmacPlanner2D"


def test_stacks_are_launched_one_stagger_apart():
    now = [0.0]
    spawn = Spawner()
    stacks = module.FleetStacks(spawn, clock=lambda: now[0], stagger=6.0)
    stacks.start([spec("AGV_01"), spec("AMR_01"), spec("AMR_03")])
    assert sorted(spawn.processes) == ["agv_01"]
    assert set(stacks.snapshot().values()) == {"starting"} and len(stacks.snapshot()) == 3
    now[0] = 5.9
    stacks.poll()
    assert sorted(spawn.processes) == ["agv_01"]
    now[0] = 6.0
    stacks.poll()
    assert sorted(spawn.processes) == ["agv_01", "amr_01"]
    now[0] = 12.0
    stacks.poll()
    assert sorted(spawn.processes) == ["agv_01", "amr_01", "amr_03"]
    stacks.stop()
    assert stacks.snapshot() == {}


def test_a_stack_that_never_becomes_active_is_restarted_then_failed():
    now = [0.0]
    spawn = Spawner()
    stacks = module.FleetStacks(spawn, clock=lambda: now[0], stagger=0)
    stacks.start([spec("AGV_01"), spec("AMR_01")])
    spawn.processes["amr_01"].events.put({"event": "active"})
    first = spawn.processes["agv_01"]
    now[0] = module.START_TIMEOUT_SECONDS - 1
    stacks.poll()
    assert len(spawn.calls) == 2 and not first.closed and stacks.snapshot()["AMR_01"] == "running"
    for restart in range(module.MAX_RESTARTS):
        now[0] += module.START_TIMEOUT_SECONDS + 1
        stacks.poll()
        assert len(spawn.calls) == 3 + restart and stacks.snapshot()["AGV_01"] == "starting"
    assert first.closed
    now[0] += module.START_TIMEOUT_SECONDS + 1
    stacks.poll()
    assert stacks.snapshot()["AGV_01"].startswith("failed: Nav2 was not active") and stacks.snapshot()["AMR_01"] == "running"


def test_coarse_map_keeps_every_obstacle_and_the_origin(tmp_path):
    import numpy as np
    import yaml
    from PIL import Image

    coarse = importlib.import_module("fleet_stacks_pkg.coarse_map")
    pixels = np.full((10, 7), 254, dtype=np.uint8)  # neither side is a multiple of 3
    pixels[4, 4] = 0
    pixels[0:3, 0:3] = 205
    Image.fromarray(pixels).save(tmp_path / "m.png")
    (tmp_path / "m.yaml").write_text("image: m.png\nresolution: 0.05\norigin: [1.0, 2.0, 0.0]\nnegate: 0\n", encoding="utf-8")
    result = coarse.coarse_map(tmp_path / "m.yaml", folder=tmp_path / "out")
    meta = yaml.safe_load(Path(result).read_text(encoding="utf-8"))
    cells = np.array(Image.open(Path(result).parent / meta["image"]))
    assert meta["resolution"] == pytest.approx(0.15)
    assert meta["origin"][0] == 1.0 and meta["origin"][1] == pytest.approx(2.0 - 2 * 0.05)  # 2 rows of padding were added at the bottom
    assert cells.shape == (4, 3)
    assert cells[1, 1] == 0 and cells[0, 0] == 205 and cells[0, 1] == 254
    assert coarse.coarse_map(tmp_path / "m.yaml", folder=tmp_path / "out") == result


def test_stacks_follow_active_events_and_stop_closes_everything():
    spawn = Spawner()
    stacks = module.FleetStacks(spawn, stagger=0)
    stacks.start([spec("AMR_01"), spec("AGV_01")])
    assert stacks.snapshot(["AMR_01", "AGV_01", "AMR_02"]) == {"AMR_01": "starting", "AGV_01": "starting", "AMR_02": "stopped"}
    script, arguments = spawn.calls[0]
    assert script.endswith("fleet_nav2_launch.py")
    assert arguments == ["--vehicle", "amr_01", "--map", str(MAP), "--radius", "1.0"]
    spawn.processes["amr_01"].events.put({"event": "log", "message": "hello"})
    spawn.processes["amr_01"].events.put({"event": "preflight_ok"})
    stacks.poll()
    assert stacks.snapshot()["AMR_01"] == "starting" and stacks.recent_logs("AMR_01") == ["hello"]
    spawn.processes["amr_01"].events.put({"event": "active"})
    stacks.poll()
    assert stacks.snapshot()["AMR_01"] == "running"
    assert stacks.snapshot()["AGV_01"] == "starting"
    stacks.start([spec("AMR_01")])
    assert len(spawn.calls) == 2
    stacks.stop()
    assert all(p.closed for p in spawn.processes.values())
    assert stacks.snapshot(["AMR_01"]) == {"AMR_01": "stopped"}


def test_one_vehicles_failure_does_not_block_the_others():
    spawn = Spawner(refuse={"agv_01"})
    stacks = module.FleetStacks(spawn, stagger=0)
    stacks.start([spec("AGV_01"), spec("AMR_01"), spec("AMR_03")])
    assert stacks.snapshot()["AGV_01"] == "failed: pixi missing"
    spawn.processes["amr_01"].events.put({"event": "startup_failed", "message": "Another Nav2 stack is already present"})
    spawn.processes["amr_03"].events.put({"event": "active"})
    stacks.poll()
    spawn.processes["amr_03"].events.put({"event": "exit", "code": 3})
    stacks.poll()
    assert stacks.snapshot() == {
        "AGV_01": "failed: pixi missing",
        "AMR_01": "failed: Another Nav2 stack is already present",
        "AMR_03": "failed: Nav2 exited unexpectedly (code 3)",
    }
    assert spawn.processes["amr_01"].closed and spawn.processes["amr_03"].closed
    spawn.refuse.clear()
    stacks.start([spec("AGV_01")])
    assert stacks.snapshot()["AGV_01"] == "starting"


class VehicleEntryPointTests(unittest.TestCase):
    setUp = test_extension.ExtensionTests.setUp
    fleet_stage = test_extension.ExtensionTests.fleet_stage

    def use_fleet(self, map_path=MAP):
        stage = self.fleet_stage()
        stage.GetPrimAtPath("/World/Fleet").CreateAttribute("warehouse:map", Sdf.ValueTypeNames.Asset).Set(
            Sdf.AssetPath(str(map_path), str(map_path)))
        self.spawn = Spawner()
        self.ext._fleet_stacks._spawn = self.spawn
        self.ext._fleet_stacks._stagger = 0
        return stage

    def test_start_poll_and_stop_drive_one_stack_per_vehicle(self):
        self.use_fleet()
        self.assertIn("AGV_01", self.ext.start_stacks())
        self.assertEqual(sorted(self.spawn.processes), ["agv_01", "agv_02", "amr_01", "amr_02", "amr_03"])
        self.spawn.processes["agv_02"].events.put({"event": "active"})
        self.ext._update(None)
        status = self.ext.stack_status()
        self.assertEqual(status["AGV_02"], "running")
        self.assertEqual(status["AMR_01"], "starting")
        self.ext.stop_stacks()
        self.assertTrue(all(p.closed for p in self.spawn.processes.values()))
        self.assertEqual(set(self.ext.stack_status().values()), {"stopped"})

    def test_missing_map_is_reported_per_vehicle_and_starts_nothing(self):
        self.use_fleet(ROOT / "maps" / "missing.yaml")
        self.ext.start_stacks()
        self.assertEqual(self.spawn.calls, [])
        self.assertIn("does not exist", self.ext.stack_status()["AMR_01"])

    def test_leaving_the_fleet_scene_stops_stacks(self):
        stage = self.use_fleet()
        self.ext.start_stacks()
        stage.RemovePrim("/World/Fleet/Missions")
        with patch.object(self.fixture.module.ForkliftExtension, "_update"):
            self.ext._update(None)
        self.assertTrue(all(p.closed for p in self.spawn.processes.values()))

    def test_commission_all_refuses_on_a_running_timeline(self):
        stage = self.fleet_stage()
        self.ext._timeline.is_stopped.return_value = False
        with patch("nav2_ui.fleet_panel._commission") as commission:
            with self.assertRaisesRegex(ValueError, "Stop the timeline"):
                self.ext.commission_all()
        commission.assert_not_called()
        self.assertFalse(self.ext._fleet_panel.approved)
        self.assertIsNone(self.ext._fleet_panel.handle)

    def test_commission_all_installs_controls_for_every_eligible_vehicle(self):
        stage = self.fleet_stage()

        def install(stage, ids):
            for name in ids:
                path = f"/World/Fleet/Vehicles/{name}/" + ("Control" if name.startswith("AGV") else "Robot/differential_drive")
                stage.DefinePrim(path, "OmniGraph")
                if name.startswith("AMR"):
                    variants = stage.GetPrimAtPath(f"/World/Fleet/Vehicles/{name}/Robot").GetVariantSets().AddVariantSet("ROS")
                    variants.AddVariant("Enabled")
                    variants.SetVariantSelection("Enabled")
            return Mock()
        with patch("nav2_ui.fleet_panel._commission", side_effect=install) as commission:
            message = self.ext.commission_all()
        commission.assert_called_once_with(stage, ("AGV_01", "AGV_02", "AMR_01"))
        self.assertIn("AGV_01, AGV_02, AMR_01", message)

    def test_commission_all_reports_when_nothing_is_eligible(self):
        stage = self.fleet_stage()
        for record in stage.GetPrimAtPath("/World/Fleet/Vehicles").GetChildren():
            record.GetAttribute("warehouse:dispatchReady").Set(False)
        with patch("nav2_ui.fleet_panel._commission") as commission:
            self.assertIn("No vehicle is eligible", self.ext.commission_all())
        commission.assert_not_called()


def test_stack_lines_and_failures_reach_the_logs_tab():
    reported = []
    spawn = Spawner(refuse={"amr_02"})
    stacks = module.FleetStacks(spawn, stagger=0, report=lambda source, text, level=None: reported.append((source, text, level)))
    stacks.start([spec("AMR_01"), spec("AMR_02")])
    stacks.poll()
    spawn.processes["amr_01"].events.put({"event": "log", "message": "Waiting for service map_server/get_state..."})
    spawn.processes["amr_01"].events.put({"event": "exit", "code": 1})
    stacks.poll()
    assert ("AMR_02 Nav2", "Nav2 stack failed: pixi missing", "error") in reported
    assert ("AMR_01 Nav2", "Waiting for service map_server/get_state...", None) in reported
    assert ("AMR_01 Nav2", "Nav2 stack failed: Nav2 exited unexpectedly (code 1)", "error") in reported
    assert stacks.snapshot()["AMR_01"] == "failed: Nav2 exited unexpectedly (code 1)"


def test_a_broken_reporter_never_breaks_the_stacks():
    def broken(*args):
        raise RuntimeError("view gone")

    spawn = Spawner()
    stacks = module.FleetStacks(spawn, stagger=0, report=broken)
    stacks.start([spec("AMR_01")])
    stacks.poll()
    spawn.processes["amr_01"].events.put({"event": "log", "message": "[ERROR] x"})
    spawn.processes["amr_01"].events.put({"event": "active"})
    stacks.poll()
    assert stacks.snapshot()["AMR_01"] == "running"
