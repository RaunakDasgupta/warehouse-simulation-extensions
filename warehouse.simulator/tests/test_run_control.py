import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def control():
    return load("run_control", "warehouse.simulator/warehouse_simulator/run_control.py")


def run(state, **extra):
    return {"runId": "RUN_1", "state": state, "epoch": 1, "inFlightMissions": [], **extra}


@pytest.mark.parametrize("current, ready, expected", [
    (None, False, "discover"),
    (None, True, "discover initialize"),
    (run("stopped"), True, "discover initialize"),
    (run("ready"), True, "discover start stop reset"),
    (run("running"), True, "discover pause stop reset"),
    (run("paused"), True, "discover start stop reset"),
    (run("recovery_hold"), True, "discover stop reset"),
])
def test_only_allowed_actions_are_enabled(control, current, ready, expected):
    enabled = control.controls(current, ready)
    assert " ".join(name for name in ("discover", "initialize", "start", "pause", "stop", "reset") if getattr(enabled, name)) == expected


def test_start_becomes_resume_when_paused(control):
    assert control.controls(run("ready"), True).start_label == "Start"
    assert control.controls(run("paused"), True).start_label == "Resume"


@pytest.mark.parametrize("current, text, ok", [
    (None, "No run", False),
    (run("ready"), "Run RUN_1 ready (epoch 1)", True),
    (run("running"), "Run RUN_1 running (epoch 1)", True),
    (run("recovery_hold", epoch=3, inFlightMissions=[4, 9]),
     "Run RUN_1 in RecoveryHold (epoch 3): reconcile 2 in-flight missions before motion, or press Reset to close it and Initialize Run again", False),
])
def test_run_chip_reports_the_actual_state(control, current, text, ok):
    chip = control.run_chip(current, None)
    assert (chip.label, chip.ok) == (text, ok)


def test_run_chip_shows_why_the_api_cannot_be_read(control):
    chip = control.run_chip(None, "HTTP 503")
    assert not chip.ok and "HTTP 503" in chip.label


def test_a_button_press_always_leaves_a_message_that_names_the_outcome(control):
    assert "sending" in control.action_notice("initialize", pending=True).label
    failed = control.action_notice("initialize", error="WMS POST /simulation/runs: HTTP 409")
    assert not failed.ok and failed.label == "Initialize Run failed: WMS POST /simulation/runs: HTTP 409"
    empty = control.action_notice("initialize", None)
    assert not empty.ok and "returned no run" in empty.label
    done = control.action_notice("start", run("running"))
    assert done.ok and done.label == "Start done: run RUN_1 is running"
    assert control.action_notice("refresh") is None


def test_discover_and_validate_reports_counts_and_what_is_not_ready(control):
    ok = control.discover_notice(5, 10, [("Scene bindings valid", True)])
    assert ok.ok and ok.label == "Discover & Validate: 5 vehicles, 10 access points; setup ready"
    bad = control.discover_notice(5, 10, [("Scene bindings valid", True), ("Placement markers validated", False)])
    assert not bad.ok and bad.label.endswith("not ready: Placement markers validated")


def test_fingerprints_change_with_either_file(control, tmp_path):
    scene = tmp_path / "scene.usd"
    config = tmp_path / "config"
    config.mkdir()
    for name in control.CONFIG_FILES:
        (config / name).write_text(name)
    scene.write_text("one")
    manifest, scene_hash = control.checkpoint_fingerprints(scene, config)
    assert scene_hash == hashlib.sha256(b"one").hexdigest() and len(manifest) == 64
    assert control.checkpoint_fingerprints(scene, config) == (manifest, scene_hash)
    (config / control.CONFIG_FILES[0]).write_text("changed")
    changed_manifest, unchanged_scene = control.checkpoint_fingerprints(scene, config)
    assert changed_manifest != manifest and unchanged_scene == scene_hash
    scene.write_text("two")
    assert control.checkpoint_fingerprints(scene, config)[1] != scene_hash


def test_missing_file_is_a_clear_error(control, tmp_path):
    with pytest.raises(ValueError, match="scene.usd"):
        control.checkpoint_fingerprints(tmp_path / "scene.usd", tmp_path)


class Recorder:
    def __init__(self):
        self.calls = []

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        return {"state": "ready"}


def test_client_run_calls_use_the_run_routes():
    client = load("wms_client", "warehouse.wms/warehouse_wms/client.py").WmsClient(lambda: "http://api")
    recorder = Recorder()
    client.request = recorder.request
    client.current_run()
    client.create_run("a" * 64, "b" * 64)
    client.run_action("pause")
    assert recorder.calls == [
        ("GET", "/simulation/runs/current", None),
        ("POST", "/simulation/runs", {"manifestSha256": "a" * 64, "sceneSha256": "b" * 64}),
        ("POST", "/simulation/runs/current/pause", None),
    ]
    with pytest.raises(ValueError):
        client.run_action("explode")


def test_route_revision_calls_use_the_route_routes():
    client = load("wms_client_routes", "warehouse.wms/warehouse_wms/client.py").WmsClient(lambda: "http://api")
    seen = []
    client.request = lambda method, path, body=None: seen.append((method, path, body)) or {}
    client.route_history()
    client.active_route()
    client.save_route({"nodes": []}, "a" * 64, "first")
    client.save_route({"nodes": []}, "a" * 64)
    client.validate_route(3, "a" * 64, True, [])
    client.activate_route(3, ["J1"], 1)
    assert seen == [
        ("GET", "/simulation/routes/revisions", None),
        ("GET", "/simulation/routes/active", None),
        ("POST", "/simulation/routes/revisions", {"network": {"nodes": []}, "networkHash": "a" * 64, "note": "first"}),
        ("POST", "/simulation/routes/revisions", {"network": {"nodes": []}, "networkHash": "a" * 64}),
        ("POST", "/simulation/routes/revisions/3/validation", {"networkHash": "a" * 64, "passed": True, "issues": []}),
        ("POST", "/simulation/routes/revisions/3/activate", {"clearance": {"heldResources": ["J1"], "activeJobs": 1}}),
    ]
