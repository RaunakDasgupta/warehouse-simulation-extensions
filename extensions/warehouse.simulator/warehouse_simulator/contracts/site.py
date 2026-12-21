"""The Version 8 site register (V8 slides 02-26): frame, zones, docks, handoff interfaces, holding, chargers, vehicle types."""
import json
import math
from dataclasses import dataclass
from pathlib import Path

from .schema import ACCESS_ROLES, LOAD_CLASSES, ROBOT_CLASSES


@dataclass(frozen=True)
class SiteFrame:
    """The scene's pose of the Version 8 frame: rotate by `rotation_deg` about the origin, then shift by `offset` (metres)."""
    rotation_deg: float
    offset: tuple

    def _cos_sin(self):
        angle = math.radians(self.rotation_deg)
        return math.cos(angle), math.sin(angle)

    def to_scene(self, xy):
        c, s = self._cos_sin()
        x, y = xy
        return (c * x - s * y + self.offset[0], s * x + c * y + self.offset[1])

    def to_site(self, xy):
        c, s = self._cos_sin()
        x, y = xy[0] - self.offset[0], xy[1] - self.offset[1]
        return (c * x + s * y, -s * x + c * y)


@dataclass(frozen=True)
class Zone:
    id: str
    name: str
    footprint: tuple  # south-west x, y, width (east), depth (north)
    provision: str = ""


@dataclass(frozen=True)
class Interface:
    """A handoff point of slide 26: where one vehicle type picks up or delivers one load class."""
    id: str
    zone: str
    anchor: tuple
    robot_class: str
    load_class: str
    roles: tuple
    capacity: int | None = None
    unit: str = ""
    scene_ports: tuple = ()  # today's scene ports that play this interface
    note: str = ""
    stand_in: bool = False  # the scene port is other equipment playing this interface (owner decision), not the real thing


@dataclass(frozen=True)
class Holding:
    id: str
    zone: str
    anchor: tuple
    positions: int | None
    robot_class: str
    note: str = ""


@dataclass(frozen=True)
class Charger:
    zone: str
    bays: int
    robot_class: str
    approach: tuple
    scene_prim: str = ""
    note: str = ""


@dataclass(frozen=True)
class VehicleType:
    robot_class: str
    load_class: str
    batch: int  # loads carried per mission (slide 16)
    control: str  # "guided" (route-graph controller) or "nav2"
    network: str
    charger_zone: str
    holding_zone: str | None
    candidate: int  # candidate fleet for later sizing (slides 02, 03, 16)
    scene_role: str  # today's `warehouse:role` value for this type


@dataclass(frozen=True)
class Site:
    layout_id: str
    layout_revision: str
    envelope: tuple
    frame: SiteFrame
    zones: dict
    docks: dict
    vehicle_types: dict
    interfaces: tuple
    holding: tuple
    chargers: tuple
    legacy_ports: dict

    @classmethod
    def empty(cls):
        return cls("", "", (0.0, 0.0), SiteFrame(0.0, (0.0, 0.0)), {}, {}, {}, (), (), (), {})


def _pair(values):
    return (float(values[0]), float(values[1]))


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_site(data):
    """Build a Site from the register's JSON, refusing any reference to an unknown zone, class or role."""
    zones = {z["id"]: Zone(z["id"], z["name"], tuple(float(v) for v in z["footprint"]), z.get("provision", "")) for z in data["zones"]}
    docks = {name: _pair(xy) for name, xy in data["docks"].items()}
    places = set(zones) | set(docks)
    types = {t["robotClass"]: VehicleType(t["robotClass"], t["loadClass"], t["batch"], t["control"], t["network"], t["chargerZone"],
                                          t["holdingZone"], t["candidate"], t["sceneRole"]) for t in data["vehicleTypes"]}
    interfaces = tuple(Interface(i["id"], i["zone"], _pair(i["anchor"]), i["robotClass"], i["loadClass"], tuple(i["roles"]),
                                 i.get("capacity"), i.get("unit", ""), tuple(i.get("scenePorts", ())), i.get("note", ""), i.get("standIn", False))
                       for i in data["interfaces"])
    holding = tuple(Holding(h["id"], h["zone"], _pair(h["anchor"]), h["positions"], h["robotClass"], h.get("note", ""))
                    for h in data["holding"])
    chargers = tuple(Charger(c["zone"], c["bays"], c["robotClass"], _pair(c["approach"]), c.get("scenePrim", ""), c.get("note", ""))
                     for c in data["chargers"])

    def need(ok, what):
        if not ok:
            raise ValueError(f"site register: {what}")

    for t in types.values():
        need(t.robot_class in ROBOT_CLASSES, f"vehicle type {t.robot_class} is not a slide 112 robot class")
        need(t.load_class in LOAD_CLASSES, f"vehicle type {t.robot_class} carries unknown load class {t.load_class}")
        need(t.charger_zone in zones and (t.holding_zone is None or t.holding_zone in zones), f"vehicle type {t.robot_class} names an unknown zone")
    for i in interfaces:
        need(i.zone in places, f"interface {i.id} is in unknown zone {i.zone}")
        need(i.robot_class in types, f"interface {i.id} serves unknown vehicle type {i.robot_class}")
        need(i.load_class == types[i.robot_class].load_class, f"interface {i.id} load class differs from its vehicle type")
        need(set(i.roles) <= set(ACCESS_ROLES), f"interface {i.id} has a role outside {ACCESS_ROLES}")
    for item in holding + chargers:
        need(item.zone in zones and item.robot_class in types, f"{item} names an unknown zone or vehicle type")
    return Site(data["layoutId"], data["layoutRevision"], _pair(data["envelope"]),
                SiteFrame(float(data["frame"]["rotationDeg"]), _pair(data["frame"]["offset"])),
                zones, docks, types, interfaces, holding, chargers, dict(data.get("legacyPorts", {})))


def load_site(path):
    return parse_site(read_json(path))
