"""Simulation commissioning: sets the fleet commissioning flags in the SESSION layer so the scene file is never changed.

`apply` is the automatic pass (loaded radii are geometric estimates, not measurements) and `set_vehicle` / `set_port` are the
manual choices. Every prim written carries `warehouse:commissionSource` ('simulation' or 'manual') so `clear` only undoes what
this module did. pxr only, no Kit, so pytest can run it.
"""
from __future__ import annotations

import math

from pxr import Sdf, Usd

FLEET = "/World/Fleet"
ESTIMATES = {"pallet": 1.94, "carton": 0.8, "trolley": 1.4}  # loaded radius in metres; the scene's port clearances (about 2.0 m at forklift ports) were laid out for these
PROVENANCE = "estimate"
SOURCE_AUTO, SOURCE_MANUAL = "simulation", "manual"
MAX_RADIUS = 10.0
_TYPES = Sdf.ValueTypeNames


def _children(stage, group):
    prim = stage.GetPrimAtPath(f"{FLEET}/{group}")
    return list(prim.GetChildren()) if prim else []


def _get(prim, name):
    attr = prim.GetAttribute("warehouse:" + name)
    return attr.Get() if attr else None


def _targets(prim, name):
    rel = prim.GetRelationship("warehouse:" + name)
    return list(rel.GetTargets()) if rel else []


def _marker(stage, port):
    targets = _targets(port, "placementXform")
    marker = stage.GetPrimAtPath(targets[0]) if len(targets) == 1 else None
    return marker if marker else None


def _write(prim, name, type_name, value) -> bool:
    """Author into the current edit target (the session layer). Returns whether the composed value changed."""
    attr = prim.GetAttribute("warehouse:" + name)
    if not attr:
        attr = prim.CreateAttribute("warehouse:" + name, type_name, custom=True)
    changed = attr.Get() != value
    attr.Set(value)
    return changed


