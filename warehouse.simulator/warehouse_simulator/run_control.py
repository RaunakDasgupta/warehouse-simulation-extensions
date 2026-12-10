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


def controls(run: dict[str, Any] | None, setup_ready: bool) -> Controls:
    state = run["state"] if run else "stopped"
    open_run = state != "stopped"
    return Controls(
        discover=True,
        initialize=not open_run and setup_ready,
        start=state in ("ready", "paused"),
        pause=state == "running",
        stop=open_run,
        reset=open_run,
        start_label="Resume" if state == "paused" else "Start",
    )


def run_chip(run: dict[str, Any] | None, error: str | None) -> Chip:
    if error:
        return Chip(f"Run state unavailable: {error}", False)
    if not run:
        return Chip("No run", False)
    head = f"Run {run['runId']}"
    if run["state"] == "recovery_hold":
        waiting = len(run.get("inFlightMissions", []))
        noun = "mission" if waiting == 1 else "missions"
        return Chip(f"{head} in RecoveryHold (epoch {run['epoch']}): reconcile {waiting} in-flight {noun} before motion, or press Reset to close it and Initialize Run again", False)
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
