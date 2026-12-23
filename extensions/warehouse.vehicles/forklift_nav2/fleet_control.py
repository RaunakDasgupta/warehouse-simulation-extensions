"""Opt-in, stopped-timeline command graphs. Never called by extension startup."""

import math
import time

import carb
import omni.graph.core as og
import omni.timeline
import omni.usd
from pxr import Sdf, Usd, UsdPhysics

from .baseline import motion
from .control import CommandGate, wheel_command
from .fleet_roster import ROOT, ROLES, roster

# The fleet scene runs well below real time, so a Nav2 stall of a few wall-clock seconds is a fraction of a simulated second apart.
COMMAND_TIMEOUT = 2.0


_session = None


def commissioned_fleet_ids(stage):
    """Snapshot of dispatch-ready units with live, owned controls on the active Kit stage."""
    session = _session
    if (session is None or stage != session.stage or stage != omni.usd.get_context().get_stage()
            or session.layer.identifier not in stage.GetSessionLayer().subLayerPaths
            or stage.IsLayerMuted(session.layer.identifier)):
        return frozenset()
    live = set()
    for row in roster(stage):
        if row.name not in session.approved_ids or not (row.ready and row.valid_binding and row.control):
            continue
        robot = stage.GetPrimAtPath(row.target)
        if row.role == "pallet":
            graph = robot.GetChild("Control")
            gate = session.gates.get(str(graph.GetPath()))
            if gate is None or not gate.armed:
                continue
        else:
            if robot.GetVariantSet("ROS").GetVariantSelection() != "Enabled":
                continue
            graph = robot.GetChild("differential_drive")
        if graph.GetTypeName() == "OmniGraph" and graph.GetAttribute("graph:enabled").Get() is not False:
            live.add(row.name)
    return frozenset(live)


def rearm(vehicle):
    """The operator looked at a vehicle at fault: its command gate, which shuts for good when commands stop coming, takes them again."""
    gate = _session.gates.get(f"{ROOT}/{vehicle}/Control") if _session is not None else None
    if gate is not None and not gate.armed:
        gate.arm(True)


def last_command(vehicle):
    """The (linear, angular) speed a vehicle's drive graph got last, or None: tells a silent ROS side from a chassis that does not move."""
    try:
        if ROLES[vehicle] == "pallet":
            latest = _session.gates[f"{ROOT}/{vehicle}/Control"].latest
            return latest and latest[:2]
        twist = f"{ROOT}/{vehicle}/Robot/differential_drive/ros2_subscribe_twist.outputs:"
        linear, angular = (og.Controller.get(og.Controller.attribute(twist + name)) for name in ("linearVelocity", "angularVelocity"))
        return float(linear[0]), float(angular[2])
    except Exception:  # not commissioned, or the graph has not run yet; Kit's graph errors have many types
        return None


def _gate(db):
    if _session is not None and _session.stage == omni.usd.get_context().get_stage():
        return _session.gates.get(str(db.node.get_prim_path()).rsplit("/", 1)[0])
    return None


def receive(db):
    gate = _gate(db)
    if gate is not None:
        try:
            gate.receive(db.inputs.linear, db.inputs.angular, db.inputs.stamp)
        except ValueError as error:
            gate.arm(False)
            carb.log_error(f"[warehouse.vehicles] {db.node.get_prim_path()}: {error}")
    return True


def drive(db):
    gate = _gate(db)
    steering, wheel = 0.0, 0.0
    if gate is not None:
        try:
            now = db.inputs.stamp
            if not math.isfinite(now) or (gate.latest and now < gate.latest[2]):
                raise ValueError("Invalid or rewound simulation clock")
            steering, wheel = wheel_command(*gate.twist(now))
        except ValueError as error:
            gate.arm(False)
            carb.log_error(f"[warehouse.vehicles] {db.node.get_prim_path()}: {error}")
    db.outputs.steering = [steering]
    db.outputs.wheel = [wheel]
    db.outputs.execOut = og.ExecutionAttributeState.ENABLED
    return True


