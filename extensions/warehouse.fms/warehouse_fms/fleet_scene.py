"""Read live commissioning data without writing to the fleet stage."""

import math
from pathlib import Path

from .fleet_traffic import Zone
from .route_preflight import FLEET, VEHICLES, VEHICLE_ROLES


def traffic_zones(stage):
    root = stage.GetPrimAtPath(FLEET + "/TrafficZones")
    if not root or not root.GetChildren():
        raise ValueError("The fleet scene has no authored traffic zones")
    result = []
    for zone in root.GetChildren():
        bounds = zone.GetAttribute("warehouse:mapBounds").Get()
        if bounds is None or len(bounds) != 4:
            raise ValueError(f"{zone.GetName()}: expected mapBounds (xmin, ymin, xmax, ymax)")
        direction = zone.GetAttribute("warehouse:oneWay").Get()
        result.append(Zone(zone.GetName(), tuple(bounds), tuple(direction) if direction is not None else None))
    return tuple(result)


def chassis_position(record):
    from omni.physx import get_physx_interface

    vehicle = record.GetName()
    targets = record.GetRelationship("warehouse:robot").GetTargets()
    if len(targets) != 1:
        raise ValueError(f"{vehicle}: unresolved robot binding")
    chassis = targets[0].AppendChild("Chassis" if VEHICLE_ROLES[vehicle] == "pallet" else "chassis_link")
    prim = record.GetStage().GetPrimAtPath(chassis)
    if not prim or not prim.IsLoaded():
        return None
    pose = get_physx_interface().get_rigidbody_transformation(str(chassis))
    if not pose or not pose["ret_val"]:
        return None
    x, y, _ = pose["position"]
    if not all(math.isfinite(v) for v in (x, y)):
        raise ValueError(f"{vehicle}: invalid measured chassis position")
    return x, y


def chassis_heading(stage, vehicle):
    """The chassis' heading in radians from PhysX (the frame its odometry publishes as base_link), or None when it cannot be read."""
    from omni.physx import get_physx_interface

    record = stage.GetPrimAtPath(f"{VEHICLES}/{vehicle}") if stage else None
    targets = record.GetRelationship("warehouse:robot").GetTargets() if record else []
    if len(targets) != 1:
        return None
    chassis = targets[0].AppendChild("Chassis" if VEHICLE_ROLES[vehicle] == "pallet" else "chassis_link")
    pose = get_physx_interface().get_rigidbody_transformation(str(chassis))
    rotation = pose.get("rotation") if pose and pose.get("ret_val") else None
    if rotation is None or len(rotation) != 4:
        return None
    x, y, z, w = (float(v) for v in rotation)
    heading = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return heading if math.isfinite(heading) else None


def chassis_floor(stage, vehicle):
    """The height of the floor a vehicle stands on: its chassis' origin lies there (the warehouse floor is at z = -0.74, not 0)."""
    from omni.physx import get_physx_interface

    target = stage.GetPrimAtPath(f"{VEHICLES}/{vehicle}").GetRelationship("warehouse:robot").GetTargets()[0]
    chassis = target.AppendChild("Chassis" if VEHICLE_ROLES[vehicle] == "pallet" else "chassis_link")
    return float(get_physx_interface().get_rigidbody_transformation(str(chassis))["position"][2])


def live_field(stage):
    from pxr import UsdGeom
    scale = UsdGeom.GetStageMetersPerUnit(stage)
    if not math.isclose(scale, 1.0) or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
        raise ValueError("Fleet traffic requires the commissioned metre / Z-up map")
    field = {}
    for vehicle in VEHICLE_ROLES:
        record = stage.GetPrimAtPath(f"{VEHICLES}/{vehicle}")
        if not record:
            raise ValueError(f"{vehicle}: missing fleet record")
        radius = record.GetAttribute("warehouse:loadedRadius").Get()
        if not isinstance(radius, (float, int)) or not math.isfinite(radius) or not 0 < radius < 8:
            raise ValueError(f"{vehicle}: set measured warehouse:loadedRadius (metres), including its load")
        xy = chassis_position(record)
        if xy is None:
            raise ValueError(f"{vehicle}: no live PhysX chassis position")
        field[vehicle] = (xy, radius)
    return field


class RouteMap:
    def __init__(self, path):
        from PIL import Image
        import yaml

        path = Path(path)
        metadata = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.x, self.y, yaw = metadata["origin"]
        if yaw != 0 or metadata["resolution"] <= 0:
            raise ValueError("Expected the axis-aligned fleet occupancy map")
        with Image.open(path.parent / metadata["image"]) as image:
            self.width_m, self.height_m = (v * metadata["resolution"] for v in image.size)
            image.thumbnail((470, 640))
            self.image = image.convert("RGBA")
            from PIL import Image as _Image

            # soften the occupancy raster so the lanes, junctions and labels stand out
            self.image = _Image.blend(_Image.new("RGBA", self.image.size, "white"), self.image, 0.4)
        try:
            from PIL import ImageFont

            self.font = ImageFont.truetype("arial.ttf", 12)
        except OSError:
            self.font = None

    def pixel(self, xy):
        w, h = self.image.size
        return (round((xy[0]-self.x)/self.width_m*w), h-1-round((xy[1]-self.y)/self.height_m*h))

    def render(self, poses, zones, jobs, stops=(), network=None):
        from PIL import ImageDraw

        image = self.image.copy()
        draw = ImageDraw.Draw(image)
        if network is not None:  # the authored lanes under everything else: blue two-way, green one-way, amber junctions
            for edge in network.edges.values():
                line = [self.pixel(p) for p in edge.points]
                draw.line(line, fill="#179134" if edge.one_way else "#3b7fc4", width=2)
            for node in network.nodes.values():
                x, y = self.pixel((node.x, node.y))
                if node.kind == "holding":
                    draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill="#d4a017")
                elif node.kind == "junction":
                    draw.rectangle((x - 4, y - 4, x + 4, y + 4), fill="#f6c44f", outline="#b66600")
                elif node.kind == "dock":
                    draw.rectangle((x - 3, y - 3, x + 3, y + 3), fill="#1f4d3a", outline="white")
                elif node.kind == "port" and node.port:
                    draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill="white", outline="#1f2937")
                    draw.text((x + 6, y - 7), node.port, fill="#1f2937", font=self.font, stroke_width=1, stroke_fill="white")
        for zone in zones:
            x, y, xx, yy = zone.bounds
            draw.rectangle((self.pixel((x, yy)), self.pixel((xx, y))), outline="#b66600")
        for job in jobs:
            if job.points:
                path = [self.pixel(p) for p in job.points]
                if len(path) >= 2:
                    draw.line(path, fill="#179134" if job.state == "Moving" else "#e89b11", width=2)
        for label, xy in stops:
            x, y = self.pixel(xy)
            draw.rectangle((x-3, y-3, x+3, y+3), fill="#9541a6", outline="black")
            draw.text((x+4, y-8), label, fill="#60156f", stroke_width=1, stroke_fill="white")
        for vehicle, xy in poses.items():
            x, y = self.pixel(xy)
            draw.ellipse((x-4, y-4, x+4, y+4), fill="#1e69c1", outline="black")
            draw.text((x+5, y-6), vehicle, fill="#10223d", font=self.font, stroke_width=1, stroke_fill="white")
        return image
