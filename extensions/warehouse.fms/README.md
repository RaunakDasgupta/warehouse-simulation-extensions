# Warehouse Fleet Management

FMS owns mission acceptance and the handoff between station work and vehicle
navigation. The simulator claims work from the queue rather than starting
from the read-only status endpoint; FMS distinguishes arrived, failed, and
pending Nav2 handoffs.

The extension coordinates with `warehouse.wms`, `warehouse.vehicles`,
`warehouse.stations`, and `warehouse.simulator`; it does not duplicate the
storefront API or vehicle controller.

**How to run it end to end** (storefront, token, Zenoh router, Start, what the FMS does by itself, troubleshooting):
see the [operating guide](../warehouse.simulator/README.md#running-the-fleet-wms-and-fms-operating-guide).
This README covers the FMS itself.

## Fleet operator console

Open the **FMS** tab of the Warehouse Simulator window on the Phase 1 fleet scene (the extension has no window of its own). The map is the
scene's occupancy raster, not the illustrative route slide. The roster shows
the five vehicles; select one for manual assignment or use **Auto assign**
(nearest eligible idle vehicle to the source, straight-line distance).
**Check route** is read-only. Choose a journey leg, enter its real load ID,
then **Dispatch** to request movement. The operator supplies the transport
request; opening this window does not consume WMS orders.

1. Validate loaded approach/departure and mark only verified ports
   `warehouse:dockingValidated`. Set each vehicle record's `warehouse:loadedRadius`
   to its measured enclosing radius in metres, including its load. FMS needs
   all five envelopes and live chassis positions, even for parked vehicles.
   The packaged scene carries no radii or approvals. **Initialize Run** (or the Simulator's
   *Auto-commission fleet*) writes simulation estimates into the session layer (pallet 1.94 m,
   carton 0.8 m, trolley 1.4 m) for a demonstration; real commissioning replaces them with measured values.
2. Set `warehouse:dispatchReady` only for approved rigs and commission their
   drives in **Vehicles** with the timeline stopped (Start does this for the whole fleet in
   simulation). Start also launches the namespaced Nav2 stacks (the Simulator's Vehicles page shows
   each as *starting* or *running*); the FMS starts one long-lived ROS worker per vehicle once its
   stack is running and assigns it nothing before that.
   Follow the [Simulator bringup](../warehouse.simulator/README.md); the
   `warehouse.vehicles` extension and its Jazzy subprocess launcher must be
   available for dispatch. Use no other command owner on those robots.
3. FMS requests **ComputePathToPose** from the robot's current measured pose
   to the source, then grants that exact path to **FollowPath**. The worker for a vehicle is one process
   for the whole run: it keeps its ROS node, TF buffer and action clients, takes one plan after another,
   and reports each job's end as an `idle` event (code 0 on success) rather than exiting. Green paths
   have a grant; amber paths are waiting. On verified arrival, authorize the
   actual pickup/station handoff, then click **Source released** for that robot (with automatic
   operation on, the FMS does this itself after checking the vehicle and load).
   The destination approach gets a separate plan and grant. Retail shipping is
   a second request after packing; enter the **same carton ID**. An AMR or AGV
   does not spawn a load, move a belt, or complete an order by reaching a pose.
4. Each grant reserves the full swept corridor (0.5 m grid, loaded radius plus
   0.6 m tracking allowance, conservatively rounded) and capacity-one zones
   it crosses. Overlapping paths and occupied junctions wait upstream; blocked
   offers request up to three new Nav2 plans with backoff. **Replan** requests
   another before movement. Local collision checks remain enabled. This policy
   can wait indefinitely for a parked vehicle to move; it is not deadlock-free
   or a global route optimizer. A worker waits up to 15 minutes per path offer.
5. **Cancel** addresses the selected job only. An unexpected exit, lost live
   telemetry, an uncertain goal, or a fault during movement interlocks the
   fleet rather than freeing the corridor. Stop the timeline, verify every
   affected action is terminal and each robot physically stopped, then clear
   each selected interlock. Never clear a fault based only on the UI state.
   Grants are in memory. After a Kit crash or restart, independently verify
   no old controller goals or moving robots before commissioning again.

The simulator authors `/World/Fleet/TrafficZones` in map metres. Each direct
child has `double4 warehouse:mapBounds = (xmin, ymin, xmax, ymax)`; an optional
`double2 warehouse:oneWay` gives the allowed travel direction. Any path
segment going against it is denied. Nav2 plans using the live costmaps; if
it repeatedly proposes a forbidden path, no grant is issued. ASRS, Stingray
and outbound have provisional shared approach zones. No slide-derived
one-way loop is imposed on the differently laid-out warehouse. Verify zones,
lane directions, loaded clearances and stop behavior before commissioning.

## Route revisions, queue and handoffs

The console reads the **active route revision** from the storefront (through the WMS client) every
few seconds. With a revision active, the junctions, lanes and one-way directions it authors
become the traffic zones, every job's two legs are planned over its authored lanes
(`plan_legs`: from where the robot stands to the source port, then to the destination), and the
worker follows exactly that polyline instead of asking Nav2 to plan; corners inside a junction
are rounded to what the vehicle can turn. A robot that is not on the network, or a leg with no
route for its role, is refused with the reason. With no revision active the console falls back to
free Nav2 planning and the authored traffic zones, and says so. A newly activated revision is
adopted only when no job is running.

**Activate validated draft** activates the newest draft that passed validation. The console
sends the evidence the storefront cannot see (which areas traffic holds and how many jobs run);
activation is refused with the reason while anything is held, a mission is in flight or a slot
has unknown occupancy.

**Dispatch** now queues the request with a **Priority**. The scheduler serves requests by
priority plus bounded aging (one point per minute, at most ten), oldest first on ties, and gives
each the nearest vehicle that is approved, commissioned, idle and has at least 30% battery
(`warehouse:batteryPercent`; a vehicle that reports none is not eligible). Before a vehicle goes
to pick up, the console reserves the destination slot in the ledger; an occupied destination
keeps the request queued with the reason and retries. **Source released** records the
departure and **Destination placed** records the placement in the slot ledger with the run's
epoch; both are operator confirmations, since nothing yet verifies a physical transfer. The
panel lists the queue (with each request's effective priority and why it waits) and the held
areas (who holds them and who waits). The map draws lanes blue (two-way) or green (one-way),
holding points as dots and controlled areas in amber. Idle vehicles below the charge threshold
are not sent to a charger automatically: the scheduler can name the dock, but no charger
connection exists to confirm.

## Automatic operation

With **Run the journeys automatically** ticked (default) and the run running with the timeline playing, the FMS runs the journeys itself.
Every warehouse call goes, off the Kit thread, to the extensions' own ledger (warehouse.wms `service.py`, when `WAREHOUSE_LEDGER_URL` is
set) or else to the storefront's `/simulation` API through the WMS client; the calls are the same either way:

- Once per run, if the run has no work, demo work is seeded (counts: `exts."warehouse.fms".demoRetail`, `demoBulk`, `demoReplenish`;
  default 2, 1, 2). With the extensions' ledger only the replenishment pallets are made: orders come from the order source (the shop or
  a scenario file). With the storefront, `POST /simulation/demo/seed` places the demo orders too.
