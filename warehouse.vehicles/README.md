# Warehouse Vehicles

A self-contained `warehouse.vehicles` Isaac Sim extension for the commissioned rear-steered forklift.
Its geometry, occupancy-map, reset and UI commissioning helpers are bundled
in [forklift_nav2/commissioned](forklift_nav2/commissioned). No sibling
legacy `warehouse.forklift` extension is required, and mapping does not replace or
save the commissioned USD. Other ROS2-equipped forklift assets can use the
portable external-controller mode below without adopting this robot's wheel rig.

## Fleet layer (separate from the single-forklift demo)

Compose `warehouse.simulator/config/fleet_vehicles.usda` **stronger** than
`warehouse.vehicles/scenes/Final_Assembly.usd`. Do not add a second copy of the
warehouse, run the single-Carter mission installer, or launch another clock.
`/World/Fleet/Missions` disables legacy map discovery, Start/Reset, and Z02/Z03
controls. In their place, the **Vehicles** tab of the Warehouse Simulator window lists the current stage’s
vehicle records, roles, namespaces, physical chassis, dispatch readiness and
control status (without the Simulator extension the same list stays in this
extension's own **Warehouse Vehicles** window). **Select robot** selects the bound prim without loading it.
For mission dispatch, use the **FMS** tab; the Vehicles panel
does not send goals or start the timeline (it does launch the per-vehicle Nav2 stacks, see below).

**What is reused from the single-forklift demo, and what is not.** The fleet path reuses the demo's long-lived sidecar pattern:
`nav_client.py` is one process that holds every Nav2 action client for the vehicle, takes goals over stdin and reports events,
so ROS discovery is paid once. The FMS worker (`warehouse.fms/warehouse_fms/fleet_worker.py`, `serve`) follows the same pattern per
fleet vehicle, with a plan, grant and follow protocol instead of the demo's built-in mission. The demo's Z02/Z03/charger docking
(`docking.py`: staging pose, cubic approach, fork-gap acceptance, the semantic clearance guard and the separate docking Nav2 stack) is
tied to those commissioned conveyor faces and is **not** used for fleet ports: a fleet leg ends at Nav2's 0.25 m / 0.35 rad arrival
tolerance until the ports' dock geometry is commissioned. The demo's Action Graph TF publishers are likewise not used (the fleet telemetry
graph publishes odometry; the stacks publish map to odom).

Enumerate `/World/Fleet/Vehicles` with `GetChildren()` (also in `LoadNone`).
Every record has `custom rel warehouse:robot` with one absolute target,
`custom string warehouse:rosNamespace`, `custom token warehouse:role`, and
`custom bool warehouse:dispatchReady = false`. Namespaces are `/<lowercase ID>`.

| ID | Role | Robot target | Authored world XY (m) |
|---|---|---|---|
| AGV_01 | pallet | `/World/Fleet/Vehicles/AGV_01` (original placement) | −13.479452, −66.526602 |
| AGV_02 | pallet | `/World/Fleet/Vehicles/AGV_02` | −13, −75 |
| AMR_01 | carton | record's `Robot` child | −2.8, −194.748 |
| AMR_02 | carton | record's `Robot` child | 1, −194.748 |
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

**Obstacle sensing:** one `IsaacRaycastSensor` under each physical chassis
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
Returning to a nonfleet scene restores the legacy controls.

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

### Fleet Nav2 stacks

The Simulator window's **Vehicles** tab has a **Nav2 stacks** panel at the top.
**Start Nav2 stacks** launches one namespaced Nav2 stack per fleet vehicle
(`/agv_01`, `/agv_02`, `/amr_01`, `/amr_02`, `/amr_03`): `map_server`,
`planner_server`, `controller_server`, `behavior_server`, `bt_navigator` and a
`lifecycle_manager`, no docking sub-stack. **Stop Nav2 stacks** closes them all.
Each vehicle has a status line (`stopped`, `starting`, `running`, `failed: ...`).
Stacks are launched one at a time, 6 s apart (five at once starve each other on this
workstation). `running` means every Nav2 server of that stack reports the lifecycle
state ACTIVE (the launcher polls each server's `get_state` and prints an `active`
event); the lifecycle manager's own `is_active` answers too early to use. A stack
that is not active after 240 s is restarted once, then reported as failed. The last
25 lines each stack printed are kept (`recent_logs`) for diagnosis.
Stacks are also stopped when the fleet scene is left or the extension shuts down.
A vehicle that cannot be configured or started is reported without blocking the others.
The FMS starts its long-lived worker for a vehicle only once that vehicle is `running`.

Each vehicle gets `config/fleet_nav2_launch.py --vehicle <ns> --map <map.yaml>
--radius <m> --turning-radius <m> [--no-reverse]`, run by `RosProcess` inside the pixi ROS workspace
(`FORKLIFT_NAV2_PIXI_WORKSPACE`, default `C:\IsaacSim-ros_workspaces\jazzy_ws`;
`pixi` must be on `PATH`). The map is `/World/Fleet.warehouse:map`, planned on a 3x coarser copy
(`coarse_map.py`, written to the temp folder, never marking a cell freer than the original); the radius is
`warehouse:loadedRadius` on the vehicle record, falling back to pallet 1.94 m,
carton 0.8 m, trolley 1.4 m until commissioning measures it. `config/nav2.yaml` is
rewritten per vehicle: global frames `map`, odometry frame `<ns>/odom`, base
frame `<ns>/base_link`, radius-based costmap inflation, the `GridBased` planner only
(pallet vehicles plan forward-only with Dubins paths and a 2.0 m turning radius; the Carters use
Reeds-Shepp with 0.5 m), a 10 Hz controller with a longer lookahead so the forklift stays inside its
60 degree steering limit, no controller-side collision checking, and a local costmap that has only an
inflation layer (it needs no map layer, and the map arrives over a transient-local topic that is not
reliably delivered while the machine is busy). `tools/dryrun/check_params.py` (in the Simulator extension)
prints what the launch really produces. Nodes use the namespace-relative `tf`/`tf_static`/`odom`/`cmd_vel` topics.

The `map -> <ns>/odom` transform is the identity (the map frame is the world frame). Each stack publishes it as a
**static** transform with `tf2_ros static_transform_publisher`; the simulator's own dynamic `MapTF` nodes are switched
off (`lidar_guard.suspend_map_tf`) because they stopped refreshing a few seconds into a run, after which tf2 rejects them
as too old and Nav2's controller aborts. `<ns>/odom -> <ns>/base_link` still comes from the simulator telemetry.

For scripting, `ForkliftNav2Extension` exposes `start_stacks()`, `stop_stacks()`,
`stack_status()` and `commission_all()`. `commission_all()` approves every
eligible vehicle (`dispatchReady`, valid binding, not already controlled; a Carter whose
`ROS` variant is already `Enabled` counts as controlled) and
installs the scoped controls through the same path as the Vehicles panel; it
raises `ValueError` unless the timeline is stopped. The fleet command gate stops a forklift
when no fresh `cmd_vel` has arrived for 2 simulated seconds (`fleet_control.COMMAND_TIMEOUT`;
the single-forklift extension keeps 0.5 s) and records its recent commands for diagnosis.

How a run uses all of this: see the
[operating guide](../warehouse.simulator/README.md#running-the-fleet-wms-and-fms-operating-guide).

Verified: unit tests with a fake process (`tests/test_fleet_stacks.py`, `tests/test_fleet_control.py`);
the generated parameters (`check_params.py`); AGV stacks reaching ACTIVE within about 10 s of Start in
the live scene, and forklifts following Nav2 paths for several metres. Not verified: all five stacks becoming
ACTIVE (the three AMR stacks stalled waiting for their own `map_server` in the live scene), the Vehicles-tab buttons
beyond Start, or a complete navigation or FMS delivery through them. See HANDOVER for the live status.
## Windows quickstart

The extension ID is now `warehouse.vehicles`; it replaces
`warehouse.forklift.nav2`. The Python module remains `forklift_nav2` so existing
Action Graph script imports remain valid.

Add this directory to Isaac Sim's extension search path. Only this extension
needs to be installed. The bundled helpers do not enable another movement
controller.

Use the existing ROS2 Jazzy pixi workspace with Nav2 and `rmw_zenoh_cpp`
installed. No packages are installed by this extension.

```powershell
Set-Location C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run --as-is zenoh
```

Do not start a second router if one is already running. In another terminal:

```powershell
Set-Location C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run --as-is sim
```

1. If an old **Forklift AGV Movement Extension** (`warehouse.forklift`) is
   installed, disable it to prevent two wheel controllers.
2. Enable **Warehouse Vehicles** (`warehouse.vehicles`).
3. Open the bundled [scenes/Final_Assembly.usd](scenes/Final_Assembly.usd).
   It contains the flattened warehouse geometry and forklift physics; the
   separate commissioning USD files are not needed. A compatible existing map is
   discovered automatically; camera and lighting changes do not require a new
   map. For conveyor and charger docking, stop the timeline and select **Generate map**
   in this extension to obtain detailed obstacle masks including the charger.
4. Select **Start** to visit Z02 conveyor 05, then Z03 conveyor 15, and reverse
   into the lowest-estimated-time reachable charger bay. H2 is optional, not
   a mandatory stop. After each conveyor it reverses 2 m under the precision
   guard, then another 1 m under the conservative transit costmap to make
   turning room before navigating to the next destination.
   The **Charging Station**, **Z02**, and **Z03** buttons send an individual
   destination and stay there. When the next command starts near a conveyor,
   it first plans the same two-phase reverse departure. Departing a rear-docked
   charger instead drives forward through the guarded corridor.
5. **Stop** immediately disarms wheel commands and pauses physics, then
   requests Nav2 cancellation. Wait for confirmation before Start or Reset.
   **Reset** restores the authored default starting pose using the shared
   visible articulation-reset implementation. During motion, press Stop,
   wait for cancellation, then Reset.

### Where is the Action Graph?

For the commissioned forklift, navigation setup creates
`/ForkliftAGVNav2Graph` at the stage root, **not inside the forklift prim**.
Expand that path in Isaac Sim's Stage panel after starting navigation to
inspect it in the Action Graph editor. It subscribes to Nav2 velocity topics,
gates commands, drives the articulation and publishes odometry/TF.
The graph is authored in an anonymous **session layer**, not baked into
[scenes/Final_Assembly.usd](scenes/Final_Assembly.usd). It is recreated on
navigation setup and removed when its controller is closed.

### Using another forklift asset or scene

A matching prim name alone does **not** make an asset driveable. Geometry does
not specify wheel joints, steering kinematics, controller interfaces or safe
clearances. The most portable integration is to preserve the asset's existing
movement controller and communicate through ROS2/Nav2.

`FORKLIFT_NAV2_CONTROL=auto` is the default:

- The commissioned `warehouse:physicsRig=1` asset uses the existing local Action
  Graph, verified warehouse map, conveyor mission and guarded docking.
- Other forklift assets use **external control**. Start (or Run AGV Mission)
  connects to their existing Nav2 stack; it does not create an Action Graph,
  replace their movement controller, rewrite their geometry or command joints.
  Submit destinations through FMS or RViz2.
- Forklift roots are discovered by name, preferring articulated candidates
  over non-robot objects such as chargers. Multiple candidates require an
  explicit `WAREHOUSE_FORKLIFT_PRIM`. Explicit paths also support assets named
  something other than "forklift".

Before launching Isaac Sim, configure another robot, for example:

```powershell
$env:FORKLIFT_NAV2_CONTROL = "external"
$env:WAREHOUSE_FORKLIFT_PRIM = "/World/MyRobot"
$env:FORKLIFT_NAV2_NAMESPACE = "/fleet/truck_2"
$env:FORKLIFT_NAV2_PIXI_WORKSPACE = "C:\IsaacSim-ros_workspaces\jazzy_ws"
```

`external` forces preservation of an existing controller even if an asset
retains the commissioning tag. `commissioned` explicitly requires the original
rig. The commissioned graph remains in `/forklift_agv`; custom namespaces
are supported only in external mode. `/` selects the ROS root namespace.

The other asset must already provide:

- A working simulated physical rig and ROS2 movement controller, with its own
  velocity-command watchdog and correct wheel/steering configuration.
- A running Nav2 stack configured for its actual footprint, speed, turning
  limits, obstacle sensors, map/localization, TF and simulation time.
- `<namespace>/navigate_to_pose`, its action status/cancellation services,
  `<namespace>/bt_navigator/get_state`, and fresh valid
  `<namespace>/odom` using simulation timestamps. Remap its odometry topic if
  necessary. Its own Nav2 stack must route velocity commands to its controller.
- The same currently supported Windows/Jazzy/Zenoh runtime as this extension.

External mode does **not** launch the warehouse Nav2 configuration or require
its occupancy map. Readiness requires the navigator to be active and odometry
to be fresh (within 0.5 seconds) and finite with a normalized orientation.
Lifecycle/odometry loss reports an error, pauses simulation and requests
navigation cancellation. Stop also pauses the Isaac timeline and cancels
NavigateToPose goals in the selected namespace; use a robot-specific namespace,
since cancellation applies to all such goals in that namespace. This is a
simulation stop, not an emergency stop for physical hardware or other
independently running controllers.

The warehouse Generate map, Z02/Z03/charger missions, 10-15 cm docking and Reset
are intentionally not applied to unknown assets. Use their own map/SLAM,
destinations, docking calibration and reset controls. No universal docking
clearance can be inferred from a prim name. No second asset was available for
a live replay: portability is verified with isolated scene/controller tests,
not certified for every forklift asset.

Portable-controller validation passes **231 discovered tests**. Execution
coverage is 93% robot discovery, 92% extension lifecycle and 87% ROS mission
client; Pylance syntax checks pass for all three changed production modules.
A read-only check of the actual bundled assembly selects
`/World/Forklift_B01_PR_V_NVD_01`, confirms no persisted Nav2 Action Graph,
and leaves its root layer unchanged.

Maps are generated and automatically discovered only under this extension's
[maps](maps) folder, in unique `map-YYYYMMDD-HHMMSS-microseconds` directories.
`WAREHOUSE_MAP_OUTPUT` no longer redirects output outside the extension.
Existing PNG/YAML/scene sidecars remain intact. Generate again after changes
to warehouse geometry.

### Generate a map without launching Isaac Sim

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

The CLI calls the same bundled `generate_map` function as the UI. It projects
original scene polygons into a **5 cm** world-XY grid, clipped to the
forklift-height band, excludes the forklift, and includes **1 cm** detailed
conveyor/charger semantic masks. The Z03 coincident conveyor and protected
pallets use the same commissioned selection as the GUI.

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

### Collected assembly map verification

The supplied collected assembly was exported successfully at 5 cm resolution:
[Nav2 map](maps/map-20261207-121855-891778/map.yaml),
[occupancy image](maps/map-20261207-121855-891778/map.png), and
[scene metadata](maps/map-20261207-121855-891778/scene.json).
It contains 3,087 x 4,579 cells: 1,120,272 occupied, 12,192,014 free, and
823,087 unknown, plus 14 detailed semantic regions with 28 mask images.

Temporary reference repairs handle missing tote-box/grill assets, two broken
Stingray guard references, and a truck self-reference. The connected-floor
scanline traversal avoids repeatedly queueing the same free cells.
Saved-map validation reapplies the same temporary geometry preparation used
during generation, avoiding mismatches in repaired aggregate bounds.

After relocation into `warehouse.vehicles`, the saved map and every semantic
mask were validated again against the supplied assembly. The source root
fingerprint remained unchanged. This validates static mapping, not a physical
mission replay or end-to-end Phase 1 acceptance.

### Earlier standalone map verification

Use the approximately 804 MB
[scenes/Final_Assembly.usd](scenes/Final_Assembly.usd) for the developer handoff.
Its complete composed geometry and physics are stored in that single file.
Conveyor component boundaries are embedded as mapping metadata so flattening
does not lose precision-docking target identities.

The regenerated map is
[maps/map-20261202-112654-808738/map.yaml](maps/map-20261202-112654-808738/map.yaml),
with [occupancy image](maps/map-20261202-112654-808738/map.png) and
[scene metadata](maps/map-20261202-112654-808738/scene.json).
Generation verified that the assembly used **one persisted USD layer** and
no external USD composition dependencies. External image reads were blocked;
H2 required **zero blueprint-image reads**. Generated images were reopened
normally for integrity validation.

The occupancy image and all **28 semantic-mask images** are bit-for-bit
identical to the earlier commissioned map below. Geometry fingerprints also
match. Both conveyor corridors and all four rear-first charger corridors
pass the existing collider-envelope and clearance checks using the standalone
scene. The new map metadata identifies the standalone scene, not the original
referenced assembly. The original source assembly was not modified.

All **214 discovered tests** pass. Focused exporter coverage is 91% standalone
scene exporter and 87% map exporter. Pylance syntax checks pass for the changed
production modules. This verifies map generation and static docking corridors,
not another motion replay. Baking all geometry increases scene size and can
make map generation slower than the original referenced scene.

### Earlier referenced-scene local map verification

The generated map is
[maps/map-20261202-101909-880353/map.yaml](maps/map-20261202-101909-880353/map.yaml),
with [occupancy image](maps/map-20261202-101909-880353/map.png) and
[scene metadata](maps/map-20261202-101909-880353/scene.json).
It contains **3087 x 4579 cells at 0.05 m**, with 935,081 occupied,
12,461,188 free and 739,104 unknown cells. All **14 semantic regions** use
0.01 m resolution; both Z03 pallet subtrees remain protected.

Validation reopened the real scene and map, verified the geometry
fingerprint and every semantic-mask checksum, and checked the commissioned
forklift collider envelope, both conveyor docking corridors, and all four
rear-first charger corridors. Automatic discovery finds this local map.
The source USD file remained unchanged.

The full discovered suite passes **203 tests**. The focused map/UI/helper
run, including 44 bundled base lifecycle regressions, passes 150 tests.
Clean execution coverage is 86% offline exporter, 93% helper loader,
100% shared map configuration, 83% occupancy, 87% bundled base UI, and 92%
Nav2 UI. All 22 production Python modules pass syntax parsing. This is a
map-generation and static-corridor verification, not a new motion replay.

## Movement architecture

```text
Extension Start / waypoint buttons
  -> external pixi ComputePathThroughPoses / FollowPath / BackUp action client
  -> Nav2 Smac Hybrid (Dubins built-in routes, Reeds-Shepp default/FMS routes)
  -> Nav2 regulated pure-pursuit controller or BackUp behavior
  -> ROS2 /forklift_agv/cmd_vel
  -> Action Graph Twist subscriber and command safety gate
  -> Action Graph rear-steering conversion
  -> articulation steering-position / rear-wheel-velocity controllers
  -> PhysX wheel motion
  -> measured pose / odometry / TF / clock back to ROS2
```

The session-only graph appears at `/ForkliftAGVNav2Graph`. Its ScriptNodes
perform rear-steering conversion and command gating; native graph nodes
subscribe/publish ROS2 messages and drive the joints. There is no transform
animation or local-motion fallback. Nav2 plans and executes built-in transit
between commissioned staging poses; the shared helper supplies conservative
footprint checks for the extra departure reverse. A separate
`/forklift_agv/docking` Nav2 controller performs the final
approach and reverse through `/forklift_agv/docking/cmd_vel`. The Action Graph
accepts only the velocity source authorized for the current phase.

### Pickup approach targets

The built-in mission uses these commissioned service faces:

- Z02: `/World/ASRS_scene/conveyers/Conveyor_Pellet_New_05`, facing north.
- Z03: `/World/Sortingconveyor_subassembly/Sorting_Assembly/Conveyors_Pallets/Conveyor_Pallets/Conveyor_Pellet_New_15`, facing west.

Each approach has a staging pose 2 m behind a goal whose fork tips are
nominally 11.5 cm from the conveyor component's bounding-box face. Transit uses
the unchanged circular footprint and ordinary goal tolerances. After stopping,
the dedicated docking controller uses a rectangle enclosing the commissioned
colliders, 3 cm target padding, up to 0.36 m/s approach speed, 0.04 m/s final
creep, 5 mm position tolerance, 0.025 rad heading tolerance, and a 0.4 m tracking/curvature
lookahead. Nav2 collision detection stays on.
The map-validated service-face offset is 0.6 m from the lower lateral bound.
The ROS client constructs a single forward cubic approach from fresh measured
odometry, with endpoint heading constraints and at least a 2 m turning radius.
The entire sampled path must pass the semantic guard before submission to
Nav2 FollowPath. This avoids global-planner searches and unnecessary loops for
the final 2 m. Staging errors beyond the verified envelope fail explicitly.

The Action Graph additionally checks the full rectangular envelope and its
next half-second sweep against the detailed semantic masks, keeping 15 cm
padding around non-target/pallet/unknown geometry. Outside the local map is
blocked. A phase handshake installs this guard before a docking action can
command the wheels. Forklift colliders and current conveyor bounds are checked
before planning; mismatches or blocked corridors fail explicitly.

Arrival is accepted only after fresh stationary odometry confirms a calculated
9-14 cm fork-tip gap, at most 2.5 cm lateral error, and at most 0.04 rad heading
error. The gap is relative to the mapped component face, not a sensor-measured
surface or pallet distance. The automatic mission then reverses 2 m through
the dedicated Nav2 BackUp behavior with the same guard. It follows this with
a 1 m clearance reverse through the ordinary Nav2 BackUp behavior and its
conservative circular costmap. Every sampled clearance-reverse position must
be footprint-free on the saved map before any mission motion starts. Separate conveyor
commands stay docked; the next command first reverses. A failed approach never
advances the mission. Stop/cancel disarms both velocity sources.
Subsequent planning uses the measured articulation pose while physics is
paused, including rebinding after extension reload. USD transforms can still
contain the authored starting position and must not suppress a required
departure reverse. Authored transforms are used only when the timeline is
stopped and its physics view is no longer valid.
The centered gap and tighter position tolerance accommodate simultaneous
heading error and a 5 mm settling margin within the 9-14 cm acceptance band.

GUI tests measured less than half the earlier precision-action time; final
creep and approach slowdown are included, but transit and reversing are not
sped up. Its 0.36 m/s command cap is enforced by the same sampled
half-second swept-envelope guard; higher speed checks a longer swept distance.
Collision checks, steering limits, stop/cancel and the 15 cm non-target margin
remain enabled. Reverse speed remains 0.15 m/s.

An additional 10-15 cm advance from the old 12.5 cm target is not supported
by the current collision model. The cab collider reaches 3.2 cm beyond the
fork tips, and near-contact goals fail the real semantic-map checks. Static
pose-error probes allowed 10.5 cm at both conveyors; the selected 11.5 cm
target retains additional room for the final creep's braking sweep. It is
only 1 cm closer, not a contact-docking mode.

This is simulation navigation, not contact docking or box pickup/drop
handling; forks remain fixed. Regenerate the map if geometry changes.
If the commissioned service corridor is blocked, the planner reports an error
instead of substituting an unrelated conveyor.

### Rear-first charger parking and route selection

The commissioned four-bay charger is
`/World/sm_Forklift_charger_a01_01`. Its four floor-glass mesh centers define
bay alignment. The forklift faces west and reverses east toward the west
bounding-box face, targeting 12.5 cm clearance from the enclosing rear-body
plane. The measured rear body extends 1.69895 m behind the chassis reference;
the guard uses the conservative 1.70 m extent. Bays with obstructed sampled
corridors are excluded with a logged reason; no clear bay is an explicit error.
Moved geometry, unsupported orientation or missing bay markers require
recommissioning/map regeneration.

Nav2 `ReverseDock` FollowPath tracks the reverse cubic with reversing enabled;
the conveyor controller remains forward-only. The charger uses the same
0.36 m/s cap, 0.04 m/s final creep, collision detection and semantic guard,
with 1 cm position and 0.012 rad controller heading tolerances. The charger-only
position tolerance avoids a measured 6-7 mm lateral residual causing repeated
forward/reverse corrections and a progress timeout; the tighter heading
tolerance retains the rear-corner clearance budget. Conveyor tolerances are
unchanged. After stopping,
fresh odometry must confirm both enclosing rear corners are 10-15 cm from the
mapped face, with at most 2.5 cm lateral and 0.04 rad heading error.
This confirms **parking alignment only**, not contact, a connected cable,
electrical charging or an FMS charging handshake.

Before each built-in transit, the client queries Nav2's `ForwardOnly`
`ComputePathThroughPoses` action from fresh measured odometry. It compares
direct and H2-assisted candidates, including every clear charger bay.
For start-to-staging distances over 20 m it also compares a route split at
the geometric midpoint, oriented toward the target. Splitting the bounded
search can find shorter feasible paths when a single long search times out;
the midpoint is only a planning hint, never a commanded straight-line shortcut.
Both segments must succeed through Nav2 with the existing collision footprint
and 2 m turning radius. Blocked midpoint candidates are discarded, and H2
remains an available fallback. Short searches keep their existing alternatives.
H2 heading follows the onward direction. Travel time is estimated from path
length, heading change and the configured 1.5 m/s cruise/curvature regulation;
total turning and distance break ties. Candidates whose distance-only lower
bound cannot beat an already feasible route are not queried. These are
geometric estimates, not measured trip times or a calibrated energy model;
global time/energy optimality is not claimed.

The selected **actual Nav2 path** is passed to the ordinary Nav2 FollowPath
server. H2 or a midpoint, if selected, is an interior path point rather than
an extra stop/turn. Status identifies direct, midpoint-assisted or H2-assisted
routing explicitly. Stationary handoffs remain at precision staging poses.
Planning failure, cancellation, stale odometry and action failure never
advance into docking. External/FMS NavigateToPose behavior is unchanged.

### Detailed docking maps

With the timeline stopped, **Generate map** in this Nav2 extension also
generates 1 cm local obstacle masks around each mapped Z02 conveyor and the
specified Z03 conveyor, plus the complete charger bank. The usual Nav2 map remains unchanged in format and
resolution. Each local region extends up to 6 m beyond its target bounds,
clipped to the main map.

The masks separate the selected conveyor or charger from other geometry. Overlapping
geometry is retained in both masks where appropriate; the named pallet
subtree and unknown main-map cells remain in the other-obstacle mask. The Z03
pallet must exist or generation fails. Files and their metadata are checked
when loading. An older map can still be used for ordinary navigation, but has
no detailed masks; generate a new map to obtain them. The original movement
extension's Generate map button does not create these masks.

In the commissioned scene, Z03 conveyor 22 duplicates conveyor 15 at the same
world pose. When conveyor 22 is present, map generation verifies that its
geometry and transforms match conveyor 15 exactly before grouping the two as
the target; a mismatch fails generation. Both corresponding pallet subtrees
remain non-target obstacles. Existing maps retain their original masks; select
**Generate map** to produce the updated semantic region.

The shared
`warehouse_forklift.occupancy.load_obstacle_masks(directory, conveyor_prim)`
returns a local `MapGrid` and Boolean `target` and `other` arrays in ROS grid
orientation (+Y upward). First validate that the map still matches the live
scene using the normal saved-map validation; loading masks alone does not
revalidate the USD. The `other` array includes unknown cells; outside the
local grid must also be treated as blocked. The target mask identifies the
whole target component except protected pallet descendants, not an approved
contact face. The configured service face and the guard retain clearance from both masks,
including overlapping target and other pixels.

These are static, height-band projections, not a sensor or a physical
clearance guarantee. Grid resolution, geometry uncertainty, localization,
braking, and actual collider contacts still need validation. The precision
phase consumes these masks in addition to Nav2's costmap checks. Generating
them alone does not establish physical clearance or change FMS goal behavior.

Nav2 uses the static occupancy map, the measured swept forklift radius, and
0.15 m footprint padding during transit. Precision maneuvers use the separate
rectangle and semantic guard described above. Nav2 owns path following and
collision prediction; the graph adds a stop-only clearance check, not a
second path follower. External/FMS transit uses reverse-capable Reeds-Shepp
planning by default; built-in transit explicitly uses Dubins to avoid
untrackable reversing cusps. Both retain the same circular collision envelope.
The built-in mission invokes Nav2's collision-checked BackUp behavior
for straight reverse departures. The saved map must contain clearance along
the entire planned retreat; the action also checks the local costmap while
moving. Backup uses 0.15 m/s, waits for fresh stationary odometry before and
after reversing, and aborts on collision, timeout, cancellation, or missing
odometry. The graph's rear-steering conversion supports signed velocity.
The radius uses oriented bounds of the visible chassis geometry, so turning
the vehicle does not inflate the footprint merely because its world-aligned
bounding box becomes larger.
Reverse-capable transit is enabled by default. Set
`FORKLIFT_NAV2_ALLOW_REVERSE=0` to explicitly request forward-only transit;
some departures then have no drivable path with the conservative footprint.
The old `FORKLIFT_NAV2_EXPERIMENTAL_REVERSE` setting is accepted only as a
fallback when the new variable is absent. Restart Isaac after changing the
setting; it does not reconfigure an already-running or externally owned stack.
In-place rotation and spin recovery are disabled. Each goal uses
one static-map path; this configuration does not replan around live obstacles.
Route planning and collision checking reduce risk but cannot guarantee a
collision-free run: moving obstacles are not sensed, and the final Nav2 path
and actual warehouse contacts require interactive validation.
If Nav2 aborts a goal, the status includes its planner or controller error
code when available. Check the Isaac log for the underlying Nav2 message:
for example, "detected collision ahead" means the controller stopped for a
predicted costmap collision. Inspect the robot position, path, and costmap
before retrying; do not disable collision checking to force the route.
The local goal selector permits tighter turns than the configured
Nav2 planner. A local route therefore does not prove that Nav2
can reach the selected poses; Nav2 reports an error if its own planning fails.

The cruise target is **1.5 m/s**,
regulated down for curves, obstacles, and
goal approaches. The planner uses a 2.0 m minimum turning radius, leaving
margin inside the physical 60-degree steering limit. Velocity-scaled path
lookahead is bounded to 0.6-1.5 m with a 1.0 s lookahead time. A fixed 0.6 m
curvature lookahead with goal extrapolation tracks the final staging turn.
Curvature regulation starts below a 5 m radius to slow earlier for turns.
An instrumented GUI replay stopped for a predicted collision (Nav2 error 106)
before precision docking. Its closest staging distance was 0.774 m, but closer
inspection showed that the planned route itself reversed beyond staging.
Reduced-speed tracking stayed within about 5 cm of that route, then exceeded
the physical steering limit at the reversal cusp; tuning alone was not a fix.
Built-in transit therefore explicitly selects the `ForwardOnly` Dubins planner.
An external stack serving built-in missions must provide that planner,
ComputePathThroughPoses and ordinary FollowPath actions. Explicit `forward`
NavigateToPose commands still use `nav2_forward.xml`; FMS/default goals retain
their original behavior tree.
Built-in transit does not inherit reverse cusps near conveyors.
After Z02 docking and a 2 m reverse succeeded in the GUI, forward transit to
Z03 still failed with 208. Read-only Nav2 planning probes found that an extra
1 m reverse made this departure feasible; Z03 also needed more than its initial
2 m reverse to turn toward H2. Both built-in departures now include that extra
1 m. `GridBased` remains Reeds-Shepp for ordinary external/FMS goals.
Both planners retain the same 2 m turning radius, collision footprint and
padding; precision docking and explicit reverse departures remain separate
Nav2 actions.
The larger rolling costmap and approach slowdown provide additional braking
room, but do not guarantee stopping before an obstacle.
The graph rejects unsupported axes, nonfinite commands, impossible steering,
and speeds above 2.25 m/s. A 0.5-second simulation-time command timeout disarms a
moving drive. It follows the same clock as PhysX and Nav2, so a host scheduling
stall does not falsely expire commands while physics is not advancing.
An explicit zero command stays stopped while Nav2 plans the next
waypoint; it does not trip the motion watchdog.
Commands with both speed below 0.03 m/s and yaw rate below 0.03 rad/s are
treated as stopped: tiny command residuals do not try to rotate an essentially
stationary rear-steered vehicle.
Only one of the two forklift extensions may control the articulation.

### Interfaces

| Interface | Name |
|---|---|
| Navigation action | `/forklift_agv/navigate_to_pose` |
| Reverse behavior action | `/forklift_agv/backup` |
| Guarded precision approach | `/forklift_agv/docking/follow_path` |
| Guarded precision reverse | `/forklift_agv/docking/backup` |
| Precision velocity input | `/forklift_agv/docking/cmd_vel` |
| Velocity input | `/forklift_agv/cmd_vel` (`geometry_msgs/Twist`, unstamped) |
| Odometry | `/forklift_agv/odom` |
| Joint states | `/forklift_agv/joint_states` |
| Clock | `/clock` |
| Transforms | `/tf` |
| Frame chain | `forklift_agv/map` -> `forklift_agv/odom` -> `forklift_agv/base_link` |

This simulation uses **ground-truth localization**, not AMCL/SLAM:
map-to-odom is identity and odom-to-base comes from measured PhysX pose.
Odometry pose is in the odom frame and measured twist is explicitly rotated
into the base frame before graph publication.
There is no lidar/dynamic-obstacle layer or box pickup/drop handling.
Do not use this configuration as a physical-robot safety controller.

### FMS and RViz2 integration

The **Run AGV Mission** button initializes the forklift articulation and
Nav2 connection without submitting the extension's built-in mission. Once
enabled, the FMS can submit `nav2_msgs/action/NavigateToPose` goals to
`/forklift_agv/navigate_to_pose`; goals must use the `forklift_agv/map` frame
and positions in meters. The extension's built-in mission and waypoint buttons
remain available when FMS control is stopped. Use only one goal source at a
time. **Stop** disarms the wheel controller, requests cancellation of all
goals on this robot's Nav2 action, and waits for terminal cancellation before
allowing Reset or another mission.

Nav2 can be owned by this extension (default) or started externally by the FMS.
For an external Nav2/FMS-managed stack, set `FORKLIFT_NAV2_AUTOSTART=0` before
launching Isaac and provide active Nav2 servers with the interfaces above,
including the collision-checked BackUp behavior for built-in missions and
conveyor departures. BackUp must publish unstamped Twist commands to
`/forklift_agv/cmd_vel` and use the local costmap and forklift footprint.
Built-in docking also requires the dedicated docking servers and lifecycle
manager from this extension's launcher. Do not send FMS goals directly to the
precision actions: their velocity source is rejected unless the built-in
mission has installed the semantic clearance guard. Ordinary FMS
NavigateToPose goals retain the transit footprint and do not automatically dock.
Isaac, Nav2, FMS, and RViz2 must share the same ROS domain and Zenoh router.
Do not let the FMS publish directly to `cmd_vel`; Nav2's controller publishes
`/forklift_agv/cmd_vel`, which the extension validates and converts to wheel
commands.

When autostart is enabled, the launcher checks the ROS graph for existing
Nav2 servers in `/forklift_agv` and `/forklift_agv/docking` before starting its own. Wheels stay disarmed
until that check passes. If another stack is reported, stop the duplicate
through its owner before retrying; do not stop the Zenoh router. If the FMS
intentionally owns the Nav2 stack, use `FORKLIFT_NAV2_AUTOSTART=0` instead.
Do not use that setting to bypass an orphaned older stack: built-in docking
also requires the dedicated precision servers and their current configuration.
Graph discovery is time-limited and cannot guarantee detection of a stack
that appears later, so only one Nav2 owner should be started for the robot.
An owned stack that fails during startup is stopped before retrying, and the
original startup error remains visible instead of being replaced by its exit
code.

For RViz2, use `forklift_agv/map` as the **Fixed Frame**, display the map from
`/forklift_agv/map`, and enable simulation time. Configure the Nav2 panel to
use `/forklift_agv/navigate_to_pose`. The extension publishes `/tf`,
`/forklift_agv/odom`, `/forklift_agv/joint_states`, and `/clock`.
It does not publish lidar, camera, or `robot_description` data; RViz sensor
displays are unavailable, and a RobotModel display requires a separately
provided robot description.

### Environment and configuration

| Variable | Default / purpose |
|---|---|
| `FORKLIFT_NAV2_PIXI_WORKSPACE` | `C:\IsaacSim-ros_workspaces\jazzy_ws` |
| `FORKLIFT_NAV2_AUTOSTART` | `1`; set `0` to supply the configured Nav2 servers externally |
| `FORKLIFT_NAV2_ALLOW_REVERSE` | `1`; reverse-capable transit. Set `0` for forward-only transit |
| `RMW_IMPLEMENTATION` | Must be `rmw_zenoh_cpp` |
| `ROS_DISTRO` | Must be `jazzy` |
| `ROS_DOMAIN_ID` | Inherited from the existing ROS environment |
| `WAREHOUSE_MAP_RESOLUTION` | GUI generation resolution in meters; default `0.05` |

[Nav2 parameters](config/nav2.yaml) and the
[no-spin behavior tree](config/nav2_no_spin.xml) are extension-local.
The minimal [launcher](config/nav2_launch.py) starts map, planner,
controller, behavior, navigator, and lifecycle servers in the `forklift_agv` namespace.
Built-in missions wait for the navigator and precision controller to become
lifecycle-active before sending goals. External FMS transit requires only the
normal navigator; it does not depend on the precision servers.
Cold startup can take time; the UI reports that wheels remain stopped. During
navigation the displayed distance is Nav2's remaining path distance to the
current goal, or remaining reverse distance for BackUp, not the distance for
the whole mission. If feedback stops for 10 seconds, the UI replaces the last
number with a waiting message. If the navigator becomes inactive or its
lifecycle service stops responding, the extension disarms the wheels and
reports the failure; it does not treat proximity as proof of mission success.
Resolve the Nav2 lifecycle failure and restart the extension before retrying.

Sidecars run in the existing pixi environment, using its Python directly when
already activated to avoid Windows nested-activation command-length failures.
Otherwise `pixi run --as-is` is used. Isaac Python hooks are removed from child
processes. Disabling the extension stops only the processes it owns; it does
not stop the Zenoh router or external Nav2 servers.
On Windows, each sidecar starts suspended and is assigned to a non-inheritable
kill-on-close job before resuming. Windows therefore removes its entire owned
process tree on extension cleanup or Isaac exit, including an abrupt exit.
Descendants are still removed if a launcher exits before cleanup. Failure to
establish that ownership aborts startup rather than launching untracked servers.
Restart Isaac after updating this cleanup code; an already-imported extension
continues using its previous Python implementation.
Cleanup validation passes the full 121-test suite, with 88% coverage of the
process module. Controlled Windows probes also verified normal close,
launcher exit before cleanup, abrupt owner exit, and abrupt owner exit through
a pixi wrapper; all owned child and grandchild processes exited.

## Visible motion in Isaac Sim

Isaac Sim 6 uses the Fabric scene delegate. Tensor poses, wheel joint states
and ROS odometry can advance while the viewport still displays the authored
starting pose if PhysX-to-Fabric output is missing; enabling USD updates alone
does not fix that mismatch.

This extension depends on the built-in `omni.physx.fabric` extension, enables
its rigid-body transform output, and publishes current physics transforms to
Fabric on each active update. This copies simulation results to the renderer;
it does not animate the truck, step physics again, or change Nav2 commands.
The output flags are restored on extension shutdown unless subsequently
changed by the user. A rendering synchronization error stops navigation and
is shown in the status panel.

The GUI verification showed the rendered forklift leaving the charging area,
matching advancing ROS odometry, and subsequently completing the Z02 docking
command. The fixed perspective camera does not automatically follow it.
Select the forklift chassis and frame the selection to inspect its new
location. This verification is not another full-mission replay.

## Tests and commissioning

Run the unit suite in an environment with the existing Isaac USD/PhysX schema,
NumPy, and psutil dependencies:

```powershell
python -m unittest discover -s tests
```

Tests use in-memory USD and fakes for UI, ROS actions, processes, and time.
They cover command limits/timeouts, rear-steering conversion, graph wiring,
sequential actions, pending-goal cancellation, map/start/reset lifecycle,
single-controller ownership, stale messages, and process cleanup.

### Z03 midpoint-route GUI commissioning

Read-only probes reproduced Nav2 error **307 (TIMEOUT)** on the direct
Z03-to-charger search. That failure did not prove the corridor was blocked:
splitting the search at a flow-aligned midpoint found a shorter valid path.
Planner parameters, collision margins, steering limits and docking controls
were unchanged.

A subsequent uninterrupted GUI replay completed all **11 motion actions**
with Nav2 status 4, including stationary verification at both conveyors and
reverse parking at charger bay 4. All three transit legs selected
midpoint-assisted paths, without visiting H2 or stopping at the midpoint.

| Leg | Previous / new Nav2 path length | Previous / new observed action time |
|---|---|---|
| Charger departure to Z02 | 52.15 / 49.99 m | 50.00 / 50.27 s |
| Z02 departure to Z03 | 30.26 / 29.72 m | 32.22 / 27.38 s |
| Z03 departure to charger | 55.78 / 44.95 m | 55.67 / 44.73 s |

The return path was **19.4% shorter**, with **10.93 simulation seconds**
less transit driving. First-action active to last-action success improved
from **253.47 to 246.02 simulation seconds**, including intermediate planning
and stationary handoffs. Additional candidate searches consume time, so
whole-mission savings are smaller than driving-time savings.

Stationary measured clearances were **10.95-12.30 cm** at Z02 fork tips,
**11.21-12.08 cm** at Z03 fork tips, and **12.46-13.37 cm** at the charger
rear-body corners. Z03 lateral / heading error was 0.39 mm / 0.45 degrees;
charger error was 6.72 mm / 0.46 degrees. Parking still does not confirm
electrical charging. The original scene was not saved or overwritten.

All **110 focused routing, ROS-client and extension tests** pass. Clean
execution coverage is 100% routing, 87% ROS-client and 92% extension.
Resolved call-site checks pass; the editor still reports its existing
unresolved ROS imports outside the ROS environment. Actual ROS/Nav2 planning
and motion were verified in the configured ROS environment.

### Full-mission GUI commissioning before midpoint candidates

The regenerated map contains 14 validated detailed regions, including the
charger. An uninterrupted GUI mission started rear-parked at charger bay 4,
departed forward under the precision guard, visited Z02 and Z03, performed
both two-phase conveyor reverse departures, and returned rear-first to bay 4.
All **11 motion actions succeeded** with Nav2 status 4. First-action active to
last-action success took **253.47 simulation seconds**, including intermediate
planning and stationary handoffs, excluding stack startup and final stationary
verification. Stationary verification also passed.

| Target | Precision-action time | Stationary mapped face gaps | Lateral / heading error |
|---|---|---|---|
| Z02 fork tips | 12.20 s | 10.93-12.25 cm | 1.46 mm / 0.69 degrees |
| Z03 fork tips | 12.22 s | 10.89-12.15 cm | 1.38 mm / 0.66 degrees |
| Charger rear-body corners | 11.93 s | 12.50-13.47 cm | 6.28 mm / 0.49 degrees |

Forward departure from the charger took 11.52 simulation seconds.
The selected Nav2 transit paths were:

| Leg | Selected route | Path length | Estimated / observed action time |
|---|---|---|---|
| Charger departure to Z02 | H2-assisted, no intermediate stop | 52.15 m | 42.68 / 50.00 s |
| Z02 departure to Z03 | Direct | 30.26 m | 24.93 / 32.22 s |
| Z03 departure to charger | H2-assisted, no intermediate stop | 55.78 m | 48.56 / 55.67 s |

H2 was selected only after comparing Nav2 route costs, not forced into the
mission. A separate reset-to-charger test selected a direct 14.07 m path to
bay 4; transit took 28.58 simulation seconds and reverse parking 11.93 s.
Its stationary rear-body gaps were 12.46-13.37 cm. Precision commands during
that reverse action ranged from -0.36 to 0 m/s, without forward corrections.
The initial 5 mm charger checker had stalled at a 6-7 mm lateral residual;
the charger-only 1 cm / 0.012 rad checker fixed that failure while preserving
the tested rear-corner error budget. Live parameter readback confirmed those
tolerances, reverse tracking and collision detection enabled, and conveyor
reverse tracking disabled.

The final unit suite passes **155 tests**, and all **44 shared occupancy tests**
pass. A clean built-in line-tracer run measured 95% docking, 92% extension,
87% ROS-client and 100% routing execution coverage. Pylance syntax checks and
changed-signature call-site checks pass. These are simulated pose/map
measurements, not contact sensing, energy consumption or electrical charging
verification. The original scene was not saved or overwritten.

### Earlier precision commissioning evidence

The earlier conveyor-only semantic-map export preserves the transit occupancy image and
scene signature, contains 13 detailed regions, and protects both coincident
Z03 pallet subtrees. Unit tests cover the approach curve, complete-path and
per-command clearance checks, source arbitration, phase authorization,
measured arrival, and canceled/failed docking.

Earlier GUI destination tests completed both closer/faster precision
approaches with Nav2 status 4. Timing is FollowPath active-to-success on the
simulation clock, not host wall time:

| Target | Earlier time | Faster time | Speedup | Stationary fork-tip face gaps | Lateral / heading error |
|---|---|---|---|---|---|
| Z02 | 26.02 s | 12.20 s | 2.13x | 10.94-12.30 cm | 1.52 mm / 0.71 degrees |
| Z03 | 26.00 s | 12.08 s | 2.15x | 11.48-11.86 cm | 0.06 mm / 0.20 degrees |

These approaches started approximately 2.19 m from their respective goals.
Live parameter readback confirmed 0.36 m/s cruise, 0.04 m/s final creep,
5 mm / 0.025 rad goal tolerances, and collision detection enabled.
Both stationary results passed the configured arrival check.

An intervening manual Z03 command aborted with planner error 205: planning
had read the authored USD start instead of the paused articulation pose,
omitting the departure reverse. The corrected pose selection has regressions
for paused motion, rebind after reload, invalid physics reads, and stopped
timelines. The successful Z03 repeat began near the authored starting pose
after reload; it does not establish a successful consecutive dock-to-dock
departure or a new uninterrupted full mission.

The earlier instrumented GUI replay at the 12.5 cm target completed both conveyor
arrivals, both precision docks, both two-phase reverse departures, and the
return to H2. All five recorded transit plans had zero reverse segments.

| GUI target | Calculated fork-tip face gaps | Lateral error | Heading error | Guarded + clearance reverse |
|---|---|---|---|---|
| Z02 | 11.84-13.23 cm | 1.78 mm | 0.73 degrees | 2.002 + 1.001 m |
| Z03 | 11.94-13.21 cm | 1.25 mm | 0.66 degrees | 2.002 + 1.001 m |

The final charging leg received a client cancellation (status 5) 0.429 m from
its selected goal, and the UI showed Reset. A separately approved Charging
Station command from that reset pose subsequently completed with Nav2 status 4,
0.200 m from its selected approach, within the ordinary 0.2 m goal tolerance.
This is not evidence of an uninterrupted eleven-step automatic mission.
An earlier built-in line-tracer run
measured 91% coverage for the extension and 81% for the ROS client; Pylance syntax checks
pass. Live ROS parameter readback verified forward-only built-in planning,
the retained Reeds-Shepp default, collision detection, and 15 cm transit padding.

The earlier headless warehouse replay completed the previous nine-step mission from the
authored starting pose: H2, Z02 staging/docking/reverse, Z03
staging/docking/reverse, H2, and the charging-station approach. It used the real
forklift articulation, Action Graph, Nav2 actions, and production semantic
guards, with collision checks enabled.

| Target | Calculated fork-tip face gaps | Lateral error | Heading error | Reverse travel |
|---|---|---|---|---|
| Z02 | 12.45-12.72 cm | 1.51 mm | 0.14 degrees | 2.014 m |
| Z03 | 11.61-13.47 cm | 2.13 mm | 0.97 degrees | 2.014 m |

These are stationary-odometry measurements relative to mapped component
faces, not sensor-measured surface distances or pickup/drop acceptance.
The docking-validation run passed 116 tests with 89% overall extension coverage; docking,
graph, extension, and ROS client coverage are each above 80%.

Earlier replays exposed three separate constraints: precision Smac planning
timed out (207), forward-only transit could not leave Z02 (208), and loose
precision tolerances allowed a 15.24 cm worst fork gap at Z03. Those earlier
headless tests used checked direct FollowPath approaches, Reeds-Shepp
transit, and a centered 12.5 cm goal with tighter position/tracking settings.
The current built-in route uses forward-only transit and the 11.5 cm target above.
It does not retry by weakening collision checks.

One cold start timed out before Nav2 became active; a subsequent start
reported a temporary Zenoh-router connection warning before activating.
Router availability remains an external prerequisite, and wheels remain
stopped while waiting for startup. PhysX also reports two pre-existing
StingRay meshes without collision points; these replays do not validate those
missing collision shapes or establish dynamic-obstacle safety.

### Earlier commissioning evidence

Native isolated PhysX tests have verified Zenoh graph publication/reception,
Nav2 lifecycle activation, straight navigation, curved navigation, and
sequential forward/reverse goals. With the default Dubins/pure-pursuit
configuration, a prior transit -> conveyor -> conveyor mission completed on
the saved warehouse occupancy map. That test does not validate the current
charging-station -> Z02 -> Z03 mission or its exact pallet targets.
An isolated Nav2 Reeds-Shepp and reverse-controller test reached the current
five mission goals, including the return to charging, on the saved map with a
kinematic vehicle model and the command gate. This is not a PhysX or
warehouse-collider test; reverse was still opt-in at that commissioning stage.
In an isolated flat-ground PhysX test using the real Action Graph and
articulation, steady forward speed increased from 1.5092 m/s to 3.0187 m/s
when the command was doubled; steady reverse reached -3.0138 m/s. After a
3.0 m/s forward command, the chassis traveled about 4.68 m while stopping.
Those higher commands were enabled only for the test. In a separate
Reeds-Shepp/Nav2 replay at a 3.0 m/s cruise setting, the gate rejected a
Z02-leg command exceeding the 60-degree steering limit. Longer curvature
lookaheads also produced progress failures. The 3.0 m/s setting and
untested reverse maneuvers must not be inferred safe from lower-speed route
tests; steering limits, braking, cusps, and warehouse contacts remain constraints.
An isolated flat-ground PhysX test with the real Action Graph measured
1.5092 m/s at the previous 1.5 m/s command and 2.2640 m/s at the new
2.25 m/s command (1.5001 times the measured baseline). After the new
command was set to zero, the chassis traveled about 2.64 m during the next
six seconds. A saved-map Nav2 replay with the updated configuration reached
Z02 and measured a 2.28 m/s peak, but its forward-only planner found no path
from Z02 to Z03. The fixture used static-map checks, not warehouse colliders,
so neither the full route nor obstacle stopping is accepted by these tests.
With explicit 2 m BackUp actions, a later isolated replay using the real
forklift articulation and Action Graph completed the full mission on the saved
map. The measured straight reverses were 2.019 m and 2.015 m. This fixture used
a flat physical floor with Nav2's saved-map obstacles, not warehouse colliders;
it does not validate live obstacles or production safety.
A separate-command replay previously hit a Nav2 collision-ahead abort when
returning directly from Z03. Routing the tested return through H2 succeeded in
the same type of flat-floor fixture. With that routing, a subsequent replay of
the separate Z02, Z03, and charging commands completed, holding at each
conveyor and reversing 2.017 m and 2.014 m on departure.
A later isolated replay loaded the commissioned warehouse, completed the
automatic mission, and measured reverses of 2.017 m and 2.018 m. Sampled
static-map clearance was at least 2.239 m. A separate-command warehouse replay
also completed, measuring reverses of 2.015 m and 2.016 m and less than 1.1 cm
drift while holding at each destination. PhysX reported two StingRay shell
meshes without points whose collision shapes were not created, so the replays
do not validate those colliders or establish live-obstacle safety.
With the initial charging leg removed, a warehouse replay aborted on the direct
return from Z03 because Nav2 predicted a collision. Routing that return via H2
completed in a return-only replay and a full mission replay; the latter
measured reverses of 2.015 m and 2.020 m. A separate return attempt stopped
when the map server heartbeat failed. These results do not establish that
intermittent controller, steering-limit, or lifecycle failures are resolved.
An exploratory 1 cm semantic-map scan found straight 2 m corridors for some
Z02 10 cm candidate poses using a rectangular envelope, 3 cm target padding,
and 15 cm non-target padding. The sampled Z03 candidate corridors had mapped
non-target cells inside the 15 cm envelope, including cells overlapping the
target mask at the fork rays. Scene inspection subsequently identified
coincident conveyor 22 as a contributor; an offline regenerated local mask
grouping the exact duplicate had no occupied cells in that sampled rectangular
Z03 corridor. This scan does not validate all scene references, physical
contacts, or navigation. Separate warehouse PhysX probes placed the forklift
already aligned 1 m behind a candidate and drove at 0.08 m/s: their final
fork-tip gaps to the component's bounding-box face were approximately 10.03 cm
at Z02 and 10.02 cm at Z03, with about 3.4 mm of post-command travel.
These were direct-drive stopping experiments, not collision-checked docking,
Nav2 staging, measured fork-to-surface distances, contact validation, or
reverse-departure tests. They do not enable 10 cm docking.
In subsequent Nav2 staging trials, the measured position errors were 0.196 m
at Z02 and 0.192 m at Z03. Tightening the Z02 Nav2 goal tolerances caused a
collision-ahead abort. An isolated Z02 PhysX trial tracked a low-speed curve
from the measured staging pose and stopped at a calculated 10.05 cm gap to the
conveyor bounding-box face, with 3.5 mm of post-command travel. Its static
semantic-map checks did not verify physical contacts, dynamic obstacles, a
Z03 approach, or a reverse departure. This trial is not integrated into the
mission and does not establish a safe 10 cm docking capability.
Further isolated Nav2 trials used a rectangular footprint enclosing the
commissioned collider bounds, a 0.03 m costmap padding, a 0.02 m position
tolerance, and a 0.04 rad yaw tolerance. Starting at the previously measured
staging poses, NavigateToPose followed by BackUp reached calculated fork-tip
gaps to the conveyor bounding-box faces of about 14.0 cm at Z02 and 14.2 cm
at Z03, then reversed approximately 2 m. The configured production footprint
and 0.15 m padding were not changed. With 0.075 m padding, the Z02 trial instead
aborted with a predicted collision before reaching the goal. These tests did
not validate actual surface clearance, contacts, the full mission, or preserve
the production clearance from other obstacles. They do not enable docking.
An offline export of the commissioned USD produced 12 Z02 and one Z03 local
1 cm semantic regions. All regions loaded successfully, the exact Z03 pallet
was listed as protected geometry, and the normal 5 cm occupancy image matched
the preceding commissioned map pixel-for-pixel. A fresh stage passed the
saved-map reuse validation. This validates map generation, not docking or
collision-free motion.
In earlier tests, peak commanded speed was 1.5 m/s and measured PhysX speed
reached 1.55 m/s;
native UI startup/cleanup also passed. These tests use the real forklift articulation on an isolated
ground plane, with map obstacles enforced by Nav2, not physical warehouse
colliders. Interactive desktop and physical-collider acceptance still require
checking in the actual opened warehouse scene.
There is no separate CI/deployment pipeline in this extension folder.

## Release notes

- Added guarded Nav2 conveyor docking, separate precision costmaps/controllers,
  explicit staging poses, measured arrival checks, and precision reverse
  departure without changing the transit collision envelope.
- Enabled matching Reeds-Shepp transit planning and reverse-capable pure
  pursuit to avoid forward-only dead ends after undocking.
- 0.1.0: Separate ROS2 Jazzy / Zenoh / Nav2 controller, session Action Graph,
  automatic mission and manual waypoint controls, shared saved-map/reset
  helpers, and owned-process cleanup.
