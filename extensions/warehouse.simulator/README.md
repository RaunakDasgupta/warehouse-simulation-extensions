# Warehouse Simulator

## Gate 0: repeatable workstation baseline

From the extensions root, run [the baseline tool](tools/gate0/baseline.py)
with `python` (the OpenUSD test interpreter). `--capture` creates a **new**
manifest; it is not a pass and must never replace a failed baseline.
Archive the manifest once and use `--verify` for subsequent runs. The same
input fingerprint covers all five extensions, the active scene/map,
storefront source/locks, installed version identifiers and the vendor Carter
entry layer. Verification requires access to the vendor URL; nested vendor
assets are not an offline mirror. Project credentials and databases are not
copied into the evidence.

```powershell
python .\warehouse.simulator\tools\gate0\baseline.py --capture C:\evidence\gate0-baseline.json
python .\warehouse.simulator\tools\gate0\run.py --baseline C:\evidence\gate0-baseline.json --output C:\evidence\gate0-run-01
```

Create the parent evidence directory first. The runner requires a **new** run
directory, the local ROS Jazzy pixi environment, Isaac Sim, and the supplied
storefront virtual environment with access to create/drop a disposable
database on local PostgreSQL. It verifies the baseline, checks the API, runs
an isolated ROS/PhysX wheel check, then verifies input identity again. A
resource guard, missed telemetry, cleanup failure or input drift is **not**
a pass. Never point backend test cleanup at the application database, use an
existing ROS domain for a movement check, or clear a guard to obtain a result.
Technical evidence does not grant docking, dispatch permission, or owner sign-off.

Enable `warehouse.simulator` to load or attach to the warehouse USD and run the
Phase 1 simulation. It depends on `warehouse.wms`, `warehouse.fms`,
`warehouse.vehicles`, and `warehouse.stations`, which own their respective API,
dispatch, motion, and station responsibilities.

The simulator writes runtime edits to the USD session layer. Configure the
scene with `exts."warehouse.simulator".scenePath` and the mission configuration
with `exts."warehouse.simulator".configPath`. Configure the existing WMS API
with `exts."warehouse.wms".apiUrl`; no storefront is created here.

## Extension layout

Install: see the [main README](../../README.md). Enable `warehouse.simulator`; its
manifest loads the five supporting extensions.
The former `warehouse.fulfillment` and `warehouse.forklift.nav2` IDs have been
replaced, not retained as compatibility extensions. The vehicle Python module
remains `forklift_nav2` so generated Action Graph scripts keep working.

## Running the fleet: WMS and FMS operating guide

This is the one place that says how the storefront/WMS, the Simulator, the Vehicles extension and the FMS are used together for a
run. The per-extension READMEs cover the details; the last-run status and what is still unproven live is in
[HANDOVER.md](HANDOVER.md).

### Who does what

| Part | Owns | Does not |
|---|---|---|
| Storefront API (the WMS) | Orders, stock, loads, the slot ledger, missions, the run and its epoch, route revisions, returns | Move a vehicle or edit the scene |
| **Simulator** window | Run buttons (Start simulation, Pause, Stop; the single steps under Run & results), scene effects (creates a load at its source port), commissioning flags (session layer only), starting the Nav2 stacks | Decide which vehicle drives where |
| **Vehicles** | Scoped wheel controls per vehicle, one namespaced Nav2 stack per vehicle (started 6 s apart; a stack is *running* only when every Nav2 server is lifecycle-active) | Take goals itself |
| **FMS** tab | Queue and scheduler, destination reservation, Nav2 path planning, traffic grants, one long-lived ROS worker per vehicle, pickup and placement confirmation, packing emulation, shipping receipt, step-aside for an idle vehicle that blocks a path | Create orders |
| **WMS** tab | A read view of orders, stock, loads, slots, transports; return decisions | Claim or update missions (the FMS does that through the same client) |

### Before you start (once per session)

1. **Storefront API on port 8001** with PostgreSQL running: from `C:\warehouse-simulation-extensions\storefront\backend`, `fastapi run --port 8001` (port 8000 is held by
   other software on some PCs and answers with an HTTPS redirect, which shows up as an SSL error). Set `DATABASE_URL` in the backend
   `.env` and a strong `WAREHOUSE_MISSION_TOKEN`; without a token every simulation route is disabled.
