"""Fresh headless process; compose just one fleet prim in a disposable stage."""
import math
import os
from pathlib import Path
import sys
import time
import traceback
import types
from wheel_common import RUN, TOPIC, save
from isaacsim import SimulationApp

HERE = Path(__file__).resolve().parent
ROOT = "/World/Fleet/Vehicles/AGV_01"
app = SimulationApp({"headless": True, "width": 64, "height": 64, "multi_gpu": False,
                     "disable_viewport_updates": True, "extra_args": [
                         "--/app/settings/persistent=false", "--/app/extensions/registryEnabled=false",
                         "--/crashreporter/skipOldDumpUpload=true", "--/app/file/ignoreUnsavedStage=true",
                         "--/app/omni.graph.scriptnode/enable_opt_in=false",
                         "--enable", "isaacsim.ros2.nodes", "--enable", "isaacsim.ros2.bridge", "--enable", "omni.graph.scriptnode",
                         "--enable", "omni.graph.action", "--enable", "isaacsim.core.nodes",
                         "--enable", "isaacsim.robot.wheeled_robots.nodes", "--enable", "isaacsim.sensors.physics.nodes"]},
                    experience=os.path.join(os.environ["EXP_PATH"], "isaacsim.exp.base.python.kit"))


def run():
    import omni.graph.core as og
    import omni.physics.tensors as tensors
    import omni.timeline
    import omni.usd
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

    # Load the real control code without the package __init__, which imports the UI extension (omni.ui, PhysX Fabric).
    package = types.ModuleType("forklift_nav2")
    package.__path__ = [str(HERE.parents[2] / "warehouse.vehicles" / "forklift_nav2")]
    sys.modules["forklift_nav2"] = package
    from forklift_nav2.fleet_control import commission_fleet_controls

    ctx = omni.usd.get_context()
    ctx.new_stage()
    stage = ctx.get_stage()
    stage.SetEditTarget(stage.GetSessionLayer())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    usd = HERE.parents[1] / "Final_Assembly.usd"
    rig = stage.DefinePrim(ROOT)
    rig.GetReferences().AddReference(str(usd), ROOT)
    if not rig.HasAPI(UsdPhysics.ArticulationRootAPI):
        raise RuntimeError("real referenced articulation is missing")
    graphs = [str(p.GetPath()) for p in stage.Traverse() if p.GetTypeName() == "OmniGraph"]
    if graphs != [ROOT + "/Telemetry"]:
        raise RuntimeError(f"unexpected fixture graphs: {graphs}")
    for n in ("RayRead", "Scan", "MountTF", "MountPose", "MapTF"):
        stage.GetPrimAtPath(ROOT + "/Telemetry/" + n).SetActive(False)
    # Node prims keep running whatever their active flag, so the dropped lidar mount must point at a prim that exists
    # (otherwise the graph logs a warning every tick and the simulation crawls).
    stage.GetPrimAtPath(ROOT + "/Telemetry/MountPose").GetRelationship("inputs:targetPrims").SetTargets([Sdf.Path(ROOT + "/Chassis")])
    # The fleet lidar's physics sensor crashes this headless build natively inside the PhysX step (isaacsim.sensors.experimental.physics);
    # the wheel check does not use it, so it is dropped together with its graph nodes.
    stage.GetPrimAtPath(ROOT + "/Chassis/FleetScan").SetActive(False)
    UsdPhysics.Scene.Define(stage, "/WheelPhysics")
    box = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render", "proxy"])
    bounds = box.ComputeWorldBound(stage.GetPrimAtPath(ROOT + "/RearWheel/Collider")).ComputeAlignedRange()
    center = bounds.GetMidpoint()
    floor = UsdGeom.Cube.Define(stage, "/WheelFloor")
    floor.CreateSizeAttr(1.)
    floor.AddTranslateOp().Set(Gf.Vec3d(center[0], center[1], bounds.GetMin()[2] - .051))
    floor.AddScaleOp().Set(Gf.Vec3f(12., 12., .1))
    UsdPhysics.CollisionAPI.Apply(floor.GetPrim())
    save("fixture", source=str(usd), referenced_prim=ROOT, graphs=graphs, floor_top_z=bounds.GetMin()[2]-.001,
         floor_size_m=[12,12], private_cmd_topic=TOPIC, dropped="scan, map and mount TF; no fleet or dispatch")
    # Bench-only approval in the anonymous session; never modify the fleet record on disk.
    rig.GetAttribute("warehouse:dispatchReady").Set(True)
    handle = commission_fleet_controls(stage, ["AGV_01"])
    og.Controller.set(og.Controller.attribute(ROOT + "/Control/Twist.inputs:topicName"), TOPIC)
    tl = omni.timeline.get_timeline_interface()
    # The private stage is authored after PhysX attached to the empty new stage, so attach it again now that it is complete.
    import omni.physx
    from pxr import UsdUtils
    stage_id = UsdUtils.StageCache.Get().GetId(stage).ToLongInt()
    simulation = omni.physx.get_physx_simulation_interface()
    simulation.attach_stage(stage_id)
    app.update()
    save("physx_attached", stage_id=stage_id, attached=simulation.get_attached_stage())
    tl.play()
    dt = 1 / 60.

    def step():
        # Kit's own PhysX stepping does not run for this private headless stage, so drive the attached stage explicitly.
        simulation.simulate(dt, tl.get_current_time())
        simulation.fetch_results()
        app.update()

    for _ in range(90):
        step()
    sim = tensors.create_simulation_view("numpy")
    art = sim.create_articulation_view(ROOT)
    if art.count != 1:
        raise RuntimeError("expected one active PhysX articulation")
    idx = list(art.shared_metatype.dof_names).index("RearDrive")
    def read():
        return (float(art.get_dof_positions()[0, idx]), float(art.get_dof_velocities()[0, idx]),
                art.get_root_transforms()[0,:3].tolist())
    q0, v0, p0 = read()
    if not all(math.isfinite(x) for x in [q0,v0,*p0]) or abs(v0) > .05:
        raise RuntimeError(f"not stationary before command: {v0} rad/s")
    save("baseline", joint="RearDrive", position_rad=q0, velocity_rad_s=v0, root_m=p0)
    peak = dq = 0.
    seen = {"twist_x": 0., "wheel_cmd": 0., "armed": None, "timeline_s_baseline": tl.get_current_time(), "playing": tl.is_playing(),
            "physx_attached": simulation.get_attached_stage() == stage_id}
    twist_attr = og.Controller.attribute(ROOT + "/Control/Twist.outputs:linearVelocity")
    wheel_attr = og.Controller.attribute(ROOT + "/Control/Drive.outputs:wheel")
    deadline = time.monotonic() + 18
    while not (RUN / "ros.json").exists():
        if time.monotonic() > deadline:
            raise TimeoutError("no complete external command/observation within 18 s")
        step()
        q, v, p = read()
        if not all(math.isfinite(x) for x in [q,v,*p]) or math.dist(p,p0) > .65:
            raise RuntimeError("invalid or out-of-envelope articulation pose")
        if (RUN / "pulse.json").exists():
            peak, dq = max(peak, abs(v)), max(dq, abs(q-q0))
            seen["twist_x"] = max(seen["twist_x"], abs(twist_attr.get()[0]))
            wheel = wheel_attr.get()
            seen["wheel_cmd"] = max(seen["wheel_cmd"], abs(float(wheel[0])) if wheel is not None and len(wheel) else 0.)
            seen["armed"] = [g.armed for g in sys.modules["forklift_nav2.fleet_control"]._session.gates.values()]
            seen["target_peak"] = max(seen.get("target_peak", 0.), float(abs(art.get_dof_velocity_targets()[0]).max()))
            seen.setdefault("q_values", set()).add(round(q, 9))
            seen.setdefault("z_values", set()).add(round(p[2], 9))
        elif abs(q-q0) > .03 or math.dist(p,p0) > .015:
            raise RuntimeError("articulation drifting before command")
        time.sleep(.005)
    q, v, p = read()
    seen["q_values"], seen["z_values"] = len(seen.get("q_values", ())), len(seen.get("z_values", ()))  # distinct readings: 1 means nothing was simulated
    seen["timeline_s_end"] = tl.get_current_time()
    seen["rear_drive_target"] = [float(x) for x in art.get_dof_velocity_targets()[0]]
    moved = math.dist(p[:2], p0[:2])
    save("kit", passed=peak > .1 and dq > .1 and .015 < moved < .5 and abs(v) < .1,
         peak_rad_s=peak, peak_joint_excursion_rad=dq, final_rad_s=v, chassis_displacement_m=moved, command_path=seen)
    tl.stop()
    app.update()
    handle.close()


try:
    run()
except BaseException as exc:
    traceback.print_exc()
    save("kit", passed=False, error=str(exc))
finally:
    app.close()