def _valid_radius(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 < value < MAX_RADIUS


def _vehicle_problem(prim):
    role = _get(prim, "role")
    if role not in ESTIMATES:
        return f"role {role!r} is not one of {', '.join(ESTIMATES)}"
    if len(_targets(prim, "robot")) != 1:
        return "warehouse:robot must have exactly one target"
    authored = _get(prim, "loadedRadius")
    if authored is not None and not _valid_radius(authored):
        return f"authored loadedRadius {authored!r} is not a number between 0 and {MAX_RADIUS:g} m"
    return None


def _port_problem(stage, prim):
    if not _get(prim, "portRole"):
        return "no warehouse:portRole"
    if _marker(stage, prim) is None:
        return "its placement marker does not exist"
    return None


def _scan(stage):
    vehicles, skipped = {}, []
    for prim in _children(stage, "Vehicles"):
        problem = _vehicle_problem(prim)
        if problem:
            skipped.append(f"Skipped vehicle {prim.GetName()}: {problem}")
            continue
        authored = _get(prim, "loadedRadius")
        vehicles[prim.GetName()] = float(authored if authored is not None else ESTIMATES[_get(prim, "role")])
    ports, placements = [], []
    for prim in _children(stage, "Ports"):
        problem = _port_problem(stage, prim)
        if problem:
            skipped.append(f"Skipped port {prim.GetName()}: {problem}")
            continue
        ports.append(prim.GetName())
        name = _marker(stage, prim).GetName()
        if name not in placements:
            placements.append(name)
    return {"vehicles": vehicles, "ports": ports, "placements": placements}, skipped


def plan(stage) -> dict:
    """What `apply` would commission: {'vehicles': {id: radius}, 'ports': [names], 'placements': [marker names]}."""
    return _scan(stage)[0]


def _set_flag(prim, flag, value, source):
    changed = _write(prim, flag, _TYPES.Bool, value)
    return _write(prim, "commissionSource", _TYPES.String, source) or changed


def apply(stage, plan=None) -> list[str]:
    """The automatic pass. Idempotent. A plan passed in is limited to what the scene currently allows."""
    current, lines = _scan(stage)
    wanted = current if plan is None else plan
    lines = lines if plan is None else []
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for name, radius in wanted.get("vehicles", {}).items():
            prim = stage.GetPrimAtPath(f"{FLEET}/Vehicles/{name}")
            if name not in current["vehicles"] or not prim:
                lines.append(f"Skipped vehicle {name}: not eligible in this scene")
            elif not _valid_radius(radius):
                lines.append(f"Skipped vehicle {name}: radius {radius!r} is not a number between 0 and {MAX_RADIUS:g} m")
            else:
                changed = _set_flag(prim, "dispatchReady", True, SOURCE_AUTO)
                changed = _write(prim, "loadedRadius", _TYPES.Double, float(radius)) or changed
                lines.append(f"Vehicle {name}: dispatchReady=True, loadedRadius={radius:g} m ({PROVENANCE})" + ("" if changed else " [unchanged]"))
        for name in wanted.get("ports", []):
            prim = stage.GetPrimAtPath(f"{FLEET}/Ports/{name}")
            if name not in current["ports"] or not prim:
                lines.append(f"Skipped port {name}: not eligible in this scene")
                continue
            changed = _set_flag(prim, "dockingValidated", True, SOURCE_AUTO)
            lines.append(f"Port {name}: dockingValidated=True" + ("" if changed else " [unchanged]"))
        for name in wanted.get("placements", []):
            prim = stage.GetPrimAtPath(f"{FLEET}/Placements/{name}")
            if name not in current["placements"] or not prim:
                lines.append(f"Skipped placement {name}: not eligible in this scene")
                continue
            changed = _set_flag(prim, "placementValidated", True, SOURCE_AUTO)
            lines.append(f"Placement {name}: placementValidated=True" + ("" if changed else " [unchanged]"))
    return lines


def clear(stage) -> list[str]:
    """Undo what this module wrote, on prims whose commissionSource is set (the scene's own authored values come back through)."""
    lines = []
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for group, flag, label in (("Vehicles", "dispatchReady", "Vehicle"), ("Ports", "dockingValidated", "Port"),
                                   ("Placements", "placementValidated", "Placement")):
            for prim in _children(stage, group):
                source = _get(prim, "commissionSource")
                if not source:
                    continue
                _write(prim, flag, _TYPES.Bool, False)
                radius = prim.GetAttribute("warehouse:loadedRadius")
                if group == "Vehicles" and radius:
                    radius.Clear()
                prim.GetAttribute("warehouse:commissionSource").Clear()
                lines.append(f"{label} {prim.GetName()}: {flag}=False (was set by {source})")
    return lines or ["Nothing to clear: no prim carries a commissioning source."]


def set_vehicle(stage, name, ready: bool, radius: float | None = None) -> list[str]:
    """Manual choice for one vehicle. Marking it ready needs a loaded radius: the one given, else the authored one, else the estimate."""
    prim = stage.GetPrimAtPath(f"{FLEET}/Vehicles/{name}")
    if not prim:
        raise ValueError(f"Unknown vehicle {name!r}")
    if not isinstance(ready, bool):
        raise ValueError("ready must be True or False")
    if radius is not None and not _valid_radius(radius):
        raise ValueError(f"Loaded radius must be a finite number between 0 and {MAX_RADIUS:g} m, got {radius!r}")
    authored = _get(prim, "loadedRadius")
    if ready:
        problem = _vehicle_problem(prim)
        if problem:
            raise ValueError(f"Vehicle {name} cannot be marked ready: {problem}")
        radius = float(radius if radius is not None else authored if authored is not None else ESTIMATES[_get(prim, "role")])
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        _set_flag(prim, "dispatchReady", ready, SOURCE_MANUAL)
        if radius is not None:
            _write(prim, "loadedRadius", _TYPES.Double, float(radius))
    text = f"Vehicle {name}: dispatchReady={ready}" + (f", loadedRadius={radius:g} m" if radius is not None else "")
    return [text + " (manual)"]


def set_port(stage, name, valid: bool) -> list[str]:
    """Manual docking validation for one port; its placement marker follows the port."""
    prim = stage.GetPrimAtPath(f"{FLEET}/Ports/{name}")
    if not prim:
        raise ValueError(f"Unknown port {name!r}")
    if not isinstance(valid, bool):
        raise ValueError("valid must be True or False")
    marker = _marker(stage, prim)
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        _set_flag(prim, "dockingValidated", valid, SOURCE_MANUAL)
        if marker is not None:
            _set_flag(marker, "placementValidated", valid, SOURCE_MANUAL)
    return [f"Port {name}: dockingValidated={valid} (manual)"]


def status(stage) -> dict:
    vehicles = {}
    for prim in _children(stage, "Vehicles"):
        radius = _get(prim, "loadedRadius")
        vehicles[prim.GetName()] = {"ready": _get(prim, "dispatchReady") is True,
                                    "radius": float(radius) if radius is not None else None,
                                    "source": _get(prim, "commissionSource") or None}
    ports = {prim.GetName(): {"valid": _get(prim, "dockingValidated") is True, "source": _get(prim, "commissionSource") or None}
             for prim in _children(stage, "Ports")}
    return {"vehicles": vehicles, "ports": ports}
