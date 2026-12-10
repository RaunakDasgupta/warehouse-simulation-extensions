import copy
import importlib.util
import sys
from pathlib import Path

import pytest
from pxr import Usd

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "warehouse.fms"))


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def editor():
    for name, filename in (("route_network", "route_network.py"), ("route_generator", "route_generator.py"),
                           ("route_scene", "route_scene.py"), ("route_network_usd", "route_network_usd.py")):
        load(name, f"warehouse.fms/warehouse_fms/{name}.py")
    return load("route_editor_module", "warehouse.simulator/warehouse_simulator/route_editor.py")


@pytest.fixture(scope="module")
def stage():
    scene = Usd.Stage.OpenMasked(str(ROOT / "warehouse.simulator" / "Final_Assembly.usd"),
                                 Usd.StagePopulationMask(["/World/Fleet"]), Usd.Stage.LoadNone)
    scene.ExpandPopulationMask()
    return scene


DRAFT = ROOT / "warehouse.simulator" / "config" / "fleet_routes.usda"


def test_the_authored_draft_loads_with_a_summary_and_a_stable_hash(editor):
    draft = editor.load_draft(DRAFT)
    assert (draft.nodes, draft.edges) == (len(draft.network["nodes"]), len(draft.network["edges"])) and draft.junctions >= 1
    assert len(draft.hash) == 64 and editor.load_draft(DRAFT).hash == draft.hash
    with pytest.raises(ValueError):
        editor.load_draft(DRAFT.with_name("missing.usda"))


def test_the_committed_draft_passes_validation_against_the_scene_and_map(editor, stage):
    draft = editor.load_draft(DRAFT)
    outcome = editor.validate(draft, stage)
    assert outcome.passed and outcome.issues == [] and outcome.hash == draft.hash


def test_an_edit_is_caught_and_the_issues_explain_it(editor, stage):
    draft = editor.load_draft(DRAFT)
    broken = copy.deepcopy(draft.network)
    victim = next(n for n in broken["nodes"] if n["kind"] == "holding")
    victim["kind"] = "via"
    outcome = editor.validate(editor.Draft(broken, editor.hash_of(broken), draft.nodes, draft.edges, draft.junctions), stage)
    assert not outcome.passed and outcome.hash == editor.hash_of(broken) != draft.hash
    assert outcome.issues[0]["code"] == "holding" and victim["id"] in outcome.issues[0]["message"]
    assert editor.issue_lines(outcome.issues, limit=1) == [f"[holding] {victim['id']}: " + outcome.issues[0]["message"]] 


def test_controls_follow_the_validation_and_the_saved_revisions(editor):
    h = "a" * 64
    passed = editor.Outcome(True, [], h)
    failed = editor.Outcome(False, [{"code": "clearance", "subject": "E1", "message": "tight"}], h)
    assert editor.controls(h, None, []) == editor.Controls(validate=True, save=False, state="Not validated since it was loaded or edited")
    assert editor.controls(h, failed, []).save is False and "1 issue" in editor.controls(h, failed, []).state
    assert editor.controls(h, editor.Outcome(True, [], "b" * 64), []).state.startswith("Edited since the last validation")
    ready = editor.controls(h, passed, [])
    assert ready.save is True and ready.state == "Validated: ready to save as a revision"
    saved = [{"number": 3, "status": "draft", "networkHash": h}]
    assert editor.controls(h, passed, saved) == editor.Controls(validate=True, save=False, state="Saved as revision 3 (draft); the FMS console activates it")
    active = [{"number": 2, "status": "active", "networkHash": h}]
    assert editor.controls(h, passed, active).state == "Revision 2 is active"
    retired = [{"number": 1, "status": "retired", "networkHash": h}]
    assert editor.controls(h, passed, retired).save is True  # a retired network can be saved again as a new revision
