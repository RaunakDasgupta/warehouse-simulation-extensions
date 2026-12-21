"""Check a stage against the deck's contracts and the Version 8 register. Pure: works on any StageView (pxr or a test double).

Levels: "error" breaks a contract or a register binding; "gap" is something the register needs that the scene does not have
yet; "info" is a measured fact, such as how far a scene port sits from its Version 8 anchor.
"""
import math
from collections import Counter
from dataclasses import dataclass
from typing import Mapping, Protocol

from . import schema


@dataclass(frozen=True)
class PrimRecord:
    path: str
    attrs: Mapping  # full property name -> (Sdf type name, value)
    rels: Mapping  # full property name -> tuple of target paths
    position: tuple | None = None  # world x, y of the prim's origin


class StageView(Protocol):
    def prim(self, path: str) -> PrimRecord | None: ...
    def children(self, path: str) -> list: ...


@dataclass(frozen=True)
class Issue:
    level: str
    contract: str
    path: str
    message: str


@dataclass(frozen=True)
class FleetPaths:
    """Where today's config layers put each kind of contract prim."""
    environment: str = "/World"
    vehicles: str = "/World/Fleet/Vehicles"
    ports: str = "/World/Fleet/Ports"
    templates: str = "/World/Fleet/LoadTemplates"
    routes: str = "/World/Fleet/RouteNetwork"


def _is_required(prop, prim):
    if prop.required:
        return True
    if not prop.required_when:
        return False
    other, value = prop.required_when
    found = prim.attrs.get(f"warehouse:{other}", (None, None))[1]
    return value in found if isinstance(found, (list, tuple)) else found == value


def check_contract(view, prim, props, contract):
    """Missing required properties, wrong attribute types, token values the deck does not allow and dangling relationships."""
    issues = []

    def add(message):
        issues.append(Issue("error", contract, prim.path, message))

    for prop in props:
        name = prop.full_name
        if prop.kind == "attr" and name in prim.attrs:
            usd_type, value = prim.attrs[name]
            if usd_type != prop.usd_type:
                add(f"{name} is {usd_type}, the contract says {prop.usd_type}")
            elif prop.allowed:
                bad = [v for v in (value if isinstance(value, (list, tuple)) else [value]) if v not in prop.allowed]
                if bad:
                    add(f"{name} is {', '.join(repr(v) for v in bad)}, allowed: {', '.join(prop.allowed)}")
        elif prop.kind == "rel" and name in prim.rels:
            for target in prim.rels[name]:
                if view.prim(target) is None:
                    add(f"{name} targets {target}, which does not exist")
        elif _is_required(prop, prim):
            add(f"missing {name}")
    return issues


def _environment(view, site, paths):
    env = view.prim(paths.environment)
    if env is None:
        return [Issue("error", "environment", paths.environment, "no environment root")]
    issues = check_contract(view, env, schema.ENVIRONMENT, "environment")
    for name, expected in (("layoutId", site.layout_id), ("layoutRevision", site.layout_revision)):
        found = env.attrs.get(f"warehouse:{name}", (None, None))[1]
        if expected and found is not None and found != expected:
            issues.append(Issue("error", "environment", env.path, f"warehouse:{name} is {found!r}; the register is {expected!r}"))
    return issues


def _robots(view, paths):
    issues = []
    for path in view.children(paths.vehicles):
        record = view.prim(path)
        targets = record.rels.get("warehouse:robot", ()) if record else ()
        robot = view.prim(targets[0]) if targets else record
        if robot is None:
            issues.append(Issue("error", "robot", path, "warehouse:robot does not resolve"))
            continue
        issues += check_contract(view, robot, schema.TEMPLATE + schema.INSTANCE + schema.ROBOT, "robot")
    return issues


def _children_against(view, root, props, contract):
    issues = []
    for path in view.children(root):
        prim = view.prim(path)
        if prim is not None:
            issues += check_contract(view, prim, props, contract)
    return issues


