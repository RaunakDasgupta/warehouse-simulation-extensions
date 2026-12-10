"""Meter-unit rear-steered forklift articulation and wheel command conversion."""

import math

from pxr import Gf, Usd, UsdGeom, UsdPhysics

FRONT_Y = -0.8138249
WHEELBASE = 1.3937475
REAR_RADIUS = 0.1578989
MAX_STEERING = math.radians(60)
WHEELS = (
    ("SM_Forklift_BackWheel_B01_01", (0.0076359, 0.5799226, 0.1580353), REAR_RADIUS, 0.1363252),
    ("SM_Forklift_LeadWheelsFrontLeft_B01_01", (0.4989972, -0.9101160, 0.0782947), 0.0782008, 0.1251167),
    ("SM_Forklift_LeadWheelsFrontRight_B01_01", (-0.4936281, -0.9101160, 0.0782947), 0.0782008, 0.1251167),
    ("SM_Forklift_LeadWheelsBackLeft_B01_01", (0.4989972, -0.7175338, 0.0782947), 0.0782008, 0.1251167),
    ("SM_Forklift_LeadWheelsBackRight_B01_01", (-0.4936281, -0.7175338, 0.0782947), 0.0782008, 0.1251167),
)


def rear_drive(linear, angular):
    """Convert front-axle base_link twist into rear steering radians and wheel rad/s."""
    if not all(math.isfinite(v) for v in (linear, angular)):
        raise ValueError("cmd_vel must contain finite values")
    if abs(linear) < 1e-6:
        if abs(angular) > 1e-6:
            raise ValueError("Rear-steered forklift cannot rotate in place")
        return 0.0, 0.0
    steering = math.atan(-WHEELBASE * angular / linear)
    if abs(steering) > MAX_STEERING + 1e-9:
        raise ValueError("cmd_vel exceeds the forklift's 60-degree steering limit")
    return steering, linear / (REAR_RADIUS * math.cos(steering))


def _position(center):
    x, y, z = center
    return Gf.Vec3d(-y + FRONT_Y, x, z)


def _body(stage, path, position, mass, inertia):
    body = UsdGeom.Xform.Define(stage, path)
    body.AddTranslateOp().Set(position)
    body.AddOrientOp().Set(Gf.Quatf(1))
    UsdPhysics.RigidBodyAPI.Apply(body.GetPrim())
    api = UsdPhysics.MassAPI.Apply(body.GetPrim())
    api.CreateMassAttr(mass)
    api.CreateDiagonalInertiaAttr(Gf.Vec3f(*inertia))
    return body.GetPrim()


def _visual(stage, path, source, center, keep):
    prim = stage.DefinePrim(path, "Xform")
    prim.GetReferences().AddReference(source, "/World")
    transform = Gf.Matrix4d(1).SetScale(0.01)
    transform *= Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), 90))
    transform.SetTranslateOnly(-center)
    UsdGeom.Xformable(prim).MakeMatrixXform().Set(transform)
    for child in list(stage.GetPrimAtPath(path + "/Geometry").GetChildren()):
        if not keep(child.GetName()):
            child.SetActive(False)
    return prim


def _joint(stage, name, parent, child, anchor_parent, axis):
    joint = UsdPhysics.RevoluteJoint.Define(stage, "/Forklift/Joints/" + name)
    joint.CreateBody0Rel().SetTargets([parent])
    joint.CreateBody1Rel().SetTargets([child])
    joint.CreateLocalPos0Attr(Gf.Vec3f(*anchor_parent))
    joint.CreateLocalPos1Attr(Gf.Vec3f(0))
    joint.CreateAxisAttr(axis)
    joint.CreateCollisionEnabledAttr(False)
    return joint