def _forklift(graph_path, robot, ns):
    if not robot.HasAPI(UsdPhysics.ArticulationRootAPI) or robot.GetCustomDataByKey("warehouse:physicsRig") != 1:
        raise ValueError(f"{robot.GetPath()} is not a commissioned forklift")
    for name in ("Steering", "RearDrive"):
        joint = robot.GetStage().GetPrimAtPath(robot.GetPath().AppendPath("Joints/" + name))
        if not joint or not joint.IsA(UsdPhysics.RevoluteJoint):
            raise ValueError(f"Missing commissioned joint: {name}")
        for side in ("physics:body0", "physics:body1"):
            bodies = joint.GetRelationship(side).GetTargets()
            if (len(bodies) != 1 or not bodies[0].HasPrefix(robot.GetPath())
                    or not robot.GetStage().GetPrimAtPath(bodies[0]).HasAPI(UsdPhysics.RigidBodyAPI)):
                raise ValueError(f"Cross-unit or missing joint target: {joint.GetPath()}.{side}")
    keys = og.Controller.Keys
    graph, nodes, _, _ = og.Controller.edit({"graph_path": graph_path, "evaluator_name": "execution"}, {
        keys.CREATE_NODES: [
            ("Tick", "omni.graph.action.OnPlaybackTick"), ("Time", "isaacsim.core.nodes.IsaacReadSimulationTime"),
            ("Context", "isaacsim.ros2.bridge.ROS2Context"), ("Twist", "isaacsim.ros2.bridge.ROS2SubscribeTwist"),
            ("Receive", "omni.graph.scriptnode.ScriptNode"), ("Drive", "omni.graph.scriptnode.ScriptNode"),
            ("Steering", "isaacsim.core.nodes.IsaacArticulationController"),
            ("RearDrive", "isaacsim.core.nodes.IsaacArticulationController"),
        ],
    })
    by_name = {str(n.get_prim_path()).rsplit("/", 1)[-1]: n for n in nodes}
    for node, name, kind in (("Receive", "inputs:linear", "double3"), ("Receive", "inputs:angular", "double3"),
                             ("Receive", "inputs:stamp", "double"), ("Drive", "inputs:stamp", "double"),
                             ("Drive", "outputs:steering", "double[]"), ("Drive", "outputs:wheel", "double[]")):
        port = og.AttributePortType.INPUT if name.startswith("inputs:") else og.AttributePortType.OUTPUT
        if not og.Controller.create_attribute(by_name[node], name, kind, port).is_valid():
            raise RuntimeError(f"Cannot create {node}.{name}")
    # This Isaac build resolves node names only as full prim paths; relative "Node.attr" names fail to connect.
    def full(name):
        return f"{graph_path}/{name}"

    og.Controller.edit(graph, {
        keys.SET_VALUES: [
            (full("Twist.inputs:topicName"), ns + "/cmd_vel"), (full("Twist.inputs:queueSize"), 1),
            (full("Receive.inputs:script"), "from forklift_nav2.fleet_control import receive as compute"),
            (full("Drive.inputs:script"), "from forklift_nav2.fleet_control import drive as compute"),
            (full("Steering.inputs:robotPath"), str(robot.GetPath())), (full("Steering.inputs:jointNames"), ["Steering"]),
            (full("RearDrive.inputs:robotPath"), str(robot.GetPath())), (full("RearDrive.inputs:jointNames"), ["RearDrive"]),
        ],
        keys.CONNECT: [(full(src), full(dst)) for src, dst in (
            ("Tick.outputs:tick", "Twist.inputs:execIn"), ("Context.outputs:context", "Twist.inputs:context"),
            ("Twist.outputs:execOut", "Receive.inputs:execIn"), ("Twist.outputs:linearVelocity", "Receive.inputs:linear"),
            ("Twist.outputs:angularVelocity", "Receive.inputs:angular"), ("Time.outputs:simulationTime", "Receive.inputs:stamp"),
            ("Tick.outputs:tick", "Drive.inputs:execIn"), ("Time.outputs:simulationTime", "Drive.inputs:stamp"),
            ("Drive.outputs:execOut", "Steering.inputs:execIn"), ("Drive.outputs:execOut", "RearDrive.inputs:execIn"),
            ("Drive.outputs:steering", "Steering.inputs:positionCommand"),
            ("Drive.outputs:wheel", "RearDrive.inputs:velocityCommand"),
        )],
    })