- Every 2 s it reads loads, slots and transports. A retail load whose mission is not claimed is claimed (`GET /simulation/missions/next?order=`),
  the Simulator is asked to create the load at its source port, and the leg is queued (`auto_dispatch.plan_actions`, a pure function: spawn,
  dispatch, packing start and end, receipt, shipping dispatch, transport dispatch).
- Handoffs: pickup is recorded when the vehicle is at the source port per the live chassis and the ledger holds that load there; placement
  likewise at the destination. The scene object rides with the vehicle between the two. Packing is emulated for 6 s under the
  pseudo-vehicle `PACKING`; the second retail leg and the shipping receipt follow. Replenishment and trolley runs have no scene object and are
  accepted on delivery.
- Simulated dispatch: `exts."warehouse.fms".dispatchSeconds` (default 10) simulated seconds after its receipt, a load leaves `SHIPPING_IN` or
  `OUTBOUND_PALLET` under the pseudo-vehicle `DISPATCH`. The slot is then free and the load's object is taken out of the scene.
- A vehicle with no job that sits in another vehicle's waiting path is asked to step aside after 8 s (a one-goal job to a free place on the
  Nav2 map, one vehicle at a time, 60 s cooldown) as long as its own stack is running.
- Pause, Stop, RecoveryHold, an unticked box, or a stopped timeline hold all of it. The manual buttons keep working as overrides.

