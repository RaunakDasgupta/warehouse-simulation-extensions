"""What the Simulator Setup screen shows, read from the composed scene and the slot ledger. No Kit, so pytest can run it."""
from __future__ import annotations

from pxr import Usd

FLEET = "/World/Fleet"
ROLE_LABELS = {"source_release": "Source release", "delivery": "Delivery", "existing_load_handoff": "Existing-load handoff"}
NOT_REPORTED = "not reported"
RULE_TITLE = "Spawn at the source. Transport the same load to its destination."
RULE_TEXT = "Packing changes the carton state while preserving its load ID."


def _children(stage: Usd.Stage, group: str):
    prim = stage.GetPrimAtPath(f"{FLEET}/{group}")
    return list(prim.GetChildren()) if prim else []


def _attribute(prim, name):
    attr = prim.GetAttribute("warehouse:" + name)
    return attr.Get() if attr else None


def _target(prim, name):
    rel = prim.GetRelationship("warehouse:" + name)
    targets = rel.GetTargets() if rel else []
    return str(targets[0]) if len(targets) == 1 else None


def summary(stage: Usd.Stage) -> dict[str, int]:
    return {"vehicles": len(_children(stage, "Vehicles")), "access_points": len(_children(stage, "Ports")),
            "load_templates": len(_children(stage, "LoadTemplates"))}


def access_point_rows(stage: Usd.Stage) -> list[tuple[str, str, str]]:
    rows = []
    for port in _children(stage, "Ports"):
        role = _attribute(port, "portRole")
        allowed = role == "source_release" and _attribute(port, "allowsNewLoad") is True
        rows.append((port.GetName(), ROLE_LABELS.get(role, "not authored"), "Allowed" if allowed else "Disabled"))
    return rows


def _occupancy(slots, port: str) -> str:
    row = next((s for s in slots or [] if s.get("port") == port), None)
    if row is None:
        return NOT_REPORTED
    state, load = row.get("state"), row.get("loadId")
    text = {"empty": "Empty", "occupied": f"Occupied by {load}", "reserved": f"Reserved for {load}",
            "unknown": "Unknown: reconcile before use"}.get(state, NOT_REPORTED)
    return text + (" (blocked)" if row.get("blocked") else "")


def point_form(stage: Usd.Stage, port_name: str, slots) -> dict[str, str]:
    port = stage.GetPrimAtPath(f"{FLEET}/Ports/{port_name}")
    placement = _target(port, "placementXform")
    marker = stage.GetPrimAtPath(placement) if placement else None
    validated = bool(marker and _attribute(marker, "placementValidated") is True)
    return {
        "System": _attribute(port, "system") or "not authored",
        "Role": ROLE_LABELS.get(_attribute(port, "portRole"), "not authored"),
        "Occupancy": _occupancy(slots, port_name),
        "Placement Xform": placement or "not authored",
        "Placement validated": "yes" if validated else "no (provisional)",
    }


def template_rows(stage: Usd.Stage) -> list[tuple[str, str, str, str, str]]:
    rows = []
    for template in _children(stage, "LoadTemplates"):
        size = _attribute(template, "sizeMeters")
        dims = " × ".join(f"{v:g}" for v in size) + " m" if size else NOT_REPORTED
        rows.append((template.GetName(), str(_attribute(template, "templateKind")), str(_attribute(template, "role")), dims,
                     "placeholder geometry" if _attribute(template, "placeholderGeometry") else "final geometry"))
    return rows


TEMPLATE_TITLES = {"sku_pallet": "SKU pallet", "open_carton": "Open carton", "closed_carton": "Closed carton",
                   "carried_trolley": "Carried trolley", "empty_trolley": "Empty trolley"}


def template_cards(stage: Usd.Stage) -> list[tuple[str, str, str, str]]:
    """(thumbnail name, title, size text, geometry note) for each load template card."""
    cards = []
    for name, kind, _, dims, geometry in template_rows(stage):
        cards.append((f"thumb_{kind}", TEMPLATE_TITLES.get(kind, name), dims, geometry))
    return cards


def vehicle_rows(stage: Usd.Stage) -> list[tuple[str, str, str, str]]:
    """(vehicle, role, ROS namespace, dispatch approval) straight from the vehicle records."""
    rows = []
    for vehicle in _children(stage, "Vehicles"):
        approved = _attribute(vehicle, "dispatchReady") is True
        rows.append((vehicle.GetName(), str(_attribute(vehicle, "role") or "not authored"),
                     str(_attribute(vehicle, "rosNamespace") or "not authored"), "Approved" if approved else "Not approved"))
    return rows


def chips(stage: Usd.Stage) -> list[tuple[str, bool]]:
    ports = _children(stage, "Ports")
    bindings = bool(ports) and bool(_children(stage, "Vehicles")) and all(
        _attribute(p, "portRole") in ROLE_LABELS and _attribute(p, "system") and _target(p, "placementXform")
        and stage.GetPrimAtPath(_target(p, "placementXform")) for p in ports)
    sources = [p for p in ports if _attribute(p, "portRole") == "source_release"]
    templates = bool(sources) and all(
        _target(p, "spawnTemplate") and stage.GetPrimAtPath(_target(p, "spawnTemplate")) for p in sources)
    markers = _children(stage, "Placements")
    checked = [_attribute(m, "placementValidated") is True for m in markers]
    untouched = bool(checked) and not any(checked)  # Start checks them all at once: before it there is nothing for the operator to do
    placements = untouched or bool(checked) and all(checked)
    return [("Scene bindings valid", bindings), ("Templates resolved", templates),
            ("Placement markers: checked by Start" if untouched else "Placement markers validated", placements),
            ("Setup ready", bindings and templates and placements)]


def next_planned_load(stage: Usd.Stage, port_name: str, loads) -> dict | None:
    """The oldest planned load this source port can create: carton sources create cartons, nothing else yet."""
    port = stage.GetPrimAtPath(f"{FLEET}/Ports/{port_name}")
    if not port or _attribute(port, "portRole") != "source_release":
        return None
    template = stage.GetPrimAtPath(_target(port, "spawnTemplate") or "")
    if not template or _attribute(template, "role") != "carton":
        return None
    return next((load for load in loads or [] if load.get("state") == "planned" and str(load.get("id", "")).startswith("CARTON_")), None)


def ports_payload(stage: Usd.Stage) -> list[dict[str, str]]:
    return [{"port": p.GetName(), "role": _attribute(p, "portRole"), "system": _attribute(p, "system")}
            for p in _children(stage, "Ports") if _attribute(p, "portRole") in ROLE_LABELS]

