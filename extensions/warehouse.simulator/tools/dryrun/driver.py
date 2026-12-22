"""Dry run, Kit side. Runs inside the real Isaac Sim app with the warehouse extensions enabled: initializes a run, presses Start, then watches the
fleet carry the demo orders from spawn to dispatch and writes a log (one JSON line every 2 s) and a summary. Nothing here drives a robot: the
Simulator, FMS and Vehicles extensions do, exactly as they do for an operator. Started by tools/dryrun/run.py.

Environment: DRYRUN_OUT (log path), DRYRUN_SECONDS (wall-clock limit), SHOT_HEARTBEAT (touched every frame so the launcher knows we are alive),
DRYRUN_REPLENISH (replenishments to ask the ledger for at Start), DRYRUN_TROLLEY (order codes for one trolley), DRYRUN_PROBE (1: Nav2 probes)."""
import asyncio
import json
import math
import os
import time
import traceback
from pathlib import Path

import omni.kit.app
import omni.timeline
import omni.usd

OUT = Path(os.environ["DRYRUN_OUT"])
LIMIT = float(os.environ.get("DRYRUN_SECONDS", "1800"))
LIVE = {"planned", "placed", "in_transit"}
STALL_SECONDS = 240  # wall seconds with a vehicle waiting and nothing moving: a deadlock, so the run stops with a problem, not at the limit
events = []


def beat():
    path = os.environ.get("SHOT_HEARTBEAT")
    if path:
        Path(path).touch()


def log(kind, **values):
    row = {"t": round(time.monotonic() - START, 1), "kind": kind, **values}
    events.append(row)
    with OUT.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, default=str) + "\n")


STEP = {"last": None, "max": 0.0, "drive": None, "drive_max": 0.0, "stall": 0, "stall_max": 0, "wall": None, "wall_max": 0.0,
        "wall_at": None}


JUMP = {}


def jumps():
    """Largest one-frame move of each AMR chassis (PhysX pose). Driving moves at most 2 m/s x 1/30 s = 0.067 m a frame, so a bigger
    one is a teleport or a solver kick, not the slow slide of a parked AMR (dry runs after WS.5)."""
    from omni.physx import get_physx_interface

    for vehicle in ("AMR_01", "AMR_02", "AMR_03"):
        try:
            x, y, _ = get_physx_interface().get_rigidbody_transformation(f"/World/Fleet/Vehicles/{vehicle}/Robot/chassis_link")["position"]
        except Exception:
            continue
        last = JUMP.get(vehicle)
        step = math.dist((x, y), last[0]) if last else 0.0
        best = last[1] if last else [0.0, None]
        JUMP[vehicle] = ((x, y), [round(step, 3), round(time.monotonic() - START, 1)] if step > best[0] else best)


def drive_clock():
    """The simulation time a forklift's drive graph last read (its command-timeout clock), or None."""
    try:
        import omni.graph.core as og
        from forklift_nav2 import fleet_control

        graph = next(iter(fleet_control._session.gates))
        return og.Controller.get(og.Controller.attribute(f"{graph}/Time.outputs:simulationTime"))
    except Exception:
        return None


async def frames(count):
    """Wait count frames. While playing, measure per frame: timeline step, drive-clock step, frames the drive clock stood still, wall time."""
    app = omni.kit.app.get_app()
    timeline = omni.timeline.get_timeline_interface()
    for _ in range(count):
        await app.next_update_async()
        beat()
        wall = time.monotonic()
        now = timeline.get_current_time() if timeline.is_playing() else None
        drive = drive_clock() if now is not None else None
        if now is not None and STEP["last"] is not None:
            STEP["max"] = max(STEP["max"], now - STEP["last"])
            if wall - STEP["wall"] > STEP["wall_max"]:  # when, so a long frame can be matched with the log (or the PC sleeping)
                STEP["wall_max"], STEP["wall_at"] = wall - STEP["wall"], round(wall - START, 1)
            if drive is not None and STEP["drive"] is not None:
                jump = drive - STEP["drive"]
                STEP["stall"] = STEP["stall"] + 1 if jump == 0 else 0
                STEP["stall_max"] = max(STEP["stall_max"], STEP["stall"])
                STEP["drive_max"] = max(STEP["drive_max"], jump)
                if jump > 0.3:  # past most of the 0.5 s command timeout in one frame
                    log("clock_jump", drive=round(drive, 3), drive_step=round(jump, 3), timeline_step=round(now - STEP["last"], 3),
                        wall_step=round(wall - STEP["wall"], 2), timeline=round(now, 3))
        if now is not None:
            jumps()
        STEP["last"], STEP["wall"] = now, wall
        if drive is not None:
            STEP["drive"] = drive


