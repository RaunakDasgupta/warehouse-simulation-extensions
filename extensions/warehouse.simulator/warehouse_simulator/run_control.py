"""Run-control rules for the Simulator screen. No omni imports, so pytest can exercise them without Kit."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_FILES = ("fleet_missions.usda", "fleet_vehicles.usda")


@dataclass(frozen=True)
class Controls:
    discover: bool
    initialize: bool
    start: bool
    pause: bool
    stop: bool
    reset: bool
    start_label: str


@dataclass(frozen=True)
class Chip:
    label: str
    ok: bool


def controls(run: dict[str, Any] | None, setup_ready: bool, starting: bool = False, held: bool = False, clock: str = "") -> Controls:
    """clock: "lost" when the open run's robots are not set up here (Isaac was started again, or its own Stop put them back), "halted" when
    only Isaac's clock is paused. held: the run was started to test robots, so its orders still wait for a press of the same button."""
    state = run["state"] if run else "stopped"
    open_run = state != "stopped"
    return Controls(
        discover=True,
        initialize=not open_run and setup_ready,
        start=starting or state in ("ready", "paused") or state == "running" and held or bool(clock) or not open_run and setup_ready,
        pause=state == "running",
        stop=open_run,
        reset=open_run,
        start_label="Cancel start" if starting else "Start simulation" if clock == "lost" else "Resume" if state == "paused" or clock == "halted" else "Start orders" if state == "running" and held else "Start simulation",
    )


def run_chip(run: dict[str, Any] | None, error: str | None, clock: str = "") -> Chip:
    if error:
        return Chip(f"Run state unavailable: {error}", False)
    if not run:
        return Chip("No run", False)
    head = f"Run {run['runId']}"
    if clock == "lost":
        return Chip(f"{head} is still open from before: press Start simulation", False)
    if clock == "halted":
        return Chip(f"{head}: Isaac's own clock is paused, press Resume", False)
    if run["state"] == "recovery_hold":
        waiting = len(run.get("inFlightMissions", []))
        noun = "mission" if waiting == 1 else "missions"
        return Chip(f"{head} in RecoveryHold (epoch {run['epoch']}): reconcile {waiting} in-flight {noun} before motion, or press Stop to close it, then Start simulation", False)
    return Chip(f"{head} {run['state']} (epoch {run['epoch']})", True)


ACTION_VERBS = {"initialize": "Initialize Run", "start": "Start", "pause": "Pause", "stop": "Stop", "reset": "Reset"}


def action_notice(action: str, run: dict[str, Any] | None = None, error: str | None = None, pending: bool = False) -> Chip | None:
    """What the operator sees after pressing a run button. It stays until the next press: the background refresh must not wipe an error."""
    verb = ACTION_VERBS.get(action)
    if verb is None:
        return None
    if pending:
        return Chip(f"{verb}: sending to the storefront...", True)
    if error:
        return Chip(f"{verb} failed: {error}", False)
    if action == "initialize" and not run:
        return Chip(f"{verb} failed: the storefront returned no run", False)
    if run:
        return Chip(f"{verb} done: run {run['runId']} is {run['state']}", True)
    return Chip(f"{verb} done", True)


def discover_notice(vehicles: int, ports: int, checks: list[tuple[str, bool]]) -> Chip:
    """Result of Discover & Validate: counts and the first failing check, so a press is never silent."""
    failing = [name for name, ok in checks if not ok]
    head = f"Discover & Validate: {vehicles} vehicles, {ports} access points"
    if failing:
        return Chip(f"{head}; not ready: {', '.join(failing)}", False)
    return Chip(f"{head}; setup ready", True)


@dataclass(frozen=True)
class Step:
    name: str  # what Start does next: an action, "wait", "done", or "stop" when only the operator can go on
    text: str = ""


def providers_error(missing) -> str | None:
    """Why no run can start: an extension that stopped, or failed while starting."""
    return "extension not running: " + ", ".join(f"warehouse.{name.lower()}" for name in missing) if missing else None


