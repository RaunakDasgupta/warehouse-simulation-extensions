"""Loading, validating and saving the route network draft. Pure logic, so pytest can run it without Kit."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DRAFT_FILE = "fleet_routes.usda"


def _modules():
    try:  # inside Kit the FMS package is importable
        from warehouse_fms import route_generator, route_network, route_network_usd, route_scene
    except ImportError:  # tests register the same modules under plain names
        import route_generator, route_network, route_network_usd, route_scene  # noqa: E401
    return route_generator, route_network, route_network_usd, route_scene


@dataclass(frozen=True)
class Draft:
    network: dict
    hash: str
    nodes: int
    edges: int
    junctions: int


@dataclass(frozen=True)
class Outcome:
    passed: bool
    issues: list
    hash: str  # the network this result is for; an edit changes the hash and makes the result stale


@dataclass(frozen=True)
class Controls:
    validate: bool
    save: bool
    state: str


def hash_of(network: dict) -> str:
    """The same canonical hash the storefront stores for a revision."""
    _, rn, _, _ = _modules()
    return rn.Network.from_dict(network).hash()


def draft_of(network: dict) -> Draft:
    """A candidate network (the authored layer, a saved revision, or one edited in Setup > Routes) with its canonical hash."""
    _, rn, _, _ = _modules()
    network = rn.Network.from_dict(network).to_dict()
    return Draft(network, hash_of(network), len(network["nodes"]), len(network["edges"]),
                 sum(1 for n in network["nodes"] if n["kind"] == "junction"))


def load_draft(path) -> Draft:
    _, _, usd, _ = _modules()
    path = Path(path)
    if not path.exists():
        raise ValueError(f"No route network draft at {path}")
    return draft_of(usd.read_usda(path))


@lru_cache(maxsize=2)
def _grid(map_path: str):
    gen, _, _, _ = _modules()
    return gen.Grid.from_map(map_path, 5)


@dataclass(frozen=True)
class Prepared:
    spec: object
    map_path: str


def prepare(stage) -> Prepared:
    """Kit thread: read the scene's docking poses and journeys. The map is loaded later, off the Kit thread."""
    _, _, _, scene = _modules()
    asset = stage.GetPrimAtPath("/World/Fleet").GetAttribute("warehouse:map").Get()
    if not asset or not asset.resolvedPath:
        raise ValueError("The fleet occupancy map is missing or unresolved")
    return Prepared(scene.scene_spec(stage), str(asset.resolvedPath))


def run(draft: Draft, prepared: Prepared) -> Outcome:
    """Worker thread: check the draft against the prepared scene data and the real occupancy map."""
    gen, rn, _, _ = _modules()
    prepared.spec.clearance = gen.Clearance(_grid(prepared.map_path))
    issues = [{"code": i.code, "subject": i.subject, "message": i.message}
              for i in rn.validate(rn.Network.from_dict(draft.network), prepared.spec)]
    return Outcome(not issues, issues, draft.hash)


def validate(draft: Draft, stage) -> Outcome:
    return run(draft, prepare(stage))


def issue_lines(issues, limit: int = 6) -> list:
    lines = [f"[{i['code']}] {i['subject']}: {i['message']}" for i in issues[:limit]]
    if len(issues) > limit:
        lines.append(f"… and {len(issues) - limit} more")
    return lines


def controls(draft_hash: str, outcome: Outcome | None, history) -> Controls:
    """What the operator may do with the draft right now, and why."""
    if outcome is None:
        return Controls(True, False, "Not validated since it was loaded or edited")
    if outcome.hash != draft_hash:
        return Controls(True, False, "Edited since the last validation: validate again")
    if not outcome.passed:
        count = len(outcome.issues)
        return Controls(True, False, f"Validation failed with {count} issue{'s' if count != 1 else ''}: fix them and validate again")
    same = [r for r in history or [] if r.get("networkHash") == draft_hash and r.get("status") != "retired"]
    if same:
        revision = same[0]
        if revision["status"] == "active":
            return Controls(True, False, f"Revision {revision['number']} is active")
        return Controls(True, False, f"Saved as revision {revision['number']}: request activation when the affected area can clear")
    return Controls(True, True, "Validated: ready to save as a revision")