async def until(test, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = test()
        if value:
            return value
        await frames(30)
    raise TimeoutError(f"timed out after {seconds:.0f} s waiting for {what}")


class Occupancy:
    """The Nav2 map the fleet plans on: is a point inside an obstacle, and how far to the nearest one."""

    def __init__(self, yaml_path):
        import yaml
        from PIL import Image

        meta = yaml.safe_load(Path(yaml_path).read_text(encoding="utf-8"))
        self.resolution, self.origin = float(meta["resolution"]), meta["origin"]
        image = Image.open(Path(yaml_path).parent / meta["image"]).convert("L")
        self.width, self.height, self.pixels = image.width, image.height, image.load()

    def cell(self, x, y):
        return int((x - self.origin[0]) / self.resolution), self.height - 1 - int((y - self.origin[1]) / self.resolution)

    def blocked(self, x, y, radius=0.0):
        cx, cy = self.cell(x, y)
        reach = int(radius / self.resolution)
        for dx in range(-reach, reach + 1, 2):
            for dy in range(-reach, reach + 1, 2):
                px, py = cx + dx, cy + dy
                if 0 <= px < self.width and 0 <= py < self.height and self.pixels[px, py] < 100 and dx * dx + dy * dy <= reach * reach:
                    return True
        return False


def yaws(stage, sim):
    """Heading in degrees of each chassis (its +X axis in the world), read from PhysX like the positions (USD may lag the simulation)."""
    from omni.physx import get_physx_interface
    from forklift_nav2.fleet_roster import roster

    result = {}
    for row in roster(stage):
        try:
            pose = get_physx_interface().get_rigidbody_transformation(row.target + ("/Chassis" if row.role == "pallet" else "/chassis_link"))
            x, y, z, w = (float(v) for v in pose["rotation"])
            if pose.get("ret_val", True):
                result[row.name] = round(math.degrees(math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))), 1)
        except Exception:
            continue
    return result


def floor_under():
    """What each vehicle stands on: its chassis height and the colliders a ray straight down from 1 m above it meets (its own parts
    left out). Runs 11 and 12: parked Carters crept, and the scene file has no collision-enabled floor at AUTOSTORE_OUT."""
    from omni.physx import get_physx_interface, get_physx_scene_query_interface

    out = {}
    for vehicle in ("AGV_01", "AGV_02", "AMR_01", "AMR_02", "AMR_03"):
        record = f"/World/Fleet/Vehicles/{vehicle}"
        chassis = record + ("/Chassis" if vehicle.startswith("AGV") else "/Robot/chassis_link")
        try:
            pose = get_physx_interface().get_rigidbody_transformation(chassis)
            x, y, z = pose["position"]
            hits = []

            def report(hit):
                if not hit.collision.startswith(record):
                    hits.append([hit.collision[-70:], round(getattr(hit.position, "z", None) if hasattr(hit.position, "z") else hit.position[2], 3)])
                return len(hits) < 4
            get_physx_scene_query_interface().raycast_all((x, y, z + 1.0), (0, 0, -1), 4.0, report)
            out[vehicle] = [round(z, 3), hits or "nothing within 3 m below"]
        except Exception as error:
            out[vehicle] = f"{type(error).__name__}: {error}"[:120]
    return out


