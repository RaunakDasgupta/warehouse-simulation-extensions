"""Session-only ROS2 Action Graph; Nav2, not this graph, plans the route."""

import math

import omni.graph.core as og
from pxr import Sdf, Usd

from .control import CommandGate, wheel_command

_owner = None


def receive(db, precision=False):
    try:
        if precision != (getattr(_owner, "dock_guard", None) is not None):
            if any(abs(value) > 1e-8 for value in (*db.inputs.linear, *db.inputs.angular)):
                raise ValueError("Velocity source does not own the active navigation phase")
            db.outputs.execOut = og.ExecutionAttributeState.ENABLED
            return True
        _owner.gate.receive(db.inputs.linear, db.inputs.angular, _owner.owner._timeline.get_current_time())
    except ValueError as error:
        _owner.gate.arm(False)
        _owner.owner.graph_error(error)
    db.outputs.execOut = og.ExecutionAttributeState.ENABLED
    return True


def receive_precision(db):
    return receive(db, precision=True)


def drive(db):
    owner = _owner.owner
    motion = owner._motion
    db.outputs.steering = [0.0]
    db.outputs.wheel = [0.0]
    db.outputs.execOut = og.ExecutionAttributeState.ENABLED
    velocity, yaw_rate = 0.0, 0.0
    try:
        pose = motion.pose()
        if not all(math.isfinite(value) for value in pose):
            raise ValueError("Measured forklift pose is not finite")
        velocity, yaw_rate = _owner.gate.twist(owner._timeline.get_current_time())
        guard = getattr(_owner, "dock_guard", None)
        if guard is not None:
            guard.sweep(pose, velocity, yaw_rate)
    except (ValueError, RuntimeError, IndexError, AssertionError) as error:
        _owner.gate.arm(False)
        owner.graph_error(error)
        return True
    steering, wheel = wheel_command(velocity, yaw_rate)
    db.outputs.steering = [steering]
    db.outputs.wheel = [wheel]
    now = owner._timeline.get_current_time()
    db.outputs.position = [pose[0], pose[1], 0.0]
    db.outputs.orientation = [0.0, 0.0, math.sin(pose[2] / 2), math.cos(pose[2] / 2)]
    linear, angular = [0.0] * 3, [0.0] * 3
    if _owner.previous is not None and now > _owner.previous[0]:
        then, before = _owner.previous
        delta = now - then
        vx, vy = (pose[0] - before[0]) / delta, (pose[1] - before[1]) / delta
        cosine, sine = math.cos(pose[2]), math.sin(pose[2])
        linear = [cosine * vx + sine * vy, -sine * vx + cosine * vy, 0.0]
        angular[2] = ((pose[2] - before[2] + math.pi) % (2 * math.pi) - math.pi) / delta
    _owner.previous = now, pose
    db.outputs.linear = linear
    db.outputs.angular = angular
    db.outputs.stamp = now
    return True


