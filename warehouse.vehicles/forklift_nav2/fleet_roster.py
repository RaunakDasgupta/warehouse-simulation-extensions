"""Read-only view of the current USD fleet, including unloaded robot payloads."""

from dataclasses import dataclass

from pxr import UsdPhysics


ROOT = "/World/Fleet/Vehicles"
ROLES = {"AGV_01": "pallet", "AGV_02": "pallet", "AMR_01": "carton", "AMR_02": "carton", "AMR_03": "trolley"}


@dataclass(frozen=True)
class Vehicle:
    name: str
    role: str
    namespace: str
    target: str
    physical: str
    ready: bool
    control: bool
    valid_binding: bool

    @property
    def eligible(self):
        return self.ready and self.valid_binding and not self.control


def roster(stage):
    root = stage.GetPrimAtPath(ROOT)
    rows = []
    for record in root.GetChildren() if root else ():
        name = record.GetName()
        role = record.GetAttribute("warehouse:role").Get()
        ns = record.GetAttribute("warehouse:rosNamespace").Get()
        ready = record.GetAttribute("warehouse:dispatchReady").Get() is True
        targets = record.GetRelationship("warehouse:robot").GetTargets()
        pallet = ROLES.get(name) == "pallet"
        expected = record.GetPath() if pallet else record.GetPath().AppendChild("Robot")
        robot = stage.GetPrimAtPath(expected) if targets == [expected] else None
        physical = "Invalid robot binding"
        control = False
        if robot:
            chassis = robot.GetChild("Chassis" if pallet else "chassis_link")
            if not robot.IsActive() or not robot.IsLoaded():
                physical = "Inactive / unloaded"
            elif chassis and chassis.HasAPI(UsdPhysics.RigidBodyAPI):
                physical = "Loaded rigid chassis"
            else:
                physical = "No rigid chassis"
            graph = robot.GetChild("Control" if pallet else "differential_drive")
            control = bool(graph and graph.IsActive())
            if control and not pallet:
                control = robot.GetVariantSet("ROS").GetVariantSelection() == "Enabled"
        valid = (physical == "Loaded rigid chassis" and name in ROLES and ROLES[name] == role
                 and ns == "/" + name.lower())
        rows.append(Vehicle(name, role or "—", ns or "—", str(expected) if robot else "",
                            physical, ready, control, valid))
    return tuple(sorted(rows, key=lambda row: row.name))