def amr_physics():
    """Why parked AMRs slide with a zero command (runs 1-3 after WS.5: metres in an hour, backwards along their heading, wheels still).
    Per AMR, from the live stage: each drive and caster wheel's gap to the floor (mm; below 0 is pressed into it, well above 0 carries
    no weight), the friction its collider gets, the wheel and caster joint drives, and the body masses. Read only."""
    from omni.physx import get_physx_interface, get_physx_scene_query_interface
    from pxr import PhysxSchema, Usd, UsdGeom, UsdPhysics, UsdShade

    stage, physx, query = omni.usd.get_context().get_stage(), get_physx_interface(), get_physx_scene_query_interface()
    out = {}
    for vehicle in ("AMR_01", "AMR_02", "AMR_03"):
        base = f"/World/Fleet/Vehicles/{vehicle}/Robot"
        try:
            robot, row = stage.GetPrimAtPath(base), {"wheels": {}, "joints": {}, "mass": {}}
            look = base + "/chassis_link/WarehouseCarter"
            for prim in Usd.PrimRange(robot):
                path = str(prim.GetPath())
                if path.startswith(look):
                    continue
                if prim.HasAPI(UsdPhysics.MassAPI) and UsdPhysics.MassAPI(prim).GetMassAttr().Get():
                    row["mass"][prim.GetName()] = round(UsdPhysics.MassAPI(prim).GetMassAttr().Get(), 1)
                if prim.IsA(UsdPhysics.RevoluteJoint) and prim.IsActive():
                    drive = UsdPhysics.DriveAPI.Get(prim, "angular")
                    friction = PhysxSchema.PhysxJointAPI(prim).GetJointFrictionAttr().Get() if prim.HasAPI(PhysxSchema.PhysxJointAPI) else None
                    row["joints"][prim.GetName()] = [drive.GetTypeAttr().Get(), drive.GetStiffnessAttr().Get(), drive.GetDampingAttr().Get(),
                                                     drive.GetMaxForceAttr().Get(), friction] if drive else ["no drive", friction]
            for wheel in ("wheel_left", "wheel_right", "caster_wheel_left", "caster_wheel_right"):
                prim = stage.GetPrimAtPath(f"{base}/{wheel}")
                if not prim:
                    continue
                # the colliders sit under instanceable "Colliders" prims, and the caster cylinder's authored extent is +-50 m (Nova Carter
                # asset, Isaac 6.0): the radius comes from the collider cylinders themselves
                colliders = [part for part in Usd.PrimRange(prim, Usd.TraverseInstanceProxies()) if part.HasAPI(UsdPhysics.CollisionAPI)]
                radius = max((UsdGeom.Cylinder(part).GetRadiusAttr().Get() or 0 for part in colliders if part.IsA(UsdGeom.Cylinder)), default=None)
                x, y, z = physx.get_rigidbody_transformation(f"{base}/{wheel}")["position"]
                floor = []

                def report(hit):  # hits come in no set order: keep every surface below the wheel centre that is not this robot
                    height = hit.position.z if hasattr(hit.position, "z") else hit.position[2]
                    if not hit.collision.startswith(base) and height < z:
                        floor.append(height)
                    return True
                query.raycast_all((x, y, z + 0.5), (0, 0, -1), 2.0, report)
                floor = [max(floor)] if floor else []
                materials = set()
                for part in colliders:
                    bound = UsdShade.MaterialBindingAPI(part).ComputeBoundMaterial("physics")[0]
                    m = bound.GetPrim() if bound else None
                    materials.add((m.GetName(), m.GetAttribute("physics:staticFriction").Get(), m.GetAttribute("physics:dynamicFriction").Get(),
                                   m.GetAttribute("physxMaterial:frictionCombineMode").Get()) if m else ("default",))
                gap = round((z - radius - floor[0]) * 1000, 1) if floor and radius else None
                row["wheels"][wheel] = [gap, round(radius or 0, 3), sorted(materials)]
            out[vehicle] = row
        except Exception as error:
            out[vehicle] = f"{type(error).__name__}: {error}"[:160]
    return out


