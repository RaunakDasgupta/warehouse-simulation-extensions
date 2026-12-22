"""Controlled activation of a saved route revision (wireframes R06-R08): which areas the new revision changes, and the three gates that
must all pass before the FMS switches to it. A paused vehicle or an expired timer proves nothing (TR-21): only evidence counts.
Pure Python, so pytest covers it."""
from __future__ import annotations

from dataclasses import dataclass

try:
    from .fleet_traffic import CELL, Zone
    from .route_preflight import VEHICLE_ROLES
except ImportError:  # loaded by path in the tests
    from fleet_traffic import CELL, Zone
    from route_preflight import VEHICLE_ROLES

MARGIN = 1.0  # metres around a changed lane: a vehicle beside it may still sweep it


@dataclass(frozen=True)
class Gate:
    name: str
    ok: bool
    detail: str = ""
    area: str | None = None
    vehicle: str | None = None


def _box(points, margin=0.0):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin)


def affected_areas(active: dict | None, candidate: dict) -> list[dict]:
    """The areas whose traffic rules change: resources added, removed or resized, and lanes added, removed or reshaped (old and new
    extent, with a margin). With nothing active yet the lanes were not traffic rules (the fleet planned freely), so only the new
    controlled zones are affected: the vehicles parked on the network do not hold the first activation back. A lane that only changes who
    may use it carries those "roles": it concerns no other vehicle, and one parked there for good would hold the switch back for ever."""
    kinds = (("resources", "name"), ("edges", "id")) if active is not None else (("resources", "name"),)
    active, areas, roles = active or {}, {}, {}
    for key, ident in kinds:
        old = {item[ident]: item for item in active.get(key, [])}
        new = {item[ident]: item for item in candidate.get(key, [])}
        for name in sorted(set(old) | set(new)):
            if old.get(name) == new.get(name):
                continue
            if key == "resources":
                corners = [(b[0], b[1]) for b in (old.get(name, {}).get("bounds"), new.get(name, {}).get("bounds")) if b]
                corners += [(b[2], b[3]) for b in (old.get(name, {}).get("bounds"), new.get(name, {}).get("bounds")) if b]
                areas[name] = _box(corners)
            else:
                was, now = old.get(name), new.get(name)
                areas[name] = _box([p for item in (was, now) if item for p in item["points"]], MARGIN)
                if was and now and {**was, "roles": None} == {**now, "roles": None}:
                    roles[name] = sorted(set(was["roles"]) ^ set(now["roles"]))
    return [{"name": name, "bounds": tuple(float(v) for v in bounds), **({"roles": roles[name]} if name in roles else {})}
            for name, bounds in sorted(areas.items())]


def vehicles_concerned(area) -> set | None:
    """The vehicles an area's change concerns; None for every vehicle."""
    return {v for v, role in VEHICLE_ROLES.items() if role in area["roles"]} if "roles" in area else None


def _zones_for(areas, vehicle):
    return [Zone(a["name"], a["bounds"]) for a in areas
            if "roles" not in a or vehicle not in VEHICLE_ROLES or vehicle in vehicles_concerned(a)]


def gates(areas, field, grants, paths, reconciled=(True, "")) -> list[Gate]:
    """field: vehicle -> ((x, y), loaded radius); grants: vehicle -> (corridor cells, zone names) held now; paths: vehicle -> the path an
    open job still has to drive; reconciled: (the ledger agrees with the scene, why not)."""
    occupied = next(((z.name, v) for v, (xy, radius) in sorted(field.items()) for z in _zones_for(areas, v) if z.intersects(xy, xy, radius)), None)
    held = None
    for vehicle, (cells, names) in sorted(grants.items()):
        for z in _zones_for(areas, vehicle):
            if z.name in names or any(z.intersects(((i + .5) * CELL, (j + .5) * CELL), ((i + .5) * CELL, (j + .5) * CELL), CELL / 2) for i, j in cells):
                held = held or (z.name, vehicle)
    planned = None
    for vehicle, points in sorted(paths.items()):
        radius = field.get(vehicle, ((0, 0), 0.0))[1]
        for z in _zones_for(areas, vehicle):
            if any(z.intersects(a, b, radius) for a, b in zip(points, points[1:] or points)):
                planned = planned or (z.name, vehicle)
    ok, why = reconciled
    return [
        Gate("Full footprint clear", occupied is None, f"{occupied[1]} occupies {occupied[0]}" if occupied else "", *(occupied or (None, None))),
        Gate("Reservation released", held is None, f"{held[1]} holds {held[0]}" if held else "", *(held or (None, None))),
        Gate("State reconciled", planned is None and ok, f"{planned[1]} is planned through {planned[0]}" if planned else "" if ok else why,
             *(planned or (None, None))),
    ]


def waiting_for(result) -> tuple | None:
    """(area, vehicle) of the first gate that holds the activation back, for "Waiting for CZ-01" (R07)."""
    first = next((g for g in result if not g.ok), None)
    return (first.area, first.vehicle) if first else None