class ActionGraph:
    path = "/ForkliftAGVNav2Graph"

    def __init__(self, owner):
        global _owner
        if _owner is not None:
            raise RuntimeError("A forklift Nav2 Action Graph already owns the wheel controller")
        self.owner, self.stage = owner, owner._map_stage
        self.gate, self.previous = CommandGate(), None
        self.dock_guard = None
        if self.stage.GetPrimAtPath(self.path):
            raise ValueError(f"Graph path already exists: {self.path}")
        self.layer = Sdf.Layer.CreateAnonymous("forklift-nav2-action-graph.usda")
        self.stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        try:
            with Usd.EditContext(self.stage, self.layer):
                self._build()
            _owner = self
        except Exception:
            self.close()
            raise

    def _build(self):
        keys = og.Controller.Keys
        prefix = "isaacsim.ros2.bridge."
        graph, nodes, _, _ = og.Controller.edit(
            {"graph_path": self.path, "evaluator_name": "execution"},
            {keys.CREATE_NODES: [
                ("Tick", "omni.graph.action.OnPlaybackTick"),
                ("Context", prefix + "ROS2Context"),
                ("Twist", prefix + "ROS2SubscribeTwist"),
                ("Receive", "omni.graph.scriptnode.ScriptNode"),
                ("PrecisionTwist", prefix + "ROS2SubscribeTwist"),
                ("PrecisionReceive", "omni.graph.scriptnode.ScriptNode"),
                ("Drive", "omni.graph.scriptnode.ScriptNode"),
                ("Steering", "isaacsim.core.nodes.IsaacArticulationController"),
                ("RearWheel", "isaacsim.core.nodes.IsaacArticulationController"),
                ("Odom", prefix + "ROS2PublishOdometry"),
                ("BaseTF", prefix + "ROS2PublishRawTransformTree"),
                ("MapTF", prefix + "ROS2PublishRawTransformTree"),
                ("Clock", prefix + "ROS2PublishClock"),
                ("Joints", prefix + "ROS2PublishJointState"),
            ]},
        )
        by_name = {node.get_prim_path().rsplit("/", 1)[-1]: node for node in nodes}
        for node, name, data_type in [
            ("Receive", "inputs:linear", "double3"), ("Receive", "inputs:angular", "double3"),
            ("PrecisionReceive", "inputs:linear", "double3"),
            ("PrecisionReceive", "inputs:angular", "double3"),
            ("Drive", "outputs:steering", "double[]"), ("Drive", "outputs:wheel", "double[]"),
            ("Drive", "outputs:position", "double3"),
            ("Drive", "outputs:orientation", og.Type(og.BaseDataType.DOUBLE, 4, 0, og.AttributeRole.QUATERNION)),
            ("Drive", "outputs:linear", "double3"), ("Drive", "outputs:angular", "double3"),
            ("Drive", "outputs:stamp", "double"),
        ]:
            port = (og.AttributePortType.OUTPUT if name.startswith("outputs:")
                    else og.AttributePortType.INPUT)
            created = og.Controller.create_attribute(by_name[node], name, data_type, port)
            if not created.is_valid():
                raise RuntimeError(f"Failed to create Action Graph attribute: {node}.{name}")
        links = [
            ("Tick.outputs:tick", "Twist.inputs:execIn"),
            ("Twist.outputs:execOut", "Receive.inputs:execIn"),
            ("Twist.outputs:linearVelocity", "Receive.inputs:linear"),
            ("Twist.outputs:angularVelocity", "Receive.inputs:angular"),
            ("Tick.outputs:tick", "PrecisionTwist.inputs:execIn"),
            ("PrecisionTwist.outputs:execOut", "PrecisionReceive.inputs:execIn"),
            ("PrecisionTwist.outputs:linearVelocity", "PrecisionReceive.inputs:linear"),
            ("PrecisionTwist.outputs:angularVelocity", "PrecisionReceive.inputs:angular"),
            ("Tick.outputs:tick", "Drive.inputs:execIn"),
            ("Drive.outputs:steering", "Steering.inputs:positionCommand"),
            ("Drive.outputs:wheel", "RearWheel.inputs:velocityCommand"),
        ]
        values = [
            ("Receive.inputs:script", "from forklift_nav2.graph import receive as compute"),
            ("PrecisionReceive.inputs:script", "from forklift_nav2.graph import receive_precision as compute"),
            ("Drive.inputs:script", "from forklift_nav2.graph import drive as compute"),
            ("Steering.inputs:robotPath", self.owner._forklift),
            ("RearWheel.inputs:robotPath", self.owner._forklift),
            ("Steering.inputs:jointNames", ["Steering"]),
            ("RearWheel.inputs:jointNames", ["RearDrive"]),
            ("Twist.inputs:topicName", "/forklift_agv/cmd_vel"),
            ("Twist.inputs:queueSize", 1),
            ("PrecisionTwist.inputs:topicName", "/forklift_agv/docking/cmd_vel"),
            ("PrecisionTwist.inputs:queueSize", 1),
            ("Odom.inputs:topicName", "/forklift_agv/odom"),
            ("Odom.inputs:odomFrameId", "forklift_agv/odom"),
            ("Odom.inputs:chassisFrameId", "forklift_agv/base_link"),
            ("Odom.inputs:publishRawVelocities", True),
            ("BaseTF.inputs:parentFrameId", "forklift_agv/odom"),
            ("BaseTF.inputs:childFrameId", "forklift_agv/base_link"),
            ("MapTF.inputs:parentFrameId", "forklift_agv/map"),
            ("MapTF.inputs:childFrameId", "forklift_agv/odom"),
            ("Joints.inputs:topicName", "/forklift_agv/joint_states"),
            ("Joints.inputs:targetPrim", [Sdf.Path(self.owner._forklift)]),
            ("Clock.inputs:topicName", "/clock"),
        ]
        for name in ("Twist", "PrecisionTwist", "Odom", "BaseTF", "MapTF", "Clock", "Joints"):
            links.append(("Context.outputs:context", name + ".inputs:context"))
        for name in ("Steering", "RearWheel", "Odom", "BaseTF", "MapTF", "Clock", "Joints"):
            links.append(("Drive.outputs:execOut", name + ".inputs:execIn"))
        for name in ("Odom", "BaseTF", "MapTF", "Clock", "Joints"):
            links.append(("Drive.outputs:stamp", name + ".inputs:timeStamp"))
        for source, target in (
            ("position", "Odom.inputs:position"), ("orientation", "Odom.inputs:orientation"),
            ("linear", "Odom.inputs:linearVelocity"), ("angular", "Odom.inputs:angularVelocity"),
            ("position", "BaseTF.inputs:translation"), ("orientation", "BaseTF.inputs:rotation"),
        ):
            links.append(("Drive.outputs:" + source, target))
        def attribute(path):
            node, name = path.split(".", 1)
            value = og.Controller.attribute(f"{self.path}/{node}.{name}")
            if not value.is_valid():
                raise RuntimeError(f"Action Graph attribute is unavailable: {self.path}/{node}.{name}")
            return value

        og.Controller.edit(graph, {
            keys.CONNECT: [(attribute(source), attribute(target)) for source, target in links],
            keys.SET_VALUES: [(attribute(path), value) for path, value in values],
        })

    def close(self):
        global _owner
        self.gate.arm(False)
        if _owner is self:
            _owner = None
        if self.stage:
            paths = self.stage.GetSessionLayer().subLayerPaths
            if self.layer.identifier in paths:
                paths.remove(self.layer.identifier)