SPIN = {}


def amr_spin():
    """Radians each AMR drive wheel turned against its chassis since the last tick. Runs 12-14: parked Carters crept up to 0.3 m between
    ticks with a zero command. Turning about distance / 0.14 m means the wheels roll (the drive does not hold); about 0 means sliding."""
    from omni.physx import get_physx_interface
    from pxr import Gf

    physx = get_physx_interface()

    def rotation(path):
        r = physx.get_rigidbody_transformation(path)["rotation"]
        return Gf.Quatd(float(r[3]), Gf.Vec3d(float(r[0]), float(r[1]), float(r[2])))
    out = {}
    for vehicle in ("AMR_01", "AMR_02", "AMR_03"):
        base = f"/World/Fleet/Vehicles/{vehicle}/Robot"
        try:
            chassis, turned = rotation(base + "/chassis_link"), []
            for wheel in ("wheel_left", "wheel_right"):
                relative = chassis.GetInverse() * rotation(f"{base}/{wheel}")
                last, SPIN[vehicle, wheel] = SPIN.get((vehicle, wheel)), relative
                change = (last.GetInverse() * relative).GetNormalized() if last else None
                turned.append(round(2 * math.acos(min(1.0, abs(change.GetReal()))), 2) if change else None)
            out[vehicle] = turned
        except Exception as error:
            out[vehicle] = f"{type(error).__name__}: {error}"[:80]
    return out


def amr_drive():
    """What each AMR's own drive graph holds: the Twist it last received from Nav2 (linear x, yaw rate) and the wheel speeds its
    differential controller asked for. All zero while Nav2 sends commands means the twist never reaches Isaac; commands with no motion
    means the wheels or chassis are held."""
    import omni.graph.core as og

    out = {}
    for vehicle in ("AMR_01", "AMR_02", "AMR_03"):
        graph = f"/World/Fleet/Vehicles/{vehicle}/Robot/differential_drive"
        try:
            linear = og.Controller.get(og.Controller.attribute(f"{graph}/ros2_subscribe_twist.outputs:linearVelocity"))
            angular = og.Controller.get(og.Controller.attribute(f"{graph}/ros2_subscribe_twist.outputs:angularVelocity"))
            wheels = og.Controller.get(og.Controller.attribute(f"{graph}/differential_controller_01.outputs:velocityCommand"))
            out[vehicle] = [round(float(linear[0]), 3), round(float(angular[2]), 3), [round(float(w), 2) for w in wheels]]
        except Exception as error:
            out[vehicle] = f"unreadable: {error}"[:120]
    return out


def gates():
    """What the forklifts' command gates last received from Nav2: [armed, (linear x, yaw rate, sim time)]."""
    from forklift_nav2 import fleet_control

    session = fleet_control._session
    if session is None:
        return {}
    return {path.split("/")[-2]: [gate.armed, [round(v, 3) for v in gate.latest] if gate.latest else None, list(gate.events)[-14:]]
            for path, gate in session.gates.items()}