## PPT route preflight (read-only, inside Kit)

Use the **live composed stage**, not a mission JSON or a saved copy. `route_id`
is the leaf name of one of `RetailToPacking`, `RetailToShipping`, `BulkToOutbound`,
`InboundToStingray`, `AsrsToStingray`, or `TrolleyToStaging`. No other flow is inferred.

```python
import omni.timeline
import omni.usd
from warehouse_fms import FmsDispatch

stage = omni.usd.get_context().get_stage()
seconds = omni.timeline.get_timeline_interface().get_current_time()
plan = FmsDispatch.preflight_route(
    stage, "RetailToPacking", time_code=seconds * stage.GetTimeCodesPerSecond(),
    map_frame="map",
)
source_goal, destination_goal = plan["goals"]
for candidate in plan["vehicles"]:
    print(candidate["vehicle_id"], candidate["robot"], candidate["action"])
```

**Frame prerequisite:** confirm the named Nav2 map has the same origin and axes
as Z-up USD world. The API converts stage units to metres; it does not look up
TF or register a map. A ROS namespace does not determine a TF frame. Use a
verified world-aligned frame such as `forklift_agv/map` if required by that
stack. Do not use this plan for a differently aligned or unverified map.

**Commissioning checklist** (all `warehouse:` properties are custom):

- Under `/World/Fleet/Missions/<route_id>`, author `source` and `destination`
  relationships to two distinct Xforms directly under `/World/Fleet/Ports`.
  The `role` token must be `pallet`, `carton`, or `trolley`.
- Each port's `station` relationship must point to its actual station. Verify
  the docking origin and local +X approach heading in the scene. Leave the
  `dockingValidated` bool **false** until the port is physically commissioned;
  false, missing or wrongly typed validation blocks the plan.
- Under `/World/Fleet/Vehicles`, configure `AGV_01`, `AGV_02`, `AMR_01`,
  `AMR_02`, and `AMR_03`. Each needs a `robot` relationship to its distinct
  transformable rig (in the fleet scene both AGV records are the physical
  rigs and target themselves; each Carter targets its own payload child). The loaded
  target or its composed descendants must carry a USD physics articulation-root
  or rigid-body API. A bare record Xform is not a rig. AGV roles must be
  `pallet`, `AMR_01`/`AMR_02` must be `carton`, and `AMR_03` must be
  `trolley`. Each record also needs a distinct
  non-root `rosNamespace` string (e.g. `/agv_01`). Each relationship must directly target exactly one
  active, defined, loaded prim. FMS validates the entire five-record inventory
  before returning candidates; role comes from USD, not from the record name.

The result contains `route` (absolute mission path), `role`, `action_type`
(`nav2_msgs/action/NavigateToPose`), and `vehicles` with `vehicle_id`, `robot`,
`namespace`, `dispatch_ready`, and absolute `action` (`/<namespace>/navigate_to_pose`).
`dispatch_ready` reflects the custom bool `warehouse:dispatchReady` (false if
missing or invalid). All five begin false pending end-to-end commissioning:
they can be listed for planning but must not be sent motion commands. Each of
the two ordered `goals` contains `port`, `station`, `frame_id`, `position`
`(x,y,z)` in metres, and yaw-only `orientation` quaternion `(x,y,z,w)` derived
from the composed +X axis at `time_code` (USD time codes, not seconds).

On `ValueError`, stop and correct the stage; do not use an earlier plan or
fallback coordinates. Re-run after scene edits and before using a candidate.
Candidates indicate role compatibility only, **not** availability, allocation,
path feasibility, transfer, or arrival. Preflight sends no ROS goals, changes
no mission state, and never starts the separate Carter worker.

## Single-mission Carter operator (ROS 2 Jazzy)

