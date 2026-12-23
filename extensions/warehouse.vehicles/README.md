# Warehouse Vehicles

The `warehouse.vehicles` Isaac Sim extension: the fleet's vehicle records and commissioning, the wheel command gates, the guided AGV
controller, one ROS stack per vehicle, and the occupancy map export. The Python module is `forklift_nav2`.

The single-forklift demo (its own mission buttons, docking and Nav2 stack) was removed on 2026-12-22 (RB.4); it is in the git history
before that date.

## Fleet layer

Compose `warehouse.simulator/config/fleet_vehicles.usda` **stronger** than
`warehouse.vehicles/scenes/Final_Assembly.usd`. Do not add a second copy of the
warehouse, run the single-Carter mission installer, or launch another clock.
`/World/Fleet/Missions` marks a fleet scene; without it this extension stays idle. In a fleet scene, the **Vehicles** tab of the Warehouse Simulator window lists the current stage’s
vehicle records, roles, namespaces, physical chassis, dispatch readiness and
control status (without the Simulator extension the same list stays in this
extension's own **Warehouse Vehicles** window). **Select robot** selects the bound prim without loading it.
For mission dispatch, use the **FMS** tab; the Vehicles panel
does not send goals or start the timeline (it does launch the per-vehicle Nav2 stacks, see below).

Enumerate `/World/Fleet/Vehicles` with `GetChildren()` (also in `LoadNone`).
Every record has `custom rel warehouse:robot` with one absolute target,
`custom string warehouse:rosNamespace`, `custom token warehouse:role`, and
`custom bool warehouse:dispatchReady = false`. Namespaces are `/<lowercase ID>`.

| ID | Role | Robot target | Authored world XY (m) |
|---|---|---|---|
| AGV_01 | pallet | `/World/Fleet/Vehicles/AGV_01` (original placement) | −13.479452, −66.526602 |
| AGV_02 | pallet | `/World/Fleet/Vehicles/AGV_02` | −13, −75 |
| AMR_01 | carton | record's `Robot` child | −5.5, −194.748 |
| AMR_02 | carton | record's `Robot` child | −0.5, −194.748 |
| AMR_03 | trolley | record's `Robot` child | 5, −194.748 |

Both AGVs retain −90° yaw and the commissioned wheel/joint rig. Carters have
zero yaw and a USD payload targeting the robot subtree (not the world or
`/ros_clock`) of NVIDIA's Isaac 6.0 `Nova_Carter_ROS.usd`. Their original
stock ROS variant is disabled. [The Carter fleet layer](scenes/fleet_carter.usda)
references the original warehouse Carter body, tires, lenses and conveyor
under each moving `chassis_link`. Its drive axle is aligned to the stock rig.
Stock visuals are hidden, not the physics links; the unused top-level model
stays inactive. The conveyor and wheels on the original model are visual
geometry, not an actuated belt or animated wheel meshes.
Isaac's asset resolver and the complete payload dependencies must
be available to obtain a physical chassis; a visible metadata record is **not**
evidence of a loaded robot. The three roles do not install decks, hitches or
payload handling. The full 4.8 m × 4.8 m AGV and 2.6 m × 2.6 m AMR staging
squares are pairwise disjoint and entirely free on the flattened-scene map
`maps/map-20261202-112654-808738`. This does not certify dynamic clearance,
floor contact, a loaded carrier footprint, or routes to destinations.

**ROS contract.** For lowercase ID `u`, each local telemetry graph targets only
its robot's `Chassis` (AGV) or `chassis_link` (AMR):

| Endpoint | Type | Ownership |
|---|---|---|
| `/u/odom` | `nav_msgs/msg/Odometry` | Fabric chassis world pose plus measured chassis velocity; frames `u/odom`, `u/base_link` |
| `/u/tf` | `tf2_msgs/msg/TFMessage` | `map` → `u/odom` → `u/base_link` → `u/scan` |
| `/u/scan` | `sensor_msgs/msg/LaserScan` | PhysX ray depths on valid sensor read, stamped with simulation time in frame `u/scan` |
| `/u/front_camera/image_raw` | `sensor_msgs/msg/Image` | AMRs only: forward-facing simulated RGB image (640 x 360) |
| `/u/front_camera/camera_info` | `sensor_msgs/msg/CameraInfo` | Same render product and `u/front_camera_optical` frame as the image; mount published on `/u/tf` |
| `/clock` | `rosgraph_msgs/msg/Clock` | sole publisher `/World/Fleet/Clock` |
| `/u/cmd_vel` | `geometry_msgs/msg/Twist` (unstamped) | **no subscriber by default**; enabled per approved ID below |

**Simulation localization:** the metre/Z-up stage and supplied occupancy map
use the same warehouse world axes. `IsaacReadWorldPose` v2 reads the actual
Fabric chassis position/orientation, not a displacement from spawn. Therefore
`map` → `u/odom` is identity **only for this world-aligned pose source**;
do not also run AMCL or another broadcaster for that edge. Map YAML origin
locates the raster in `map`; it is not the robot's pose. If substituting
wheel odometry or a different map, replace the localization edge as well.

**Obstacle detection (in use since 2026-12-22):** `forklift_nav2/obstacles.py`. The FMS extension casts 180 PhysX rays around every vehicle
with a job, ten times per simulated second, and adds the other vehicles at their loaded size. The vehicle's worker slows, stops or goes round,
and publishes `/<vehicle>/scan` for the AMRs' Nav2 costmaps. Only things with a collision shape are seen, so loads standing on the floor are
not. Distances and times: `obstacles.*` in `parameters_v8.json`; switch: `exts."warehouse.vehicles".obstacleDetection`.

**The scene's lidar (switched off: it crashes Isaac 6.0.1 on Play):** one `IsaacRaycastSensor` under each physical chassis
casts 360 simultaneous horizontal rays (−180° through +179°, 1° spacing,
0.08–12 m). Its chassis-local mount is `(1.35, 0, 1.05)` m for AGVs and
`(0.55, 0, 1.05)` m for Carters. The mount TF is computed from the actual
sensor and chassis prims rather than a second authored offset. LaserScan
publication requires `IsaacReadRaycastSensor` data; no ranges are synthesized
for an absent sensor. Misses return the sensor maximum range. Enable the
Vehicles extension (including `isaacsim.sensors.physics.nodes`) and load the
physical robot payloads. Runtime requires Fabric pose updates and PhysX scene
query colliders; visual-only geometry and obstacles outside the scan plane
are not covered. Remap Nav2's TF topics per namespace; verify scan age,
TF lookup at scan stamps, self-occlusion, obstacle marking/clearing, and
stopping behavior before dispatch. No shared ROS or live-motion verification
is implied by the offline layer tests.

**Commissioning in the panel.** Stop (not pause) the timeline. For each
independently verified, loaded, `dispatchReady` robot, click **Approve robot**,
then **Commission approved**. No robot is approved by default. This installs
scoped control graphs, not a mission. Stop and **Release controls** before
recommissioning. A scene change or extension shutdown releases panel-owned
controls and clears approvals. If an owned unit loses readiness or its binding,
the panel releases the group; cleanup stops a still-active owned stage first.

**Explicit controls API (Kit only).** With a stopped timeline, all approved
assets loaded, and each unit independently checked, call
`handle = forklift_nav2.fleet_control.commission_fleet_controls(stage, approved_ids)`
(import `commission_fleet_controls` from `forklift_nav2.fleet_control`).
Pass only the IDs explicitly approved by the operator. Partial setup rolls back;
an unloaded/nonphysical, non-`dispatchReady`, or mismatched unit is rejected. This function neither
plays the timeline nor changes `dispatchReady`. Stop the timeline and call
`handle.close()` before unloading the stage or extension. All control edits are
on an anonymous session sublayer.

FMS can check `vehicle_id in commissioned_fleet_ids(stage)` (from
`forklift_nav2.fleet_control`) immediately before a grant. The returned
`frozenset` is a snapshot, not an authorization to move: it excludes detached
sessions, invalid or unready bindings, disabled graphs, and disarmed forklift
gates. Do not cache it or substitute `dispatchReady` alone.

Approved forklifts get **separate** Twist receivers, simulation-time command
watchdogs (0.5 s), and joint controllers for `Steering` position and `RearDrive`
velocity. Invalid commands disarm that unit until reprovisioned. Approved Carters
use their stock differential controller and wheel articulation graph, with the
subscriber explicitly scoped; other stock graphs are deactivated. The Carter
stock drive is **not** an independent safety watchdog. Verify controller
timeouts/stop behavior before operational use. All five remain uncommissioned
for dispatch; offline USD/isolated controller tests are not live motion, DDS,
Nav2, trolley towing, pallet handling, or end-to-end commissioning evidence.

### Fleet ROS stacks

Pallet AGVs drive on the guided controller (`forklift_nav2/controllers/guided.py`), run by their FMS worker along route-graph lanes: their
stack only publishes the `map -> <ns>/odom` transform. Each AMR gets a namespaced Nav2 stack: `map_server`, `planner_server` (Smac 2D),
`controller_server` (MPPI) and a `lifecycle_manager`. The FMS asks for paths and follows them itself, so there is no behavior server or BT navigator.

The FMS starts a vehicle's stack when it first needs that vehicle. The **Nav2 stacks** panel on the Simulator's **Vehicles** tab starts or
stops them all and shows a status per vehicle (`stopped`, `standby`, `starting`, `running`, `failed: ...`). Stacks are launched 6 s apart.
`running` means every server reports the lifecycle state ACTIVE; a stack that is not active after 240 s is restarted once, then reported
as failed. A vehicle that cannot be configured or started does not block the others.

Each vehicle runs `config/fleet_nav2_launch.py --vehicle <ns> --map <map.yaml> --radius <m> --drive guided|diff [--speed]` through
`RosProcess`, inside the pixi ROS workspace (`FORKLIFT_NAV2_PIXI_WORKSPACE`, default `C:\IsaacSim-ros_workspaces\jazzy_ws`; `pixi` must be
on `PATH`). The map is `/World/Fleet.warehouse:map`, planned on a 3x coarser copy (`coarse_map.py`, never freer than the original). The radius
is `warehouse:loadedRadius` on the vehicle record, or pallet 1.94 m, carton 0.8 m, trolley 1.4 m until commissioning measures it.
`config/nav2.yaml` holds the AMR parameters; the launch only fills in what differs per vehicle (map, frames, radius, speed).
Speeds come from the parameter baseline (`warehouse.simulator/config/parameters_v8.json`), and so do the accelerations: the AGVs' in the guided controller, the AMRs' as `maxAcceleration` of the Carter's own drive node, set when the controls are installed (`fleet_control.py`). MPPI's `ax_max` is something else and stays at 3.0 (see `nav2.yaml`).

The `map -> <ns>/odom` transform is the identity (the map frame is the world frame), published as a **static** transform. The simulator's own
dynamic `MapTF` nodes are switched off (`lidar_guard.suspend_map_tf`) because they stopped refreshing a few seconds into a run, after which
tf2 rejects them as too old. `<ns>/odom -> <ns>/base_link` comes from the simulator telemetry.

For scripting, the extension object (`warehouse_ui.hub.get("Vehicles")`) has `start_stacks(names=None)` (all, the named ones, or `()` for
standby), `stop_stacks()`, `stack_status()` and `commission_all()`, which approves every eligible vehicle and installs its controls through the
same path as the panel; it raises `ValueError` unless the timeline is stopped. The command gate stops a forklift when no fresh `cmd_vel` has
arrived for 2 simulated seconds (`fleet_control.COMMAND_TIMEOUT`) and records its recent commands for diagnosis.

How a run uses all of this: see the [operating guide](../warehouse.simulator/README.md#running-the-fleet-wms-and-fms-operating-guide).

## Windows

Install: see the [main README](../../README.md). This extension also needs `warehouse.ui` and `warehouse.simulator` next to it. Use the existing
ROS 2 Jazzy pixi workspace with Nav2 and `rmw_zenoh_cpp`; this extension installs no packages. Start one Zenoh router, not a second:

```powershell
Set-Location C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run --as-is zenoh
```

Then start Isaac Sim from the same workspace with `pixi run --as-is sim`.

## Generate a map without launching Isaac Sim

With the existing USD, NumPy, Pillow and PyYAML dependencies installed, run
from this extension directory:

```powershell
python .\forklift_nav2\map_export.py
```

The default input is [scenes/Final_Assembly.usd](scenes/Final_Assembly.usd).
Use `--scene "C:\path\to\Final_Assembly.usd"` for another complete assembly.
The collected assembly profile is detected from its prim paths, including
`/World/Forklift` and `/World/Forklift_charger`. Known missing
`AutoStore_Totebox_1.usd` and `Grill_1.usd` assets are mapped to the matching
supplied assets using temporary USD session-layer edits; the source assembly
and its `SubUSDs` files are not changed. The map metadata records these
repairs, and any other unresolved geometry still stops export.

It projects
original scene polygons into a **5 cm** world-XY grid, clipped to the
forklift-height band, excludes the forklift, and includes **1 cm** detailed
conveyor/charger semantic masks. The Z03 coincident conveyor and protected
pallets are selected in `forklift_nav2/map_config.py`.

Each directory contains `map.yaml` (load this into Nav2), `map.png`,
`scene.json`, and hashed `semantic-*-target.png` / `semantic-*-other.png`
images. After saving, the CLI reopens the map, checks scene identity,
geometry fingerprint, bounds, free/occupied cells, Nav2 YAML and every
semantic-mask checksum. It prints `MAP_COMPLETE` only after validation;
missing geometry is an error, not an obstacle-free fallback.

For map generation, developers need only the bundled **Final_Assembly.usd**
and this extension: warehouse geometry, the forklift rig, static collisions
and verified reference repairs are composed into that single USD. There
are no external USD sublayers, references or payloads. Verified H2 blueprint
dimensions/marker coordinates are embedded in the floor; mapping still
checks the floor UVs and transforms, without opening `Ref2.png`.

Rendering textures and MDL resources are not embedded. They can still be
required for original visual appearance, but not occupancy generation.
Isaac Sim and the configured ROS2/Nav2 environment remain external runtimes.
Maps describe static geometry; they do not certify dynamic obstacles,
physical contact sensing or electrical charging.

To rebuild the standalone assembly after updating the source scene, the
maintainer (not each developer) can run:

```powershell
python .\forklift_nav2\scene_export.py --scene "C:\source\Final_Assembly.usd" --output "C:\handoff\Final_Assembly.usd"
```

This one-time packaging step needs the complete source composition. It applies
the commissioned geometry repairs, verifies the floor marker, flattens the
scene, and checks geometry identity after reopening the export. It refuses to
overwrite the source or an existing destination. The original source is not
modified. Distribute the resulting single USD, not the source layers.