def snapshot(sim, fms, vehicles, occupancy):
    from warehouse_fms import load_carry
    from warehouse_fms.auto_dispatch import in_buffer_or_dock
    from warehouse_fms.fleet_scene import live_field

    stage = sim._stage
    field = live_field(stage) if stage else {}
    poses = {v: [round(item[0][0], 2), round(item[0][1], 2)] for v, item in field.items()}
    names = sorted(poses)
    near = [(a, b, round(math.dist(poses[a], poses[b]), 2)) for i, a in enumerate(names) for b in names[i + 1:] if math.dist(poses[a], poses[b]) < 2.5]
    obstacle = [v for v, (xy, _) in field.items() if occupancy and occupancy.blocked(xy[0], xy[1])]
    data = fms.remote_data
    return {
        "run": (sim._run or {}).get("state"),
        "sim_time": round(omni.timeline.get_timeline_interface().get_current_time(), 2),
        "max_step": round(STEP["max"], 3), "drive_step": round(STEP["drive_max"], 3), "stall_frames": STEP["stall_max"],
        "slowest_frame": round(STEP["wall_max"], 2),
        "wall": round(time.monotonic() - START, 1),
        "jobs": {v: [j.state, j.load, j.index, j.released, j.detail[:90]] for v, j in fms.ops.jobs.items()},
        "paths": {v: [[round(p[0], 1), round(p[1], 1)] for p in j.points[::20]] + [[round(j.points[-1][0], 1), round(j.points[-1][1], 1)]]
                  for v, j in fms.ops.jobs.items() if j.points},
        "notes": {k: str(n)[:100] for k, n in getattr(fms, "queue_notes", {}).items()},
        "queue": [(r.load, r.route) for r in fms.queue],
        "poses": poses,
        "yaw": yaws(stage, sim),
        "gates": gates(),
        "amr_drive": amr_drive(),
        "amr_spin": amr_spin(),
        "radii": {v: item[1] for v, item in field.items()},
        "loads": {row["id"]: [row.get("state"), row.get("location")] for row in data.get("loads", [])},
        # a full trolley in the buffer or at the dock is "accepted" in the ledger, but its journey goes on
        "transports": {row["id"]: "waiting" if in_buffer_or_dock(row) else row.get("state") for row in data.get("transports", [])},
        "objects": {row["id"]: [round(c, 1) for c in (load_carry.position(stage, row["id"]) or ())[:2]] for row in data.get("loads", [])
                    if load_carry.position(stage, row["id"])},
        "stacks": vehicles.stack_status() if hasattr(vehicles, "stack_status") else {},
        "close_vehicles": near,
        "inside_obstacle": obstacle,
        "auto": fms.auto_note,
        "panel": getattr(getattr(vehicles, "_fleet_panel", None), "message", "")[:160],
        "status": fms.status.text[:120],
    }


def finished(shot):
    loads, transports = shot["loads"], shot["transports"]
    if not loads and not transports:
        return False
    done = all(state[0] == "at_shipping" for state in loads.values()) and all(s not in ("requested", "waiting") for s in transports.values())
    return done and not shot["jobs"] or (done and all(j[0] in ("Delivered to approach", "Cleared", "Stopped", "Cancelled") for j in shot["jobs"].values()))


async def probe(label, seconds=45):
    """Start a fresh ROS 2 process and record how fast it discovers the Nav2 stacks while Isaac is running (nothing is changed)."""
    prefix = os.environ.get("CONDA_PREFIX")
    script = Path(__file__).with_name("graph_probe.py")
    if not prefix or not (Path(prefix) / "python.exe").is_file():
        return
    try:
        environment = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONEXE")}  # as RosProcess runs ROS tools
        process = await asyncio.create_subprocess_exec(
            str(Path(prefix) / "python.exe"), "-u", str(script), str(seconds), str(OUT.with_name("probe.jsonl")), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=environment)
        out, _ = await asyncio.wait_for(process.communicate(), seconds + 75)
        text = "\n".join(line for line in out.decode("utf-8", "replace").splitlines() if line.startswith("{"))
    except Exception as error:
        text = f"probe failed: {error!r}"
    log("probe", label=label, output=text[-1800:])