def build_rig(stage, source):
    """Author a reusable +X-forward articulation; original meshes stay referenced."""
    from pxr import PhysxSchema

    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    root = UsdGeom.Xform.Define(stage, "/Forklift").GetPrim()
    stage.SetDefaultPrim(root)
    UsdPhysics.ArticulationRootAPI.Apply(root)
    articulation = PhysxSchema.PhysxArticulationAPI.Apply(root)
    articulation.CreateEnabledSelfCollisionsAttr(False)
    articulation.CreateSolverPositionIterationCountAttr(32)
    articulation.CreateSolverVelocityIterationCountAttr(4)
    articulation.CreateSleepThresholdAttr(0)
    root.SetCustomDataByKey("warehouse:physicsRig", 1)
    root.SetCustomDataByKey("warehouse:sourceVisual", source)
    chassis = _body(stage, "/Forklift/Chassis", Gf.Vec3d(-FRONT_Y, 0, 0), 1000, (600, 700, 400))
    UsdPhysics.MassAPI(chassis).CreateCenterOfMassAttr(Gf.Vec3f(-0.3, 0, 0.5))
    wheel_names = {item[0] for item in WHEELS} | {"SM_Forklift_BackWheelbase_B01_01"}
    _visual(stage, "/Forklift/Chassis/Visuals", source, Gf.Vec3d(-FRONT_Y, 0, 0),
            lambda name: name not in wheel_names)
    for prim in Usd.PrimRange(stage.GetPrimAtPath("/Forklift/Chassis/Visuals")):
        if prim.IsA(UsdGeom.Mesh) and prim.GetName() != "SM_Forklift_Lift_B01_01":
            UsdPhysics.CollisionAPI.Apply(prim)
            UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr("convexHull")
            PhysxSchema.PhysxCollisionAPI.Apply(prim).CreateContactOffsetAttr(0.003)
    # A hull of the combined mast/fork mesh bridges the tires and grounds the truck.
    for side in (-1, 1):
        fork = UsdGeom.Cube.Define(stage, f"/Forklift/Chassis/ForkCollider{'Left' if side > 0 else 'Right'}")
        fork.CreateSizeAttr(1)
        fork.AddTranslateOp().Set(Gf.Vec3d(0.75, side * 0.49, 0.0425))
        fork.AddScaleOp().Set(Gf.Vec3f(1.1, 0.12, 0.055))
        fork.CreateVisibilityAttr("invisible")
        UsdPhysics.CollisionAPI.Apply(fork.GetPrim())
        PhysxSchema.PhysxCollisionAPI.Apply(fork.GetPrim()).CreateContactOffsetAttr(0.003)
    material = UsdPhysics.MaterialAPI.Apply(stage.DefinePrim("/Forklift/TireMaterial", "Material"))
    material.CreateStaticFrictionAttr(1)
    material.CreateDynamicFrictionAttr(0.9)
    material.CreateRestitutionAttr(0)
    rear_position = _position(WHEELS[0][1])
    # The rear steering axis passes through the rear tire center.
    _body(stage, "/Forklift/Steering", Gf.Vec3d(-FRONT_Y, 0, 0) + rear_position, 15, (0.1, 0.1, 0.1))
    _visual(stage, "/Forklift/Steering/Visuals", source,
            Gf.Vec3d(-FRONT_Y, 0, 0) + rear_position,
            lambda name: name == "SM_Forklift_BackWheelbase_B01_01")
    steering = _joint(stage, "Steering", "/Forklift/Chassis", "/Forklift/Steering", rear_position, "Z")
    steering.CreateLowerLimitAttr(-60)
    steering.CreateUpperLimitAttr(60)
    drive = UsdPhysics.DriveAPI.Apply(steering.GetPrim(), "angular")
    drive.CreateTypeAttr("force")
    drive.CreateStiffnessAttr(2000)
    drive.CreateDampingAttr(200)
    drive.CreateMaxForceAttr(500)
    drive.CreateTargetPositionAttr(0)
    for index, (name, center, radius, _) in enumerate(WHEELS):
        position = _position(center)
        link = "/Forklift/" + ("RearWheel" if index == 0 else f"LoadWheel{index}")
        _body(stage, link, Gf.Vec3d(-FRONT_Y, 0, 0) + position, 25 if index == 0 else 8,
              (0.2, 0.32, 0.2) if index == 0 else (0.02, 0.025, 0.02))
        _visual(stage, link + "/Visuals", source, Gf.Vec3d(-FRONT_Y, 0, 0) + position,
                lambda candidate, name=name: candidate == name)
        tire = UsdGeom.Sphere.Define(stage, link + "/Collider")
        tire.CreateRadiusAttr(radius)
        tire.CreateVisibilityAttr("invisible")
        UsdPhysics.CollisionAPI.Apply(tire.GetPrim())
        contact = PhysxSchema.PhysxCollisionAPI.Apply(tire.GetPrim())
        contact.CreateContactOffsetAttr(0.004)
        contact.CreateRestOffsetAttr(0.001)
        tire.GetPrim().CreateRelationship("material:binding:physics").SetTargets([material.GetPath()])
        parent = "/Forklift/Steering" if index == 0 else "/Forklift/Chassis"
        joint = _joint(stage, "RearDrive" if index == 0 else f"Load{index}", parent, link,
                       Gf.Vec3d(0) if index == 0 else position, "Y")
        if index == 0:
            drive = UsdPhysics.DriveAPI.Apply(joint.GetPrim(), "angular")
            drive.CreateTypeAttr("force")
            drive.CreateStiffnessAttr(0)
            drive.CreateDampingAttr(250)
            drive.CreateMaxForceAttr(600)
            drive.CreateTargetVelocityAttr(0)
    return root