2. **The same `WAREHOUSE_MISSION_TOKEN` in the environment Isaac Sim starts from.** The WMS client reads it. If the storefront needs login
   for order and product views, also set `WAREHOUSE_STOREFRONT_TOKEN` (the mission token is never sent to those endpoints). The API
   address is `exts."warehouse.wms".apiUrl` (default `http://localhost:8001/api/v1`); override it on the command line with
   `--/exts/warehouse.wms/apiUrl=http://host:port/api/v1`.
3. **ROS 2 Jazzy through pixi, with the Zenoh router running.** The workspace is `FORKLIFT_NAV2_PIXI_WORKSPACE` (default
   `C:\IsaacSim-ros_workspaces\jazzy_ws`). In its own terminal run `pixi run zenoh` and leave it running: it is the only way the stacks,
   the FMS workers and Isaac's bridge find each other. Stopping it breaks navigation until it is restarted.
4. **Start Isaac Sim through pixi** so the stacks and workers inherit the ROS environment, with this folder on the extension path:
   `pixi run sim --ext-folder <folder that holds the six> --enable warehouse.simulator` (the Simulator manifest loads WMS, FMS, Vehicles, Stations and UI).
   Open [Final_Assembly.usd](Final_Assembly.usd) (an empty `scenePath` does this on a fresh stage) and **save it** before initializing a run:
   a run is bound to the scene's fingerprints.

### Running a run

**Start simulation** does all of steps 1–3 with one press, and before them sets up the lanes when no route graph is active (load the authored
network, validate, save; activated right after Play, because the gates read where the vehicles stand). It tries each step once and stops with the
reason at the first one that fails; press it again after correcting that. **Setup → Overview** says what is going on and what to press, and shows the steps. Its **Test** buttons drive one robot of a type
over its journey, empty, and back to its place; pressed before a run they start one with the orders on hold (**Start orders** releases them).
The single steps stay under
**Run & results**, for diagnosis:

1. **Discover & Validate** rereads the ports, missions and vehicles from the stage. It needs no storefront connection.
2. **Initialize Run** creates the run in the storefront. If no vehicle flag was set by hand it also commissions all five vehicles in
   simulation (estimated loaded radii 1.94 m pallet, 0.8 m carton, 1.4 m trolley; ports marked docking-validated; session layer only).
   The line above the buttons must read `ready`. A leftover `RecoveryHold` (after an API restart) is closed with **Stop**, then start again.
3. **Start** installs the scoped wheel controls, puts the five Nav2 stacks on *standby* and plays the timeline. The FMS starts a vehicle's
   stack only when it picks that vehicle for a job, or when a parked vehicle must step aside; the stack then stays up until Stop.
   **Vehicles → Start Nav2 stacks** still starts all five. Watch **Vehicles → Nav2 stacks**: a vehicle
   is *starting* until all its Nav2 servers are active, then *running*. The FMS starts one worker per vehicle when its stack is running and
   assigns no job to a vehicle before that. Expect minutes, not seconds, on this workstation.