def _stations(view, paths):
    stations = sorted({t for p in view.children(paths.ports) if (prim := view.prim(p)) for t in prim.rels.get("warehouse:station", ())})
    return [i for s in stations if (prim := view.prim(s)) for i in check_contract(view, prim, schema.STATION, "station")]


def _routes(view, paths):
    root = view.prim(paths.routes)
    if root is None:
        return [Issue("gap", "route", paths.routes, "no route network in the composed scene")]
    issues = check_contract(view, root, schema.ROUTE_NETWORK, "route")
    issues += _children_against(view, f"{paths.routes}/Nodes", schema.ROUTE_NODE, "route node")
    issues += _children_against(view, f"{paths.routes}/Edges", schema.ROUTE_EDGE, "route edge")
    issues += _children_against(view, f"{paths.routes}/Resources", schema.ROUTE_ZONE, "route zone")
    return issues


def _offset_note(name, role, position, anchor, site):
    x, y = site.frame.to_site(position)
    distance = math.hypot(x - anchor[0], y - anchor[1])
    return f"{name} plays {role}; {distance:.1f} m from the Version 8 anchor ({anchor[0]:g}, {anchor[1]:g})"


def _register(view, site, paths):
    issues = []
    bound = set(site.legacy_ports)
    for interface in site.interfaces:
        if not interface.scene_ports:
            issues.append(Issue("gap", "register", interface.id, f"{interface.id} ({interface.zone}) is not in the scene yet"))
        for port in interface.scene_ports:
            bound.add(port)
            prim = view.prim(f"{paths.ports}/{port}")
            if prim is None:
                issues.append(Issue("error", "register", interface.id, f"the register binds {port}, which the scene does not have"))
            elif prim.position is not None:
                note = _offset_note(port, interface.id, prim.position, interface.anchor, site)
                issues.append(Issue("info", "register", prim.path, note + (" (stand-in)" if interface.stand_in else "")))
    for path in view.children(paths.ports):
        name = path.rsplit("/", 1)[-1]
        if name not in bound:
            issues.append(Issue("gap", "register", path, f"{name} is not in the register"))
        elif name in site.legacy_ports:
            issues.append(Issue("info", "register", path, f"{name}: no Version 8 counterpart. {site.legacy_ports[name]}"))
    for charger in site.chargers:
        prim = view.prim(charger.scene_prim) if charger.scene_prim else None
        if prim is None:
            issues.append(Issue("gap", "register", charger.zone, f"{charger.zone}: {charger.bays} charging position(s), no charger in the scene"))
        elif prim.position is not None:
            issues.append(Issue("info", "register", prim.path, _offset_note(prim.path.rsplit("/", 1)[-1], f"{charger.zone} charging",
                                                                            prim.position, charger.approach, site)))
    return issues


def validate(view, site, paths=FleetPaths()):
    """Every contract and register issue of the composed stage, in a stable order."""
    issues = _environment(view, site, paths)
    issues += _robots(view, paths)
    issues += _children_against(view, paths.templates, schema.TEMPLATE + schema.LOAD, "load template")
    issues += _children_against(view, paths.ports, schema.ACCESS_POINT, "access point")
    issues += _stations(view, paths)
    issues += _routes(view, paths)
    if site.interfaces or site.chargers:
        issues += _register(view, site, paths)
    return issues


def summary(issues, notes=True):
    """One count line, then each error and gap kind with how many prims have it, then the notes one per line."""
    levels = Counter(i.level for i in issues)
    lines = [f"{levels['error']} errors, {levels['gap']} gaps, {levels['info']} notes"]
    grouped = Counter((i.level, i.contract, i.message) for i in issues if i.level != "info")
    for (level, contract, message), count in sorted(grouped.items()):
        lines.append(f"{level} {contract}: {message} ({count})")
    if notes:
        lines += [f"note: {i.message}" for i in issues if i.level == "info"]
    return "\n".join(lines)