async def warehouse_work():
    """The work the scenario cannot ask for, because it is the warehouse's own and not the shop's: replenishments (forklifts to Stingray)
    and a trolley (AMR_03), as an operator would with ledger_cli.py. The ledger is called off the Kit thread."""
    from warehouse_wms import service

    wh, loop = service.current(), asyncio.get_event_loop()
    count, trolley = int(os.environ.get("DRYRUN_REPLENISH") or 0), [c for c in os.environ.get("DRYRUN_TROLLEY", "").split(",") if c]
    if wh is None:
        log("note", message="no warehouse service (WAREHOUSE_LEDGER_URL): no replenishments or trolley")
        return
    if count:
        made = await loop.run_in_executor(None, wh.seed_demo, 0, 0, count)
        log("warehouse_work", replenishments=made["transports"], skipped=made["skipped"])
    for _ in range(60):  # the orders reach the ledger with the next order-sync pass
        if not trolley:
            return
        try:
            log("warehouse_work", trolley=(await loop.run_in_executor(None, wh.request_trolley, trolley))["id"], orders=trolley)
            return
        except Exception as error:
            if type(error).__name__ == "ConflictError":
                log("note", message=f"no trolley: {error}")
                return
            await asyncio.sleep(2)
    log("note", message=f"no trolley: {trolley} never reached the ledger")


def stalled(shot, watch, now):
    """Seconds since any job changed or a driving vehicle moved while some vehicle waits; 0 while the fleet makes progress. A parked
    vehicle that slides (AMRs did, metres in an hour, dry run 2026-12-16) is not progress."""
    driving = {v for v, j in shot["jobs"].items() if j[0] == "Moving"}
    state = ({v: j[:4] for v, j in shot["jobs"].items()}, {v: xy for v, xy in shot["poses"].items() if v in driving})
    moved = watch.get("state") is None or state[0] != watch["state"][0] or any(
        math.dist(xy, watch["state"][1].get(v, xy)) > 0.05 for v, xy in state[1].items())
    if moved or not any(j[0] == "Waiting" for j in shot["jobs"].values()):
        watch.update(state=state, since=now)
    return now - watch["since"]


async def save_lanes(sim):
    """Setup > Routes as an operator does it: the scratch database starts without lanes, and the AGVs drive only on an active route graph."""
    idle = lambda: sim._route_future is None
    await until(lambda: sim._slots_synced, 60, "the first ledger read")
    sim._load_route_draft()
    sim._validate_route()
    await until(idle, 120, "the lane validation")
    if not getattr(sim._route_outcome, "passed", False):
        raise RuntimeError(f"the authored lanes are not valid: {sim._route_message} {getattr(sim._route_outcome, 'issues', [])[:3]}")
    sim._save_route()
    await until(idle, 60, "the lanes to be saved")
    log("note", message=sim._route_message)