4. **Automatic operation** (FMS tab, *Run the journeys automatically*, on by default). Orders come from the order source
   (`/exts/warehouse.wms/orderSource`: the shop's thin order API, or a scenario file); the extensions keep the warehouse ledger themselves
   (warehouse.wms `ledger.py`, in the schema `warehouse` of the store's database, which `WAREHOUSE_LEDGER_URL` names; it must be set). When the run has no work, the FMS
   asks for `demoReplenish` replenishment pallets, at the start of a run and whenever cartons move and no AGV has a pallet (orders come from
   the order source). Then every 2 s it reads loads, slots and transports and:
   claims each retail mission, asks the Simulator to create the load at its source port, queues the leg, reserves the destination slot,
   plans a Nav2 path, grants a non-conflicting corridor, follows it, confirms pickup and placement against the live chassis and the ledger,
   carries the load object with the vehicle, emulates packing (6 s, as the pseudo-vehicle `PACKING`), runs the second retail leg, posts the
   shipping receipt, sends the received load off 10 simulated seconds later (its port is free again and its object leaves the scene), and
   accepts replenishment deliveries. **Pause**, **Stop** and a `RecoveryHold` hold all of it.
5. **Operator overrides** (FMS tab): select a vehicle to pin new jobs to it (**Auto assign** unpins); choose a journey leg, enter the load ID
   and priority, **Check route**, **Dispatch (queued)**; **Source released** and **Destination placed** record a handoff by hand;
   **Replan** asks for another path before movement; **Cancel** cancels the selected job only; **Clear selected interlock** is for a stopped
   timeline after you have confirmed the robot is physically stopped and no goal is active. Do not send RViz goals while the FMS owns the fleet.
6. **WMS tab**: **Refresh from WMS** reads orders, products, stock, loads, slots, transports, returns and reconciliation. Select an order for its
   lines, load and fulfilment stepper. The only writes are the return decisions (Accepted, Rejected, Uncertain).

### Settings and environment

| Name | Where | Purpose |
|---|---|---|
| `WAREHOUSE_MISSION_TOKEN` | backend and Isaac environments | Bearer token for every simulation route; must match |
| `WAREHOUSE_STOREFRONT_TOKEN` | Isaac environment | Optional storefront login for order and product views |
| `exts."warehouse.wms".apiUrl` | setting | Storefront API base URL (default `http://localhost:8001/api/v1`) |
| `FORKLIFT_NAV2_PIXI_WORKSPACE` | Isaac environment | Pixi ROS workspace holding Nav2 and the FMS workers |
| `exts."warehouse.fms".demoRetail / demoBulk / demoReplenish` | settings | Demo work. `demoReplenish` (1) is how many pallets are asked for when a run starts, and again whenever cartons move and no AGV has a pallet; 0 turns it off. Orders come from the shop |
| `exts."warehouse.fms".dispatchSeconds` | setting | Simulated seconds a received load stands at its port before it is dispatched (10) |
| `exts."warehouse.simulator".enableLidar` | setting | Default `false`: the planar lidar crashes this Isaac build when the timeline plays |
| `RMW_IMPLEMENTATION=rmw_zenoh_cpp`, `ROS_DOMAIN_ID` | pixi environment | Set by `pixi run`; Isaac, the stacks and the workers must share them |

### When something does not move

| You see | Likely cause | Do |
|---|---|---|
| SSL error or no response from the API | Wrong port (8000 is another program) | Use 8001; check `apiUrl` |
| Discover & Validate or Initialize Run shows nothing, or `RecoveryHold` | API restarted, token mismatch or API down | Check the notice under the buttons; **Stop**, then **Start simulation** |
| A vehicle stays *starting* in Nav2 stacks | Nav2 servers not active yet, or ROS discovery is slow | Wait; confirm `pixi run zenoh` is running; after about 4 minutes the stack is restarted once, then marked failed |
| Job waits on "Waiting for X to clear the path" | A parked vehicle is in the path | The FMS asks that vehicle to step aside after 8 s, if its stack is running |
| `Interlocked` | A worker exit, lost telemetry, a corridor breach or a controls fault | Look at the vehicle: it stands still and its load is as shown. Then **Run & results > Disruptions > Inspected: go on**. It continues with its load; the others never stopped |
| Worker "timed out waiting for ..." | New ROS processes discover slowly while the simulation is busy | The worker is now long-lived (one discovery per vehicle); see HANDOVER for the live status |

### Dry-run harness

`python -B tools\dryrun\run.py --out <folder> --minutes 60`, with the backend's Python (for `psycopg` and the database password in its
`.env`), Isaac closed and the Zenoh router running. It makes a scratch PostgreSQL database for the
extensions' warehouse ledger, writes `scenario.json` from `--retail` and `--bulk`, and starts no storefront. Then Isaac with the extensions, and a driver that presses Initialize and
Start and logs poses, jobs, gate commands and Nav2 logs every ~5 s; it never drives a vehicle itself. Every run ends with `brief.txt`, the
key evidence on one screen. Steps and troubleshooting: `docs/WINDOWS_TEST.md` level 4.

## Phase 1 fleet scene

Open **[Final_Assembly.usd](Final_Assembly.usd)** or leave `scenePath` empty
on a fresh stage. Its geometry comes from the adjacent Vehicles extension's
standalone assembly, not the old missing `Assets` folders. Keep the two
extensions side by side. [Fleet missions](config/fleet_missions.usda) binds
the ports and transport legs to that geometry. Use the map identified by
`/World/Fleet.warehouse:map`; the collected December scene is a different layout.
The [vehicle layer](config/fleet_vehicles.usda) supplies the fleet roster.
Each record under `/World/Fleet/Vehicles` binds a robot prim, load role and
ROS namespace.
Both physical forklift articulations are children of `/World/Fleet/Vehicles`
(`AGV_01` and `AGV_02`). The original top-level forklift is inactive in this
scene; the standalone Vehicles assembly is unchanged.

### Route network

The fleet's lanes are authored as a draft in [fleet_routes.usda](config/fleet_routes.usda)
(`/World/Fleet/RouteNetwork`): port and charge-dock nodes at the real docking poses and
vehicle parking positions, lanes with a direction and the vehicle roles that fit them,
controlled junctions (capacity-one areas) with a holding point on every approach, and
optional narrow or one-way lane resources. `python tools\routes\generate.py` builds a first
draft from the occupancy map and the scene; `--write` rewrites the layer and would undo the pallet lanes below. The checked-in draft
validates with no issues against the real scene and map.

**The pallet lanes are the deck's blue AGV network** (slide 07) where it is painted on the scene's floor, since 2026-12-23: the south
spine J1–J3, the branch from J1, the loop round pallet processing (Z03), the west spine to J2, the ASRS approach, and the branch north
from J3. J1, J2 and J3 are the deck's. They were measured from two photos (floor and slide, which agree to about 1 m). Where they differ
from the paint:

| Place | Why |
|---|---|
| South spine west of J1 and east of J3: no lane | The scene's trailers stand on it |
| West side of the loop: 0.7 m further from Z03 | 1.5 m of room on the line, a loaded forklift needs 1.94 m |
| Last metres to each place (at most about 45 m of a trip in all) | The scene's equipment stands up to 10 m from where the deck draws it |
| From the J3 branch to the outbound pallet places | They lie between the ends of the Z12 and Z13 spurs |
| Loop to `STINGRAY_IN` | The deck has no AGV route to the south end of the Stingray |

The delivered lanes are the default whenever the extension starts: Setup > Routes opens with them and **Start simulation** puts them in use,
whatever lanes the database holds. Only lanes the operator drew on top of the delivered ones are kept (each revision notes the lane file
it was drawn on). Older sets stay in the list of revisions.
 The vehicle envelopes used are
illustrative (carton 0.8 m, trolley 1.4 m, pallet 1.94 m, including a margin) until each
vehicle's loaded radius is measured at commissioning. `python tools\commissioning\envelopes.py`
estimates them from the scene's bounding boxes: the pallet AGV with a pallet on its forks comes
out at **2.32 m** (the fork tips, not the pallet, set it). That is larger than the free width at most ports, which a live check
measured at about 2.0 to 2.3 m: a 2.4 m forklift cannot reach any pallet port on the occupancy map. Simulation commissioning therefore
uses the scene's own 1.94 m envelope; measure the real loaded radius and set `warehouse:loadedRadius` before treating the routes as
verified. The Nova Carter payload is a remote asset that did not open
on this workstation, so the AMR figures from that tool are not trustworthy until the asset loads.
No one-way lanes are authored
because no layout calls for them. Vehicle records carry `warehouse:batteryPercent = 100`
as the starting level; the FMS console now drains it by driving, handling and idling (slide 17 rates, `battery.py`) and charges it only on
a connection Stations confirms. Tested in Gazebo, not yet in Isaac.

**Setup → Routes** follows the approved wireframe walkthrough (deck slides 74–87; coverage in
`docs/ACCEPTANCE_MATRIX.md`). The candidate graph starts as the active revision (or the authored
`fleet_routes.usda` before there is one). **R01** lists its named routes with their status against the
active graph (New route, Import, Export, Modify, Duplicate, Delete; Delete is refused while the route
is occupied or a mission uses it). The editor steps through **R02A** endpoints, **R02B** holding point,
**R02** lanes (guide curves in the session layer only), **R03** rules (vehicle and load profile,
direction, maximum loaded speed, conflict resource) and validation: the five checks of **R05**, or a
located issue (**R04**, for example a loaded turn tighter than the forklift's 2.0 m) that **Fix in
editor** moves (**R04B**). Every edit makes a new candidate hash, so an old validation never carries
over. **Only save** (**R06**) stores it in the ledger without touching live traffic. **Use these
lanes** does everything still open with one press: validate, save, start the simulation if it does not
run (the gates read where the vehicles really stand) and request the activation (**R07**): new jobs wait, running ones finish and the robots drive home; the FMS waits for the full
footprint to clear, reservations to release and state to reconcile; **R08** shows the recorded
switch and runs the guided route test. Pure logic: `route_workspace.py`, `route_schematic.py`;
layout: `routes_view.py`.

**Edit AGV lanes** (and the geometry step of a route) shows the forklift lanes on the occupancy map: green one-way, blue two-way, amber
controlled areas, grey lanes of other vehicles. Drag a point or bend, **Add bend**, **Draw lane** (a click on free floor makes a holding point),
make a lane one-way, close it to the AGVs or delete it, **Undo**; the right button pans. Ports and docks are fixed to the scene, and a junction
takes its controlled area along. Each edit shows the free space beside the lane at once. Validation also has the guided AGV's own path planner
(`router/agv_legs.py`) try every loaded and empty trip, so lanes it cannot steer are refused before they are saved. Lanes drawn for a named route
are taken for that journey even when a shared way is shorter. New lanes join at ports, existing junctions and holding points; a new junction in
the middle of a lane still has to be authored in `fleet_routes.usda`.

### Station slots and load creation

The Setup tab reads the composed scene and the warehouse ledger's slots. Each port in
[fleet_missions.usda](config/fleet_missions.usda) now carries `warehouse:portRole`
(`source_release`, `delivery` or `existing_load_handoff`), `warehouse:system` and a
`warehouse:placementXform` that points at a marker under `/World/Fleet/Placements`.
That marker is where a load sits and is separate from the vehicle approach pose; the
markers start as unvalidated copies of the approach poses. Start checks them all at once; the footer
turns amber only when some are checked and others are not.
Source ports also name a `warehouse:spawnTemplate` under `/World/Fleet/LoadTemplates`
(SkuPallet, OpenCarton, ClosedCarton, CarriedTrolley, EmptyTrolley). Their geometry is a dimensioned
placeholder box, flagged `warehouse:placeholderGeometry`, to be replaced by final art.

Tabs, in order (the wireframe's): **Setup** (the window opens here; side navigation Overview — S00 with the saved setup, the
active graph and each vehicle's state —, Assets & points — counts, access-point table, selected-point form with live occupancy and
the placement marker, templates, the load-creation rule —, Inventory sources, Routes, Traffic profiles, Configurations),
**Orders & inventory** (the WMS page), **Fleet** (Dispatch & traffic — the FMS page —, Vehicles, Commissioning), **Stations**
(station slots with state and owner, the load ledger, and a scene check for duplicates and strays) and **Run & results** (run,
loads by state, logs). The logs hold what the Diagnostics tab used to show (storefront URL, last load action, run and station read
errors) plus every warning and error from the warehouse extensions, the five Nav2 stacks and the FMS workers, plus any Kit error; repeats fold into one row, and known problems such as the Nav2 discovery stall carry a plain-language hint; rules in `warehouse_ui/logs.py`). Select a source port and press
**Create next load at this source**: the Simulator reserves the slot (the ledger also checks
the order's stock is still reserved), journals the scene change when a run is open, checks
the scene for the object, creates it once at the placement marker under `/World/Loads`,
verifies the journal entry and confirms the spawn. An occupied source makes the load wait.
Only carton sources can create loads today because no pallet loads exist yet. The first
read registers the ports with the ledger (`sync_slots`). Creating a load only places the object; moving a vehicle and posting pickup,
placement and shipping receipts is the FMS's job (see the operating guide above, and HANDOVER for what has run live).

### One window

The Simulator's is the only window (Vehicles shows its own only when enabled without the Simulator). WMS, FMS and Vehicles stay active as extensions but draw their pages
as the **WMS**, **FMS** and **Vehicles** tabs of the Simulator window. They register with `warehouse_ui.hub`; the Simulator builds each page once and tells it when its tab is showing.
The tabs appear in the fleet scene. Stations has no UI.

### Run controls

In the fleet scene the Simulator window shows **Start simulation** (**Resume** when paused, **Cancel start** while it works through its
steps, **Start orders** after robot tests), **Pause** and **Stop**; **Discover & Validate**, **Initialize Run** and **Reset** (closes the open run, as Stop does) are under Run &
results. A new Start after Stop stops the timeline and replaces the old run's wheel controls itself. Each button is enabled only
when the warehouse ledger allows that transition, and the line above them shows the
actual run state read from the ledger's current run. Initialize Run binds the new
run to SHA-256 fingerprints of `Final_Assembly.usd` and the two fleet config layers.
Save the scene before initializing: a restarted run is reconciled only against the
same fingerprints. Start plays the timeline; Pause, Stop and a `RecoveryHold`
pause it. Set `exts."warehouse.wms".apiUrl` and `WAREHOUSE_MISSION_TOKEN` first.
All three AMRs use that assembly's original Nova Carter body and conveyor,
mounted on the moving Nova Carter physics rig. Each has a planar lidar and
a front RGB camera; the original top-level Carter is not a fourth AMR.

The [architecture deck](Warehouse_Simulator_Architecture_and_Runtime.pptx),
slides 3, 6–9 and 101, specifies the following fleet work:

| Journey | Eligible vehicles | Transport legs |
|---|---|---|
| Retail | Two carton AMRs | AutoStore output → packing input; after packing, packing output → shipping input. Assign the two legs independently, preserving the carton ID. |
| Bulk | Two pallet AGVs | ASRS output → outbound pallet buffer, one pallet per mission. |
| Replenishment | Two pallet AGVs | Either inbound output **or** ASRS output → Stingray receiving handoff. |
| Prepared trolley | One trolley AMR | Sorting output (`SORTING_OUT`, the slide's Z11) → trolley staging (`TROLLEY_STAGING`, Z14) → truck dock D5 (`TROLLEY_DISPATCH`, a place on the open floor: the scene has no dock door there) → an empty trolley back to `SORTING_OUT`. Missions `TrolleyToStaging`, `TrolleyToDispatch`, `TrolleyReturn`. |

Decanting tables provide the provisional packing faces; two distinct
positions in the outbound area represent shipping and pallet receiving, and
`SORTING_OUT` sits at the south entry of the Sorting assembly
(`/World/Sortingconveyor_subassembly`, measured free in the occupancy map; the pose
is a draft until its docking is validated). These are **vehicle approach
poses**, not load spawn transforms.
Only `AUTOSTORE_OUT`, `ASRS_OUT`, `ASRS_OUT_2`, `INBOUND_OUT`, `SORTING_OUT` and `TROLLEY_DISPATCH` (the empty trolley a truck leaves) permit a new physical
load (`warehouse:allowsNewLoad`). The two forklifts each have a lane (2026-12-17):
a pallet is created at whichever ASRS conveyor is free (`ASRS_OUT` at conveyor 05, `ASRS_OUT_2` at conveyor 11), and goes to that lane's
own outbound place (`OUTBOUND_PALLET`, `OUTBOUND_PALLET_2`). Inbound replenishment goes to `STINGRAY_IN_2` at the north end of the Stingray
conveyor, ASRS replenishment to `STINGRAY_IN` at its south end. Each place has its own traffic zone. Forklifts drive the route graph's lanes (the guided controller),
and the only way to conveyor 11 passes in front of conveyor 05: a forklift loading at `ASRS_OUT` makes one bound for `ASRS_OUT_2` wait
until it leaves (the floor south of the conveyors is free only to y = -111).
Carton AMRs run two loops that no longer cross (2026-12-17): AutoStore to packing through J10, J6 and J5, and packing to shipping
west through J14, J15 (on the sorting spur) and J21, then down to J20. Before, both used the one lane between J6 and J5 and took turns on it. `PACKING_OUT` hands off the existing
carton; `TROLLEY_STAGING` is a delivery port. This flag
does not grant station capacity or authorize a transfer. The former
`OUTBOUND_TROLLEY` port and `TrolleyToOutbound` mission were replaced by this
journey; the generated route draft was regenerated for the new port set.
Each port links to the station geometry it was measured from. Local +X is
the direction the docked robot should face; the occupancy map uses world
metres.

In the fleet **Warehouse Simulator** window, **Discover & validate** rereads
the current USD port, mission and vehicle records and runs docking preflight.
Choose a port or vehicle to inspect its authored metadata; **Select in scene**
selects that record in Kit's Stage panel. Missing bindings, unknown flags and
unvalidated docks are not treated as ready. Counts describe the composed
stage, not live ROS availability. Discovery needs no storefront connection
and does not claim orders, assign vehicles, or move them. Use the FMS panel
for fleet movement. The single-Carter controls remain separate (see below).

A motion-free Jazzy `ComputePathToPose` check returned paths for all
six source-to-destination legs on the packaged static map, with illustrative
loaded radii of 0.65 m (carton), 1.79 m (pallet) and 1.25 m (trolley),
plus costmap padding. The AGV hybrid planner searches at 20 cm; the
controller uses the 5 cm costmap. This check used fixture TF and scans,
not moving vehicles. It does not certify docking, actual loaded dimensions,
routes from vehicle starts, or clearance between vehicles.
In particular, the Stingray conveyor end is a *candidate* external pallet
handoff: its height and hardware compatibility are not certified.

**Commission before dispatch.** Inspect `/World/Fleet/Ports` in the Stage
panel, verify the loaded footprint, heading, pickup height, clearance and
departure for each role in simulation, and record approval on the relevant
port (`warehouse:dockingValidated`). Use **Check fleet routes** to inspect
readiness without sending motion commands. A Nav2 result is not proof of
transfer, packing, receiving, or dispatch. WMS/Stations must authorize those
transitions. The Z02/Z03/charger demonstration is not a production route.

### Namespaced ROS 2 / Nav2 bringup

You do not start these yourself: the FMS starts a vehicle's stack through the Vehicles extension when it first needs that vehicle
(`config/fleet_nav2_launch.py`, see the [Vehicles README](../warehouse.vehicles/README.md)).

Use a simulation-only ROS domain shared with Isaac. Launching a stack does not move a vehicle. Before commissioning
its motion, verify a single global `/clock`, fresh `/<ns>/odom`,
`/<ns>/scan` (`LaserScan`, including transforms from the sensor frame), and
the world-aligned `map → <ns>/odom → <ns>/base_link` chain on `/<ns>/tf`
and `/<ns>/tf_static`. The fleet graphs publish world-aligned odometry
from each chassis's Fabric pose and planar scans from PhysX raycasts.
Do not run a second localization or clock publisher on top of them.
Check scan delivery and TF timing separately for each loaded asset before
arming controls. The [FMS interface](../warehouse.fms/README.md)
resolves approved source and destination poses from the live USD.

### Operating independently and observing a robot

The supporting Kit extensions can be enabled separately. **Warehouse Fleet
Management** is the operator dispatch console. It does not start physics,
Nav2, or wheel controllers. Discover the scene here, inspect orders in WMS,
commission individual drives in Vehicles, then dispatch by load ID in FMS.
FMS requests live Nav2 paths and grants nonconflicting corridors, including
the approach to the source. It can run disjoint movements concurrently; only
one request per robot or load may be active. See the [FMS runbook](../warehouse.fms/README.md)
for loaded radii, shared junctions, handoffs, and cancellation. Do not send
independent RViz motion goals while FMS owns the fleet.

**Fleet view.** When the Nav2 stacks start, the Vehicles extension opens one RViz window for
the whole fleet (`warehouse.vehicles/config/fleet_rviz.py` with `fleet.rviz`; setting
`/exts/warehouse.vehicles/fleetRviz`). Each stack keeps its own `/<ns>/tf`, but the frames are
prefixed per vehicle under the shared `map`, so the script relays the five trees onto
`/fleet/tf` and `/fleet/tf_static`. Kit writes a floor plan first (`forklift_nav2/fleet_view.py`: the occupancy map
in grey, the deck's areas where their equipment really stands, the load points); the script draws it, and on it every
vehicle with its name, its destination and the rest of its path as dots. The path is the one its ROS worker was granted
(`/<ns>/route`), so forklifts, which have no Nav2, show theirs too. Areas of the deck without equipment in the scene are
left out, and the symbols are larger than the vehicles. The three Carter front cameras (Best Effort) are on the left;
the frames are a display that is off (**Panels** > **Add New Panel** > **Displays**). It runs in the Jazzy pixi environment as a Zenoh client like
the stacks and closes with Kit. The forklifts carry no camera.

To observe one vehicle alone instead (for example `AGV_01`), play the fleet scene with the ROS bridge enabled, start
its Nav2 stack for the map, then from a Jazzy shell on the same ROS domain run:

```powershell
ros2 run rviz2 rviz2 --ros-args -p use_sim_time:=true -r /tf:=/agv_01/tf -r /tf_static:=/agv_01/tf_static
```

In RViz set **Fixed Frame** to `map`; add **TF**, **Map** (`/agv_01/map`,
Transient Local durability), **LaserScan** (`/agv_01/scan`, Best Effort),
and **Odometry** (`/agv_01/odom`). Repeat in another window with a different
namespace for another robot. For an AMR, add an **Image** display and select
`/amr_01/front_camera/image_raw` (substitute `amr_02` or `amr_03` as needed).
The matching `front_camera/camera_info` topic uses the same optical frame.
Camera output requires a rendering Isaac session with the timeline playing.
With the bridge running, `ros2 topic hz /amr_01/front_camera/image_raw` and
`ros2 topic hz /amr_01/scan` check actual delivery rather than topic discovery.
Observation needs no drive approval and sends no goal.

Controls are opt-in. With the timeline stopped, use the
[Vehicles commissioning API](../warehouse.vehicles/README.md) to install a
`/<ns>/cmd_vel` controller for each approved unit. Retain the returned handle
for shutdown. Checking a route in the UI does not install a wheel controller,
send a Nav2 goal, or set `warehouse:dispatchReady`.

## Separate single-Carter pickup demonstration

**Retired at the Nav2 handoff (WS.5, 2026-12-16).** Its Carter worker read and reported the mission over the shop's old `/simulation`
mission routes, which are gone. The demo still animates up to the carton at the port, then closes the mission as `mission_failed` and
says why. Nova Carters drive as fleet vehicles (AMR_01..03). The rest of this section describes it as it was.

For the earlier single-order pickup demo only, set `scenePath` to the
collected December `Final_Assembly.usd`. The [demo profile](config/fulfillment_mission.json)
is for the first goods-to-person port on that assembly. The Carter starts
beside its authored location (the static Carter is occupied in the exported
map) and approaches the north end of the port. The stock ROS Carter is a
session-layer reference; `WAREHOUSE_CARTER_ASSET` can point to an offline
copy with its referenced assets intact.

1. Start the storefront backend with `WAREHOUSE_MISSION_TOKEN` set. Give
   Isaac the same token; set `exts."warehouse.wms".apiUrl` if not using
   `http://localhost:8001/api/v1`. Use a separate test database for commissioning.
2. In an isolated **simulation-only** ROS domain, start the router and Carter
   Nav2 stack in the Jazzy workspace with the collected assembly map (not
   Carter's sample warehouse map). See [FMS setup](../warehouse.fms/README.md).
   Do not run the forklift's Nav2 stack in the same namespace.
3. Start Isaac in that same ROS environment, open the collected assembly, and
   enable `warehouse.simulator`. Place a new retail order. Auto-run claims it;
   with auto-run disabled, **Run real mission** claims the next order instead.
4. Isaac releases the carton at the port, starts physics, and launches the
   Carter action client. Pickup requires both successful navigation and a
   nearby simulated chassis. The carton is placed on the measured conveyor
   deck and the UI waits for the storefront's pickup acknowledgement.

`pickup_complete` means AutoStore-to-Carter pickup, not packing or dispatch.

### Commissioning status

The collected assembly's seven roof bots, Carter deck, and station geometry
were checked without saving the source USD. A live, isolated storefront
checkout created a mission; Isaac claimed it in a reduced-scene replay with
the Carter Nav2 stack running. The full-scene and reduced-scene runs reached
the shared host's memory limit before a physical pickup could be verified.
Do not treat a successful checkout or claim as proof of docking. On a
dedicated simulator host, verify `carton_ready`, then `nav2_arrived` with
measured robot pose, and finally `pickup_complete` at 100% in the storefront.

## Validation

From the parent `exts` directory, run:

```powershell
pytest -q .\warehouse.simulator\tests .\warehouse.vehicles\tests .\warehouse.wms\tests .\warehouse.fms\tests .\warehouse.stations\tests
```
