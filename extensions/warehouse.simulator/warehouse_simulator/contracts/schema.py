"""The architecture deck's asset contracts as data: one Prop per authored `warehouse:` property (slides 111-119)."""
from dataclasses import dataclass

ROBOT_CLASSES = ("carton_amr", "trolley_amr", "forklift_agv")  # slide 112
LOAD_CLASSES = ("carton", "pallet", "trolley")  # slide 114
ACCESS_ROLES = ("source_release", "pickup", "delivery", "charge")  # slide 116
ROUTE_DIRECTIONS = ("forward", "reverse", "both")  # owner decision 2026-12-11, ROUTING_DESIGN.md section 6.3


@dataclass(frozen=True)
class Prop:
    """One contract property. `required_when` names (other property, value) that makes a conditional property required."""
    name: str  # without the `warehouse:` prefix
    kind: str  # "attr" or "rel"
    usd_type: str = ""  # Sdf type name of an attribute, e.g. "token", "string", "token[]"
    required: bool = True
    allowed: tuple = ()  # token values the deck allows; empty means any
    required_when: tuple = ()

    @property
    def full_name(self):
        return f"warehouse:{self.name}"


def attr(name, usd_type, required=True, allowed=(), required_when=()):
    return Prop(name, "attr", usd_type, required, allowed, required_when)


def rel(name, required=True, required_when=()):
    return Prop(name, "rel", "", required, (), required_when)


# Slide 111: identity of a reusable template (inherited into its instances) and of a placed instance.
TEMPLATE = (attr("schemaVersion", "int"), attr("assetTypeId", "token"), attr("assetRevision", "string"), attr("profileId", "token"))
INSTANCE = (attr("instanceId", "string"),)

# Slide 112: robot frames and joint bindings. Steering joints are required for a steered vehicle, i.e. the forklift.
ROBOT = (attr("robotClass", "token", allowed=ROBOT_CLASSES), rel("referenceFrame"), rel("loadMount"), rel("driveJoints"),
         rel("steeringJoints", required=False, required_when=("robotClass", "forklift_agv")),
         rel("handlingJoints", required=False), rel("navigationSensors", required=False))

# Slide 114: a load template. loadId is runtime only (bound by the Simulator at release), so it is not authored.
LOAD = (attr("loadClass", "token", allowed=LOAD_CLASSES), rel("placementFrame"), rel("attachmentFrame"),
        attr("skuId", "string", required=False))

# Slide 116: a station and its access points. A charging point also marks where the vehicle connects.
STATION = (attr("stationId", "string"), attr("stationType", "token"), rel("accessPoints"))
ACCESS_POINT = (attr("accessPointId", "string"), attr("slotId", "string"), attr("roles", "token[]", allowed=ACCESS_ROLES),
                rel("station"), rel("trafficZone"), rel("loadPose", required=False), rel("approachPose", required=False),
                rel("departurePose", required=False), rel("dockPoses"),
                rel("connectionFrame", required=False, required_when=("roles", "charge")))

# Slide 118: one route source drives the graph and the guides.
ROUTE_NETWORK = (attr("routeRevision", "string"),)
ROUTE_NODE = (attr("nodeId", "string"),)
ROUTE_EDGE = (attr("edgeId", "string"), rel("fromNode"), rel("toNode"), attr("direction", "token", allowed=ROUTE_DIRECTIONS),
              attr("profileId", "token"), rel("geometry"), rel("resources", required=False))
ROUTE_ZONE = (attr("zoneId", "string"), attr("profileId", "token"))

# Slide 119: the environment root names the layout and the map that was generated from it.
ENVIRONMENT = (attr("layoutId", "string"), attr("layoutRevision", "string"), attr("mapProfileId", "token"))
