"""Areas taken out of traffic while the run goes on (TR-04, V8 slides 10 and 18): maintenance on a lane, junction or station approach, or
a pedestrian crossing. No new grant enters a closing area; what is inside leaves; the area counts as closed once nobody stands
in it or holds it. Pure Python, so pytest covers it."""
from dataclasses import dataclass, replace

from . import route_activation, stretches
from .fleet_traffic import Zone

CROSSING_SECONDS = 15.0  # simulation seconds the emulated pedestrian needs for a controlled crossing
LANE_HALF = 0.5  # m to each side of a closed lane; the vehicles' own width is added where paths are checked
LANE_END = 4.0  # m left open at each end of a closed lane, so the junctions it joins stay in use
STATION_HALF = 3.5  # m around a station's docking point: its approach
KINDS = {"maintenance": "maintenance", "crossing": "pedestrian crossing"}


def boxes(network, name) -> list:
    """The bounds of an area the operator can close: a junction or other controlled area, a lane, or a station's approach."""
    if name in network.resources:
        return [tuple(network.resources[name].bounds)]
    if name in network.edges:
        points = list(network.edges[name].points)
        whole = stretches.length(points)
        end = min(LANE_END, max(0.0, whole / 2 - 0.5))
        points = stretches.cut(points, end, whole - end)
        return [(min(a[0], b[0]) - LANE_HALF, min(a[1], b[1]) - LANE_HALF, max(a[0], b[0]) + LANE_HALF, max(a[1], b[1]) + LANE_HALF)
                for a, b in zip(points, points[1:])]
    node = network.nodes.get(name)
    if node is None:
        raise ValueError(f"No area {name} on the active route graph")
    return [(node.x - STATION_HALF, node.y - STATION_HALF, node.x + STATION_HALF, node.y + STATION_HALF)]


@dataclass
class Closure:
    name: str
    kind: str  # maintenance or crossing
    bounds: list
    since: float  # when it was asked for
    state: str = "closing"  # closing, closed
    detail: str = ""  # what it still waits for
    closed_at: float = 0.0

    @property
    def label(self):
        return f"{self.name} ({KINDS[self.kind]})"

    def zones(self):
        return [Zone(self.label, box) for box in self.bounds]

    def update(self, now, field, grants):
        """'closed' when the last vehicle has left, 'reopened' when the pedestrian of a crossing is through, else None."""
        if self.state == "closing":
            clear, released, _ = route_activation.gates([{"name": self.name, "bounds": box} for box in self.bounds], field, grants, {})
            self.detail = clear.detail or released.detail
            if self.detail:
                return None
            self.state, self.closed_at = "closed", now
            return "closed"
        if self.kind == "crossing" and now - self.closed_at >= CROSSING_SECONDS:
            return "reopened"
        return None

    def obstructed(self, field) -> str:
        """The check before the area is released: a vehicle that stands in it, or ''."""
        inside = next((v for v, (xy, radius) in sorted(field.items()) if any(z.intersects(xy, xy, radius) for z in self.zones())), "")
        return f"{inside} stands in {self.name}" if inside else ""


def open_lanes(network, closures):
    """The graph without the lanes through closed areas, for planning. A crossing is short: vehicles wait for it on their own route."""
    shut = [zone for c in closures if c.kind != "crossing" for zone in c.zones()]
    if not shut:
        return network
    return replace(network, edges={name: e for name, e in network.edges.items()
                                   if not any(z.intersects(a, b, 0.0) for z in shut for a, b in zip(e.points, e.points[1:]))})