def _carter(robot, ns, role):
    started = time.monotonic()
    variants = robot.GetVariantSet("ROS")
    if variants.GetVariantSelection() != "Disabled" or "Enabled" not in variants.GetVariantNames():
        raise ValueError(f"Expected disabled ROS variant on {robot.GetPath()}")
    variants.SetVariantSelection("Enabled")
    switched = time.monotonic()
    drive_graph = robot.GetChild("differential_drive")
    if not drive_graph or drive_graph.GetTypeName() != "OmniGraph":
        raise ValueError("Carter differential_drive graph missing")
    keep = {drive_graph.GetPath(), robot.GetPath().AppendChild("Telemetry")}
    other_graphs = [p.GetPath() for p in Usd.PrimRange(robot)
                    if p.GetTypeName() == "OmniGraph" and p.GetPath() not in keep]
    for path in other_graphs:
        graph = robot.GetStage().GetPrimAtPath(path)
        if graph:
            graph.SetActive(False)
    nodes = {
        "ros2_subscribe_twist": "isaacsim.ros2.bridge.ROS2SubscribeTwist",
        "differential_controller_01": "isaacsim.robot.wheeled_robots.DifferentialController",
        "articulation_controller_01": "isaacsim.core.nodes.IsaacArticulationController",
        "node_namespace": "omni.graph.nodes.ConstantString",
    }
    for name, kind in nodes.items():
        node = drive_graph.GetChild(name)
        if not node or node.GetAttribute("node:type").Get() != kind:
            raise ValueError(f"Carter control asset changed: expected {name} ({kind})")
    for node in Usd.PrimRange(drive_graph):
        kind = node.GetAttribute("node:type").Get() or ""
        if ".ros2." in kind and kind != "isaacsim.ros2.bridge.ROS2Context" and node.GetName() != "ros2_subscribe_twist":
            raise ValueError(f"Unexpected ROS endpoint in Carter drive graph: {node.GetPath()}")
    twist = drive_graph.GetChild("ros2_subscribe_twist")
    constant = drive_graph.GetChild("node_namespace").GetAttribute("inputs:value")
    if twist.GetAttribute("inputs:nodeNamespace").GetConnections() != [constant.GetPath()]:
        raise ValueError("Unexpected Carter subscriber namespace connection")
    topic = twist.GetAttribute("inputs:topicName")
    if topic.GetConnections() or constant.GetConnections():
        raise ValueError("Unexpected Carter topic or namespace override")
    constant.Set(ns)
    topic.Set("cmd_vel")
    actuator = drive_graph.GetChild("articulation_controller_01")
    if actuator.GetRelationship("inputs:targetPrim").GetTargets() != [robot.GetChild("chassis_link").GetPath()]:
        raise ValueError("Carter actuator is not bound to this chassis")
    velocity = actuator.GetAttribute("inputs:velocityCommand").GetConnections()
    if len(velocity) != 1 or velocity[0].GetPrimPath() != drive_graph.GetChild("differential_controller_01").GetPath():
        raise ValueError("Carter wheel command is not connected to its differential controller")
    looked = time.monotonic()
    stripped = _visual_only(robot.GetChild("chassis_link").GetChild("WarehouseCarter"))
    carb.log_warn(f"{robot.GetPath()}: removed physics from {stripped} prims of its warehouse look for this run "
                  f"({switched - started:.1f} s ROS variant, {looked - switched:.1f} s drive checks, {time.monotonic() - looked:.1f} s look)")
    settings, controller = carb.settings.get_settings(), drive_graph.GetChild("differential_controller_01")
    ramp = controller.GetAttribute("inputs:maxAcceleration")
    # Slide 16's acceleration, ramped by the robot's own drive node. Only where the asset ramps already (2.0 m/s2 both ways in Isaac 6.0):
    # without its dt or its maxDeceleration the node would stand still or ignore the limit. Braking stays the asset's
    if ramp and ramp.Get() and not settings.get_as_bool("/exts/warehouse.vehicles/testMotion"):
        ramp.Set(motion(role)["accel"])
    limit = controller.GetAttribute("inputs:maxLinearSpeed")
    if limit and limit.Get():
        speed = settings.get_as_float("/exts/warehouse.vehicles/cruiseSpeed") or 1.5
        if limit.Get() < speed:
            limit.Set(speed)  # session layer, like the rest of commissioning