def next_step(run, *, error, setup_ready, synced, active, saved, has_draft, passed, activation, stopped, clock="", loading="") -> Step:
    """What still stands between this state and a running simulation (deck slides 74-86: author, validate, save, activate). The Simulator
    carries the steps out one by one after a single press of Start. active / saved: the active revision's number and that of a saved,
    validated one; passed: the draft's validation (None: not validated); stopped: the timeline is stopped. The switch to the graph is
    requested before the fleet starts, so that no robot sets off on the lanes before; it completes once its gates have read where the
    vehicles really stand."""
    state = run["state"] if run else "stopped"
    if error:
        return Step("stop", error)
    if state == "recovery_hold":
        return Step("stop", run_chip(run, None).label)
    if not setup_ready:
        return Step("stop", "the scene has no vehicles or access points (Setup > Assets & points > Open prepared scene)")
    if not synced:
        return Step("wait", "reading the warehouse ledger")
    if clock == "lost":
        return Step("close", f"closing run {run['runId']}, which an earlier session left open")
    if clock == "halted":
        return Step("play", "letting Isaac's clock run again")
    if active is None and saved is None:
        if not has_draft:
            return Step("load", "loading the authored lanes")
        if passed is None:
            return Step("validate", "validating the lanes")
        if not passed:
            return Step("stop", "the lanes did not pass validation: fix them in Setup > Routes")
        return Step("save", "saving the lanes")
    if loading and state in ("stopped", "ready"):
        return Step("wait", f"waiting for the 3D models of {loading} to load (they come from the internet)")
    if state == "stopped":
        return Step("initialize", "initializing the run")
    if state == "ready" and not stopped:
        return Step("rewind", "stopping the timeline of the previous run")
    if active is None and (activation is None or activation["number"] != saved):  # one for older lanes gives way to these
        return Step("activate", f"activating route graph r{saved}")
    if state in ("ready", "paused"):
        return Step("start", "starting the fleet")
    if active is not None:
        return Step("done", f"running on route graph r{active}")
    if activation.get("state") == "active":
        return Step("done", f"running on route graph r{activation['number']}")
    area, vehicle = activation.get("waiting") or (None, None)
    return Step("wait", f"route graph r{activation['number']} waits for {area}" + (f": {vehicle} is there" if vehicle else "") if area
                else f"route graph r{activation['number']}: checking clearance")


def guide(run, *, error, starting, problem, held, clock="", holdup=None) -> tuple[str, str, bool]:
    """Setup > Overview: (title, what is going on and what to press, fine), in plain words. starting: the step of a start under way;
    problem: the message of a button press that failed; holdup: (why no robot drives, whether that is normal), from the FMS."""
    state = run["state"] if run else "stopped"
    if starting:
        return "Starting", f"Now {starting}. The other steps follow by themselves.", True
    if error:
        return "Cannot start yet", f"{error}. Check that the shop and its database are running, then press Start simulation.", False
    if problem:
        return "Needs your attention", problem, False
    if state == "recovery_hold":
        return "Stopped to be safe", run_chip(run, None).label, False
    if clock:
        return ("The robots stand still", f"{run_chip(run, None, clock).label}." if clock == "halted" else
                f"Run {run['runId']} is still open, but Isaac was stopped or started again since, so its robots are back at their places. "
                "Press Start simulation: it closes that run and starts a new one. The open orders go on.", False)
    if state == "paused":
        return "Paused", "Everything stands still. Press Resume to go on.", True
    if state == "running" and holdup:
        return ("Running, nobody drives yet" if holdup[1] else "Needs your attention"), holdup[0].rstrip(".") + ("" if holdup[0].endswith("?") else "."), holdup[1]
    if state == "running" and held:
        return "Running: robot tests only", "No orders are served. Test the robots below, or press Start orders to serve the shop's orders.", True
    if state == "running":
        return "Running", "The robots serve the shop's orders by themselves. The table below shows what each one is doing.", True
    return "Ready", ("Press Start simulation. It checks the lanes, sets up the robots and serves the shop's orders. "
                     "To see one type of robot move first, use a Test button."), True


def checklist(run, *, error, vehicles: int, ports: int, setup_ready: bool, active) -> list[tuple[str, bool]]:
    """Setup > Overview: what Start needs, and what it still has to do itself."""
    state = run["state"] if run else "stopped"
    return [("Warehouse ledger and shop connected" if not error else str(error), not error),
            (f"Scene: {vehicles} vehicles, {ports} access points", setup_ready),
            (f"Route graph r{active} active" if active is not None else "No active route graph: Start sets up the authored lanes", active is not None),
            (f"Run {state}" if state != "stopped" else "No run: Start opens one", state == "running")]


def sheet_problem(name: str, result: dict[str, Any]) -> str | None:
    """Why the chosen inventory sheet keeps the run from being initialized (arch slides 88, 107), or None."""
    issues = result.get("issues") or []
    if not result.get("fatal") and not issues:
        return None
    what = result.get("fatal") or f"{len(issues)} problem row{'s' if len(issues) > 1 else ''}, first row {issues[0]['line']}: {issues[0]['message']}"
    return f"Inventory sheet {name}: {what}. Correct it, or clear its path under WMS > Inventory to start without a sheet"


def _sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as error:
        raise ValueError(f"Cannot fingerprint {path.name}: {error}") from error


def checkpoint_fingerprints(scene: Path, config_dir: Path) -> tuple[str, str]:
    """(manifest, scene) SHA-256 values a run is bound to; a restarted run must present the same pair."""
    scene_hash = _sha256(scene)
    parts = [f"{scene.name}:{scene_hash}", *(f"{name}:{_sha256(config_dir / name)}" for name in CONFIG_FILES)]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest(), scene_hash