The worker is `warehouse.fms\warehouse_fms\carter_worker.py`. Run it as a
**separate process**, not a Kit module. Start the Carter bridge and play the
simulator timeline so it publishes `/clock`, TF and sensor data. In a separate
Jazzy pixi shell with the Carter workspace overlay sourced, bring up Nav2
against the **collected map of this scene**, not the default warehouse map:

```text
ros2 launch carter_navigation carter_navigation.launch.xml map:=<provided collected-map yaml>
```

Replace the placeholder with the absolute YAML path (quote the whole `map:=...`
argument if needed). The simulator, worker and Nav2 must share a ROS domain.
Use one worker per mission and exclusive control of this Carter; do not send
concurrent RViz or other operator goals.

Have the launcher set `WAREHOUSE_MISSION_TOKEN` and `WAREHOUSE_API_URL` in the
child's environment (URL default: `http://localhost:8001/api/v1`). Do not put
the bearer token on the command line. From the ROS environment:

```text
python -u "<absolute path to carter_worker.py>" <mission-id> "<absolute mission JSON path>"
```

Equivalently: `RosProcess(script_path, arguments=[str(mission_id), str(config_path)])`.
Use an absolute script path; no extension installation or Kit `PYTHONPATH` is
needed. Pass the absolute path to `warehouse.simulator\config\fulfillment_mission.json`
for the supplied start and goal.
Coordinates are map metres; `robot_start_yaw` and `nav2_goal_yaw` are radians.

The worker polls **only** the named mission (180 s maximum). Once WMS returns
`carton_ready`, it waits for Nav2, a seed subscriber and simulation time (60 s),
publishes the configured start on `/initialpose`, and checks localization (45 s).
It sends one `/navigate_to_pose` goal (10 s acceptance, 300 s execution). Only
a successful action with no Nav2 error and fresh post-result `map -> base_link`
TF (5 s) can publish `nav2_arrived`. Limits are 0.25 m planar distance,
0.25 m height error and 0.25 rad wrapped yaw error. The single arrival PATCH sends
`robotPose` as an object with `x`, `y`, and `z` keys: measured map X/Y and world Z
(USD start Z plus the measured TF height change), never yaw.

All deadlines use wall time even when simulation is paused. Failure after
handoff reports `nav2_failed`; an interrupt or timeout with a pending goal
requests cancellation of **that goal only** and waits for Nav2 to confirm it
is terminal, not merely canceling. No goal or status is sent for a
different mission. Exit codes: `0` confirmed arrival, `130` interrupted,
`2` unconfirmed goal shutdown (inspect Nav2 before restarting; also used for CLI usage errors),
otherwise nonzero. A transport failure is not proof a PATCH was rejected;
inspect the durable mission before retrying.

**Isaac shutdown protocol:** keep the child's stdin pipe open during navigation.
Call `worker.send("cancel")` (`RosProcess` writes `{"command":"cancel"}` followed
by a newline and flushes), write and flush a plain `cancel` line, or close the
write end to signal EOF. Then **wait for the worker process to exit before
calling `RosProcess.close()`**; keep the simulation clock and Nav2 running
during cancellation. Ctrl-C works in an interactive console. Killing the job
or losing communication with Nav2 cannot guarantee server-side cancellation.

**Isolated tests:** from the extensions root, run `python -m pytest warehouse.fms\tests`.
In the Jazzy pixi shell set `$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'` first if
the installed `launch_testing` plugin conflicts with pytest. ROS-specific tests
use installed Jazzy message types and mocked graph/action endpoints; no live
goals, ROS nodes or WMS writes are needed.

## Converting a preflight pose in ROS (no action client)

Pass the plain preflight result (e.g. JSON) to the separate ROS interpreter.
Add the `warehouse.fms` extension directory to that interpreter's `PYTHONPATH`.
With the Nav2 message packages available:

```python
from warehouse_fms_ros import to_navigate_to_pose_goal

request = to_navigate_to_pose_goal(
    plan["goals"][0], stamp=node.get_clock().now().to_msg(),
)
```

`request` is a `nav2_msgs.action.NavigateToPose.Goal`. Use the simulator-clock
stamp from your ROS integration, **not** the USD time code. The adapter only
copies the frame, stamp, metric position, and quaternion. It does not import
Kit, create a node, allocate a vehicle, or send a command.