def _visual_only(look):
    """The warehouse look rides on chassis_link as a whole second Nova Carter. Its rigid bodies, colliders and joints would act inside
    the real robot, which then never moves (no AMR has driven in Isaac; dry run 7 sent AMR_03 wheel commands and it stayed put). Keep
    its meshes, drop its physics, in the session layer like the rest of commissioning."""
    if not look:
        return 0
    # One change block per pass: Kit re-reads the stage after every separate edit, and one Carter took ~30 s (dry runs 9-15), long
    # enough for three of them to trip the dry run's 120 s heartbeat watchdog. Everything is read before a block writes.
    while instances := [p for p in Usd.PrimRange(look) if p.IsInstance()]:  # nested ones appear as outer ones open
        with Sdf.ChangeBlock():
            for prim in instances:
                prim.SetInstanceable(False)  # an instance proxy cannot be edited
    prims = list(Usd.PrimRange(look))
    joints = [p for p in prims if p.IsA(UsdPhysics.Joint)]
    schemas = [(p, physics) for p in prims if not p.IsA(UsdPhysics.Joint)
               and (physics := [s for s in p.GetAppliedSchemas() if s.startswith(("Physics", "Physx"))])]
    with Sdf.ChangeBlock():
        for prim in joints:
            prim.SetActive(False)
        for prim, physics in schemas:
            prim.SetMetadata("apiSchemas", Sdf.TokenListOp.Create(deletedItems=physics))
    return len(joints) + len(schemas)


class _Commissioning:
    def __init__(self, stage, ids):
        self.stage = stage
        self.approved_ids = frozenset(ids)
        self.gates = {}
        self.layer = Sdf.Layer.CreateAnonymous("approved-fleet-controls.usda")

    def close(self):
        """Stop the timeline before releasing the approved controls."""
        global _session
        if (self.stage == omni.usd.get_context().get_stage()
                and not omni.timeline.get_timeline_interface().is_stopped()):
            raise RuntimeError("Stop the timeline before removing fleet command graphs")
        for gate in self.gates.values():
            gate.arm(False)
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)
        if _session is self:
            _session = None


def commission_fleet_controls(stage, approved_ids):
    """Install commands ONLY for individually approved IDs; return a removable session handle."""
    global _session
    if (stage is None or stage != omni.usd.get_context().get_stage()
            or not omni.timeline.get_timeline_interface().is_stopped()):
        raise ValueError("Commissioning requires the current Kit stage and a stopped timeline")
    ids = tuple(approved_ids)
    if not ids or len(ids) != len(set(ids)) or not set(ids) <= ROLES.keys():
        raise ValueError("Explicit nonempty, unique fleet IDs required")
    if _session is not None:
        raise RuntimeError("Fleet controls are already installed")
    session = _Commissioning(stage, ids)
    stage.GetSessionLayer().subLayerPaths.insert(0, session.layer.identifier)
    try:
        with Usd.EditContext(stage, session.layer):
            for name in ids:
                record = stage.GetPrimAtPath(f"{ROOT}/{name}")
                if not record or record.GetAttribute("warehouse:role").Get() != ROLES[name]:
                    raise ValueError(f"Missing or incorrect role for {name}")
                if record.GetAttribute("warehouse:dispatchReady").Get() is not True:
                    raise ValueError(f"{name} is not dispatchReady")
                ns = record.GetAttribute("warehouse:rosNamespace").Get()
                targets = record.GetRelationship("warehouse:robot").GetTargets()
                expected = record.GetPath() if ROLES[name] == "pallet" else record.GetPath().AppendChild("Robot")
                if ns != "/" + name.lower() or targets != [expected]:
                    raise ValueError(f"Invalid fleet binding for {name}")
                robot = stage.GetPrimAtPath(targets[0])
                chassis = robot.GetChild("Chassis" if ROLES[name] == "pallet" else "chassis_link") if robot else None
                if not robot or not robot.IsActive() or not robot.IsLoaded() or not chassis or not chassis.HasAPI(UsdPhysics.RigidBodyAPI):
                    raise ValueError(f"Load and verify the physical chassis for {name}")
                if ROLES[name] == "pallet":
                    path = str(record.GetPath()) + "/Control"
                    if stage.GetPrimAtPath(path):
                        raise ValueError(f"Control graph already exists: {path}")
                    _forklift(path, robot, ns)
                    session.gates[path] = CommandGate(timeout=COMMAND_TIMEOUT)
                else:
                    _carter(robot, ns, ROLES[name])
        for gate in session.gates.values():
            gate.arm(True)
        _session = session
        return session
    except Exception:
        session.close()
        raise