async def main():
    from warehouse_ui import hub

    global START
    START = time.monotonic()
    await frames(10)
    log("start")
    sim = await until(lambda: hub.get("Simulator") if getattr(hub.get("Simulator"), "_fleet_scene", False) and hub.get("Simulator")._stage else None, 420, "the Simulator and the fleet scene")
    fms, vehicles = await until(lambda: (hub.get("FMS"), hub.get("Vehicles")) if hub.get("FMS") and hub.get("Vehicles") else None, 60, "the FMS and Vehicles pages")
    occupancy = None
    try:
        from pxr import Usd

        occupancy = Occupancy(str(sim._stage.GetPrimAtPath("/World/Fleet").GetAttribute("warehouse:map").Get().resolvedPath))
    except Exception as error:
        log("note", message=f"no occupancy check: {error}")
    log("scene_ready", vehicles=sorted(fms.vehicle_ids))

    def loaded():
        message, done, total = omni.usd.get_context().get_stage_loading_status()
        loaded.last = {"message": message, "done": done, "total": total}
        if time.monotonic() - getattr(loaded, "logged", 0) > 30:
            loaded.logged = time.monotonic()
            log("stage_loading", **loaded.last)
        return total == 0

    # Wait with the viewport still drawing: with it off, textures and materials may never finish streaming.
    try:
        await until(loaded, 420, "the stage to finish loading")
        await frames(600)  # let the robot assets and physics settle
        log("stage_loaded")
    except TimeoutError:
        # Render-side loading (textures, materials) does not block the run; the robot asset check below is the real gate.
        log("note", message=f"stage still loading after 420 s ({loaded.last}); continuing")
    if os.environ.get("DRYRUN_RENDER", "on") != "on":  # nothing reads the viewport image; drawing it is the main per-frame cost
        try:
            from omni.kit.viewport.utility import get_active_viewport

            viewport = get_active_viewport()
            if viewport:
                viewport.updates_enabled = False
            log("render", mode=os.environ["DRYRUN_RENDER"], viewport=bool(viewport))
        except Exception as error:
            log("note", message=f"viewport left on: {error}")

    from forklift_nav2.fleet_roster import roster

    def all_loaded():
        rows = roster(sim._stage)
        waiting = [f"{r.name}: {r.physical}" for r in rows if not r.valid_binding]
        if waiting != getattr(all_loaded, "last", None):
            all_loaded.last = waiting
            log("waiting_for_assets", vehicles=waiting)
        return len(rows) == 5 and not waiting

    await until(all_loaded, 420, "all five robot assets to load")
    await until(lambda: sim._run_future is None, 60, "the run poller")
    sim._discover()
    await frames(60)
    await save_lanes(sim)
    for attempt in range(3):
        sim._run_action("initialize")
        try:
            await until(lambda: (sim._run or {}).get("state") == "ready", 75, "a ready run")
            break
        except TimeoutError:
            log("initialize_retry", attempt=attempt, state=(sim._run or {}).get("state"), error=str(getattr(sim, "_run_error", "")),
                notice=getattr(sim._run_notice, "label", ""))
            await until(lambda: sim._run_future is None, 60, "the run poller")
    else:
        raise TimeoutError("Initialize Run never reached ready")
    log("initialized", run=sim._run.get("runId"), notice=getattr(sim._run_notice, "label", ""),
        roster=[[r.name, r.ready, r.valid_binding, r.control, r.physical] for r in roster(sim._stage)])
    sim._run_action("start")
    wait_start = time.monotonic()

    def running():
        if int(time.monotonic() - wait_start) % 30 == 0:
            log("starting", state=(sim._run or {}).get("state"), notice=getattr(sim._run_notice, "label", ""),
                message=getattr(sim, "_run_message", ""))
        return (sim._run or {}).get("state") == "running"
    await until(running, 600, "a running run")
    await until(lambda: fms.route_drafts, 60, "the FMS to see the saved lanes")  # activation reads PhysX positions, so only after Play
    fms._activate_draft()
    await until(lambda: fms.revision, 120, "the lanes to become active")
    log("note", message=f"lane revision {fms.revision['number']} is active")
    started_at = time.monotonic() - START
    timeline = omni.timeline.get_timeline_interface()
    sim_started = timeline.get_current_time()
    log("floor", label="after Start", vehicles=floor_under())
    log("amr_physics", label="after Start", vehicles=amr_physics())
    log("started", notice=getattr(sim._run_notice, "label", ""), message=getattr(sim, "_run_message", ""),
        roster=[[r.name, r.ready, r.valid_binding, r.control, r.physical] for r in roster(sim._stage)])
    last_jobs, problems = {}, []
    asyncio.ensure_future(warehouse_work())
    watch = {}
    probes = [0, 200] if os.environ.get("DRYRUN_PROBE") else []  # seconds after Start at which a fresh ROS process samples the graph (and the forklifts' cmd_vel) for 150 s
    ticks = 0
    while time.monotonic() - START < LIMIT:
        await frames(60)
        if probes and sim._run and (sim._run.get("state") == "running") and time.monotonic() - START > started_at + probes[0]:
            asyncio.ensure_future(probe(f"{probes.pop(0)}s after start", 150))
        shot = snapshot(sim, fms, vehicles, occupancy)
        ticks += 1
        if ticks % 20 == 0:  # why a Nav2 stack is slow to become active: the last lines it printed
            stacks = getattr(vehicles, "_fleet_stacks", None)
            slow = {v: [line[-170:] for line in stacks.recent_logs(v)[-6:]] for v, state in shot["stacks"].items() if state != "running"} if stacks else {}
            if slow:
                log("starting_tail", stacks=slow)
        if ticks % 8 == 0:  # the Nav2 stack's own output for every vehicle that is moving
            stacks = getattr(vehicles, "_fleet_stacks", None)
            shot["stack_tail"] = {v: [line[-160:] for line in stacks.recent_logs(v)[-4:]] for v, j in shot["jobs"].items() if j[0] == "Moving"} if stacks else {}
        log("tick", **shot)
        for vehicle, job in shot["jobs"].items():
            if last_jobs.get(vehicle) != job[:4]:
                log("job", vehicle=vehicle, state=job[0], load=job[1], index=job[2], released=job[3], detail=job[4])
            if job[0] in ("Interlocked", "Stopped") and not any(p[:2] == [vehicle, job[0]] for p in problems):
                problems.append([vehicle, job[0], str(job[4])[:300]])  # the reason, so the summary alone says what went wrong
                log("failure", vehicle=vehicle, state=job[0], detail=job[4],
                    stack_log=getattr(getattr(vehicles, "_fleet_stacks", None), "recent_logs", lambda v: [])(vehicle),
                    trail=getattr(fms.ops.jobs.get(vehicle), "trail", []))  # the worker's last pieces: which one stalled, replans left
        last_jobs = {v: j[:4] for v, j in shot["jobs"].items()}
        for pair in shot["close_vehicles"]:
            if pair[2] < 1.5:
                log("collision_risk", vehicles=pair)
        for vehicle in shot["inside_obstacle"]:
            log("collision_risk", vehicle=vehicle, reason="centre inside a map obstacle")
        if any(state[0] in ("Interlocked",) for state in shot["jobs"].values()):
            break
        if stalled(shot, watch, time.monotonic()) > STALL_SECONDS:
            waits = {v: j[4] for v, j in shot["jobs"].items() if j[0] == "Waiting"}
            problems.append(["fleet", "Stalled", f"nothing moved for {STALL_SECONDS} s: " + "; ".join(f"{v}: {d}" for v, d in waits.items())])
            log("failure", vehicle="fleet", state="Stalled", detail=problems[-1][2], jobs=shot["jobs"], poses=shot["poses"])
            break
        if finished(shot):
            log("finished")
            break
    summary = {"seconds": round(time.monotonic() - START, 1), "problems": problems, "events": sum(1 for e in events if e["kind"] == "job"),
               "collision_risks": sum(1 for e in events if e["kind"] == "collision_risk"), "finished": any(e["kind"] == "finished" for e in events),
               "render": os.environ.get("DRYRUN_RENDER", "on"), "max_step": round(STEP["max"], 3), "drive_step": round(STEP["drive_max"], 3),
               "stall_frames": STEP["stall_max"], "slowest_frame": round(STEP["wall_max"], 2), "slowest_frame_at": STEP["wall_at"],
               "amr_frame_jump": {v: item[1] for v, item in JUMP.items()},  # [largest one-frame move m, when]
               # real-time factor since Start: simulated seconds per wall second (1.0 = real time)
               "rtf": round((timeline.get_current_time() - sim_started) / max(1e-6, time.monotonic() - START - started_at), 3)}
    log("floor", label="at the end", vehicles=floor_under())
    log("amr_physics", label="at the end", vehicles=amr_physics())
    log("summary", **summary)
    (OUT.parent / (OUT.stem + "-summary.json")).write_text(json.dumps(summary), encoding="utf-8")
    sim._run_action("stop")
    await frames(120)
    await quit_now()


async def quit_now():
    omni.kit.app.get_app().post_quit()
    await asyncio.sleep(25)
    os._exit(0)  # Kit sometimes hangs in shutdown with the ROS bridge up; the run is over either way


async def guarded():
    try:
        await main()
    except BaseException:
        text = traceback.format_exc()
        try:
            log("error", trace=text)
        except Exception:
            pass
        print(text, flush=True)
        await quit_now()


START = time.monotonic()
asyncio.ensure_future(guarded())
