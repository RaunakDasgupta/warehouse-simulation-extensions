# Rebuild log: what each step changed

One entry per step of `REBUILD_PLAN.md` (owner, 2026-12-21): the key changes, what was there before and what is there now. The scene
check numbers come from `python extensions/warehouse.simulator/warehouse_simulator/contracts/scene_check.py
extensions/warehouse.simulator/Final_Assembly.usd extensions/warehouse.simulator/config/fleet_routes.usda` (read-only, about 1 s).

## RB.1 Contracts and registers (2026-12-21)
| Area | Before | Now |
|---|---|---|
| Deck asset contracts (arch 111–119) | Written only in the deck; no code knew the property names | `warehouse_simulator/contracts/schema.py`: every authored `warehouse:` property of the common, robot, load, station, access-point, route and environment contracts, with USD type, required / conditional rule and allowed tokens |
| Version 8 site | Only in the slides; the code knew scene coordinates only | `config/site_v8.json` read by `contracts/site.py`: the frame and the scene's transform (−90°, offset −94.6, −48.2), 23 zones, docks D1–D5, the three vehicle types (load class, batch, control, network, charger and holding zone, candidate count), 23 handoff interfaces from slide 26 with load class, roles and capacity, holding H1 / H2, 3 + 3 + 1 charging positions |
| Link between the slides and today's scene | None | Each interface names the scene ports that play it today; six ports with no Version 8 counterpart are listed with the reason (`legacyPorts`) |
| Checking the scene | Discover & Validate checked the project's own names only | `contracts/validator.py` (pure) + `usd_view.py` (pxr) + `scene_check.py` (runner): missing or mistyped properties, disallowed tokens, dangling relationships, register bindings, distance of each bound port and charger from its Version 8 anchor |
| Environment contract | `/World` had no layout identity | `fleet_missions.usda`: `warehouse:layoutId`, `layoutRevision`, `mapProfileId` (the current map's folder name). No geometry touched |
| Tests | — | `tests/test_contracts.py`, 19 tests (local, gitignored). Simulator suite 208 passed, 1 skipped (was 189); FMS 136 passed, 23 skipped (unchanged) |

Scene check now: **737 errors, 19 gaps, 15 notes**. The errors are deck property names no prim carries yet (access points, stations,
robots, load templates, route nodes, edges and zones); the AMR robot errors also reflect that the Nova Carter payload is not on the Mac.
The gaps are the interfaces the scene does not have yet (D1–D5, inbound buffer slots, processing faces, palletizer, three of four pick
faces, packing, the Unbox sorter, the Z16 chargers). Notes worth knowing for RB.4–RB.6:
- ASRS_OUT / ASRS_OUT_2 sit at the scene ASRS's east end, 25.6 / 29.7 m from the slide 26 anchor on its south face.
- AUTOSTORE_OUT faces the replenishment side, 16.7 m from the first pick face.
- Packing (Z09) and the Unbox sorter (Z11) have no geometry in the scene; today's "packing" ports use the decanting tables (Z06).
- The iw.hub (trolley) charger model stands 60.5 m from Z17, near Z16; the forklift charger is 11.4 m from the Z15 approach.
- INBOUND_OUT (3.7 m), TROLLEY_STAGING (6.8 m) and OUTBOUND_PALLET (8.1 m) are close to their anchors.

Not done in RB.1: the validator is not yet shown in the Simulator's Discover & Validate (it is a script and a library); ports, robots
and routes are migrated to the deck names in the robot steps that use them (RB.4–RB.6).

## RB.2 Parameter baseline (2026-12-21)
| Area | Before | Now |
|---|---|---|
| Where tunable values live | Constants in code and Kit settings, without unit, range or source | `warehouse.simulator/config/parameters_v8.json`, read by `contracts/parameters.py`: 31 records with the slide 27 fields (unit, baseline, range, basis, confidence, owner, validation status, phase, slide). Fields the decks do not give (most ranges, every confidence and owner) are null and listed by `open_fields`, not guessed |
| Charging thresholds (FMS) | Charge below 35 %, release at 90 %, no new work below 30 % | 30 % / 80 % / 20 % from the baseline (`Policy.from_baseline`, V8 slide 17) |
| Cruise speed | `cruiseSpeed` setting, default 1.5 m/s for every vehicle; forklifts `forkliftSpeed` | The type's unloaded speed from the baseline (forklift and carton 1.5, trolley 1.2 m/s); `cruiseSpeed` / `forkliftSpeed` remain overrides and are unset by default. Tests and dry runs only: `testMotion` (see the decision below) |
| Acceleration (MPPI `ax_max`) | 3.0 m/s² (Carters), 1.0 m/s² (forklift MPPI) | From the baseline through the new `--accel` launch argument: forklift 0.3, carton 0.5, trolley 0.3 m/s² (V8 slide 16). Braking (`ax_min`) unchanged: not on the slide. Tests and dry runs keep Nav2's own 3.0 / 1.0 through `testMotion` |
| Docking approach | 0.36 m/s (`MAX_PRECISION_SPEED`, `nav2_docking.yaml`) | 0.2 m/s from the baseline; the yaml is held equal by a test |
| How providers read it | — | `forklift_nav2/baseline.py` reads the Simulator's file by path (a `shortcut:` until RB.10 inverts the extension dependencies); FMS uses it through `forklift_nav2` |
| Tests | — | `test_parameters.py` 6 (simulator), `test_baseline.py` 6 (vehicles), `test_charging_policy.py` 2 (fms); two docking tests now use the baseline limit. Simulator 214 passed, 1 skipped; vehicles 290 passed, 6 Windows-only failures (baseline); FMS 138 passed, 23 skipped |

Not done: loaded / unloaded speed switching per leg (the robot steps, RB.4–RB.6); motion values for the guided AGV controller (RB.4);
the Kit kernel load test was run afterwards on OrbStack (2026-12-21): 0 failures.
Not verified in Isaac: slower acceleration and docking change mission times.

Decision (owner, 2026-12-21): "for testing use faster speeds only". Before: the first RB.2 commit applied the slide acceleration on every
Kit run, the Windows dry run included (the log wrongly said dry runs kept 3.0). Now: `/exts/warehouse.vehicles/testMotion` (default off)
gives tests and dry runs 3.0 m/s AMRs and 2.5 m/s forklifts unless the run sets speeds, with Nav2's own acceleration; the Windows
dry-run driver (`tools/dryrun/run.py`) turns it on. Off, every value is the slide's. Docking stays at 0.2 m/s in both (a precision limit,
not a cruise speed).

## RB.3 Equipment endpoints and the handshake (2026-12-21)
| Area | Before | Now |
|---|---|---|
| `warehouse.stations` | An empty extension entry, plus the legacy AutoStore animation (`runtime.py`, `workflow.py`) the Simulator calls | Also `slots/` and `operations/`, the slide 52 layout. The legacy modules are untouched; they go when the robot steps replace the old mission flow |
| Endpoints | Ports were ledger rows with a state (empty / reserved / occupied); no capacity above one, no timing, no fault | `slots/endpoint.py`: an endpoint is a finite buffer with counters, ready / busy / fault, an optional release timer (sources) and processing timer (destinations), and blocked time. `slots/register.py` builds one per register interface with its slide capacity, else one slot (arch 116) |
| Backpressure | Only through the ledger's single-slot reservation | A full destination refuses delivery and an endpoint without a free load refuses pickup (`Blocked`); a refused request changes nothing and can be retried |
| Transfer handshake | Implicit in the FMS job states and ledger calls (reserve, departure, placement) | `operations/transfer.py`: the six steps of slide 14 keyed by transfer ID, recording load ID, source, destination, status and event time. Repeats and late messages change nothing; out-of-order steps, timeouts, a failed interlock and cancel-after-pickup hold the transfer; a reused transfer ID or a receipt for another load quarantines it. Nothing completes by timeout (TR-21) |
| Packing and trolley sort | Legacy ports with a reason | Owner decision 2026-12-21: existing equipment stands in. PACKING ← `PACKING_IN` (decanting tables, Z06), TROLLEY_SORT ← `SORTING_OUT` (pallet-processing sorter, Z03), marked `standIn`; the scene check lists them as stand-ins (79 m and 128 m from the slide anchors). Gaps 19 → 17 |
| Tests | — | `test_transfer.py` 15 (stations); a contract test for the stand-ins. Simulator 215 passed, 1 skipped; stations 19 passed; Kit load test 0 failures (OrbStack) |

Not done: the endpoints and the desk are not yet driven by the FMS or the ledger: the running system still uses the ledger slots.
RB.4–RB.6 move each robot's legs onto the desk, and the ledger then records the desk's commits. H1 (slide 26) holds parked carton
AMRs, not loads, so it is a traffic resource for RB.7, not an endpoint. Release and processing times per endpoint are not set: the
slides give cycle and demand rates (`steady_interval` derives a release interval from them) but no station processing times.

## RB.4 Pallet AGV on the guided route-graph controller (2026-12-22, code done; Isaac run open)

| What | Before | Now |
|---|---|---|
| Command lifecycle | Job states in the FMS only | `warehouse.vehicles` `controllers/lifecycle.py`: Received, Accepted, Executing, Stopping, Held, Succeeded / Cancelled / Failed (arch 35); one movement command at a time; resume only with authority and a grant. |
| Pallet controller | Nav2 (Smac Hybrid-A* + RPP/MPPI) planned and drove the forklift freely | `controllers/guided.py`: tracks a given path (curvature feedback within the 60° steering limit), reverse pieces at 0.5 m/s, docking at 0.2 m/s, slide loaded/unloaded speeds and acceleration; fails off-path, ramps to a stop on request |
| Pallet legs | `plan_routes` returned None for pallets: free Nav2 planning | `warehouse.fms` `router/agv_legs.py`: gear-aware search over the active route revision's pallet edges, filleted corners (≥1 m), reverse departures from docks, Dubins staging and a straight 2 m dock run, map clearance against the loaded radius. `job_legs` gives the empty leg and the loaded leg. No active revision → the job is refused |
| Worker | Every vehicle followed paths with Nav2 FollowPath | Pallet legs: offered for a grant, then driven by the guided controller (Twist on `cmd_vel`), arrival pose checked; cancel ramps to a stop. AMRs unchanged |
| Pallet stacks | Full Nav2 stack per forklift | `--drive guided`: only the map → odom transform, no Nav2 servers |
| Test speeds | — | `testMotion` reaches the guided AGV (2.5 m/s, 1 m/s²; docking stays 0.2 m/s) |
| Tests | — | vehicles `test_lifecycle` 7, `test_guided` 12; fms `test_agv_legs` 53, `test_guided_worker` 6 (one with Jazzy message types). fms 219 under ROS, vehicles 310 (+6 Windows-only), simulator 215; Kit load test 0 failures |

Second half of the step:

| What | Before | Now |
|---|---|---|
| Pallet lanes | Generated lanes too tight at J1, J4, J8, J9: several legs impossible, DOCK → outbound 260 m | Six lanes in `fleet_routes.usda` straightened; DOCK → outbound 174–186 m. 54 of 56 port pairs pass a kinematic check; ASRS_OUT ↔ ASRS_OUT_2 fails and no mission uses it |
| One leg, one command | The worker followed a path; the lifecycle existed but was unused | Each pallet leg runs as one command with its ID; the job list shows its state |
| Pallet AGV asked to step aside | Refused by the worker (a regression of RB.4d) | A guided step-aside to the spot in either gear, or a note why it is impossible |
| Transfer handshake | RB.3's desk existed, nothing used it | Every load movement has one transfer (`warehouse_fms/transfers.py`): opened at the job start, picked up when the ledger accepts the departure, committed when it accepts the placement; cancel after pickup or a fault holds it. The ledger still owns the slots; each step is one Kit log line |
| Vehicles extension | 1,032 lines plus 749 inherited: a single-forklift demo (own mission, docking, Nav2 stack) beside the fleet code | 169 lines, fleet only (`WarehouseVehiclesExtension`). Removed: `nav_client`, `graph`, `docking`, `routing`, `robot`, `shared`, `commissioned/` (its `occupancy.py` moved up; `rear_drive` is now `control.wheel_command`), `nav2_launch.py`, `nav2_docking.yaml`, both behavior trees, and the Simulator's unused standalone `config/fleet_nav2.py` |
| Nav2 parameters | A forklift file patched at launch into AMR or forklift variants | `config/nav2.yaml` is the AMR file as it runs; the launch fills in map, frames, radius, speed, acceleration. Effective AMR values compared before and after: identical |
| Tests | — | fms 232 under ROS, vehicles 147 (+6 Windows-only; the demo's tests went with it), simulator 211, stations 20; Kit load test 0 failures |

A scene without `/World/Fleet/Missions` no longer gets forklift controls or automatic map discovery from this extension.

Open: the owner saves and activates the new route draft in Setup > Routes; then the Isaac run (one pallet AGV ASRS → processing → D4 and
Inbound → ASRS, back to H2). Nothing of RB.4 has run in Isaac yet. Correction: the return to the holding position was missing when RB.4 was
reported as code done; it came with RB.5.

## RB.5 Carton AMR: batches, corridor, return home (2026-12-22, code done; Isaac run open)

| What | Before | Now |
|---|---|---|
| What a carton AMR carries | One carton per order | The order's cartons as one batch (V8 slide 08): the storefront order's lines decide them, at most four, one per unit below four units. The batch keeps its load ID; its cartons are `CARTON_7_1` … `_4`. The shop needed no change |
| Batch in the scene | One carton at full size | Up to four cartons, 2 × 2, at half scale |
| Carton lanes | 77 lanes allowed cartons | 38: pick faces, packing, shipping, H1's stand-in docks (route data only, no geometry) |
| Keep-out | Nav2 could plan anywhere on the floor | Each carton stack gets a map copy with everything outside its lanes occupied (2.0 m each side, 1.5 m on spurs); 30,934 → 1,181 m² |
| After a job | Vehicles stayed at the last port | Every vehicle returns to its holding position after 15 s without work |
| AGV on its way home | Took the first heading that worked; one that had stepped aside was refused ("more than 3 m from the route graph") | Takes the shortest way clear of parked vehicles, in either heading, or drives straight back beside its dock. Undocked AGVs join the nearest pallet lane up to 12 m away |
| Guided AGV in curves | Cruise speed in every curve | Slows so sideways acceleration stays within the limit |
| Joining a straight lane | Nodes in the middle of a straightened lane were not found, so some legs were refused | Any point on the lane counts |
| Test orders | One unit, so one carton | Four units |

Checked in Gazebo, not in Isaac: one retail order pick → pack → ship → home (at most 0.52 m from its lane), and one pallet order with both AGVs back
on their docks (365 s). Two retail orders at once with two AMRs (964 s): both shipped, no fault, both AMRs waited for each other at junctions and came
home; at most 0.56 m from their lanes, never outside the corridor. No step-aside was needed, so that inside the corridor is still untested. An earlier pallet run left its path by 0.75 m: the curve limit alone did not cure it, the Gazebo model's
turn-rate cap was the second cause.

Known limits: an AGV leaving for a job still asks the AGV parked beside the lane to step aside (the lane runs 2–2.4 m from both docks and moving it did
not help). A returning vehicle finishes its trip before taking a job. A running stack keeps its corridor until restarted. PACKING_OUT → SHIPPING_IN stays an AMR leg, as the scene has no conveyor there.
Open: the owner activates the route draft; then the Isaac run (pick face → packing, back to H1).

## RB.6 Trolley AMR: its own loop, dispatch at D5, the empty trolley back (2026-12-22, code done; Isaac run open)

| What | Before | Now |
|---|---|---|
| The trolley's journey | Sorter → buffer, and it ended there | Sorter → buffer → truck dock D5 under the same ID, then an empty trolley back to the sorter (V8 slide 09). It waits `dispatchSeconds` in the buffer and again at the dock; one trolley is in the loop at a time |
| Dock D5 | Only in the site register | Port `TROLLEY_DISPATCH` at (−98.0, −258.2), a place on the open floor: the scene has no dock door there and no geometry was added |
| Empty trolley | None | Template `EmptyTrolley`: the scene's own steel cart with its 18 cartons switched off (config layer only) |
| Trolley lanes | 71 of the 77 lanes allowed trolleys | 37, ten of them new: a loop round the buffer with waiting places before each junction. Two missions added: `TrolleyToDispatch`, `TrolleyReturn` |
| Keep-out | The trolley's Nav2 could plan anywhere on the floor | Only its own lanes, 2.6 m each side and 2.1 m on spurs: the margin a carton AMR has, for a circle 0.6 m larger. It steps aside only to waiting places on its lanes |
| Customer's cancel | Checked when the trolley *arrived* in the buffer, although the deck and `WINDOWS_TEST.md` say before it leaves | Checked at the pick-up: the shop commits every order on the trolley first, or it stays at the sorter |
| Speed with a load | AMRs drove every leg at the empty speed | The loaded speed of V8 slide 16 on the leg with the load (trolley 1.0 of 1.2 m/s, carton 1.2 of 1.5), through Nav2's speed limit. Not in test motion, which is the same for AGVs |
| Trolley AMR's way home | Its lane passed parked AMR_02 closer than the traffic cells allow (2.6 m between the bodies), so it could neither leave nor come home while AMR_02 was parked. The committed lanes had this too | Waiting places H42 and H62 moved 1.6 m and 0.9 m: no AMR parked at its place, even 0.2 m off it (Nav2's tolerance), blocks another one's way |
| Where a vehicle steps aside to | The nearest place that was far enough by distance, which the traffic rules could still call "in the way": AMR_02 was sent to the same place every minute | Only a place the traffic rules themselves call clear, for AGVs and AMRs |
| Activating new lanes | A lane that only changed *who may use it* had to be empty, so a vehicle parked on one held the switch back for ever | Such a lane concerns only the vehicle types that gain or lose it. A lane that moves still has to be clear of everyone |
| Windows dry run | Its scratch database had no active lanes, so since RB.4 every pallet job in it would have been refused | The driver loads, validates, saves and activates the authored lanes itself |

Checked in Gazebo, not in Isaac: one order's trolley sorter → buffer → D5, an empty one back, the carton shipped, both AMRs home (986 s, no fault).
The trolley AMR drove 752 m, at most 0.24 m from its lanes; neither AMR left its corridor. The first run got stuck on the way home and led to the
rows "way home" and "steps aside to". The speed limit was checked on its own: a 40 % limit gave 0.60 m/s, and the next leg cleared it.
Tests: fms 258 (ROS), vehicles 150 (+6 Windows-only), simulator 220 (+1 skipped), stations 20, wms 49 (+1 skipped); Kit load test 0 failures.

Known limits: an empty carton AMR cruises at about 1.2 m/s, not the slide's 1.5 (Nav2's MPPI with the slide's acceleration; to tune). A full trolley
waiting in the buffer when Isaac restarts travels on without its scene object. The changed step-aside choice has a unit test, but no run needed it.
Open: (1) replacing an active route revision by one that moves a lane waits as long as any vehicle is parked on that lane, as R07 asks ("full
footprint clear"). Lanes E024 and E059 end at AMR_03's and AMR_01's own places, so on a database with an older active revision the switch waits for
ever; a first activation, and the dry run's scratch database, are not affected. Since 2026-12-23 an idle vehicle parked at its own
unchanged place counts as clear of a changed lane. (2) The Isaac run (sorter → buffer → D5, empty trolley back).

## Obstacle detection: vehicles see objects and each other (2026-12-22, code done; Isaac run open)

Asked for by the owner: "whatever the deck dictates". Rules used: TR-16 (AGVs wait, AMRs avoid only within permitted constraints), architecture
slides 36 (wait with a clear reason; one-way rules hold), 57 (scan at 10 Hz, obstacle layers, stale data stops), 32 (unaffected vehicles go on),
109 and 110 (editable distances and timeout).

| What | Before | Now |
|---|---|---|
| Seeing | Nothing: the scene's lidar crashes Isaac 6.0.1 and is off | PhysX ray casts from each vehicle with a job: 180 rays, 10 m, two heights, 10 times a second. What is on the map is left out. The other vehicles always count, at their loaded size, even without a collision shape |
| Pallet AGV | Drove its path whatever stood there | Brakes on its stopping curve, stands 1 m before the obstacle, drives on once the way has been clear for 1 s |
| Carton and trolley AMR | The same | Slows to 0.5 m/s from 4 m, stands at 1 m. After 10 s it plans a way round: inside its own lanes, at most 3 m from the granted path, and only with a new grant. Otherwise it waits |
| Nav2 costmaps | Map and inflation only | Also an obstacle layer on `/<vehicle>/scan`, local and global |
| No scan for 1 s | – | The vehicle stops ("no obstacle scan") |
| Extra stop layer (AMRs) | – | Nav2's Collision Monitor between the controller and the wheels: brakes when the vehicle's own size would touch something within 1.2 s, and stops it when the scan is over 1 s old. A stack without the package logs a warning and drives without this layer |
| Another vehicle in a reserved corridor | The whole fleet was interlocked | The vehicle that sees it stops; the others go on. Without a scan the old interlock still applies. Leaving one's own corridor is still an interlock |
| Operator | – | The job says "Stopped for AMR_03; drives on when the way is clear", and the Logs tab keeps it |
| Settings | – | `obstacles.*` in `parameters_v8.json` (all marked as assumptions to validate); on/off: `exts."warehouse.vehicles".obstacleDetection` |

Checked in Gazebo, not in Isaac: one carton and one pallet order with five obstacles (933 s, no fault, both delivered, all vehicles home).

| Obstacle | Vehicle | What it did | Smallest gap |
|---|---|---|---|
| Box, 25 s | AMR_02 | Stopped, went on | 0.94 m |
| AMR_01 in the lane, 40 s | AMR_02 | Stopped, went on | 0.96 m |
| Box, 25 s | AGV_02 | Stopped, went on | 1.17 m |
| AMR_03 in the lane, 25 s | AGV_02 | Stopped, went on | 1.15 m |
| Box beside the middle of the lane, for good | AMR_02 | Stopped 10 s, went round | 0.50 m |

Repeated with the Collision Monitor (917 s, no fault, both delivered, all home): the same stops; passing the box beside the lane left 0.37 m. The
monitor never had to step in, as the vehicles' own watch acts first. On its own, with made-up scans, the real node passed a clear road and a box
1.3 m to the side, halved the speed 0.6 m from a box, stopped at 0.05 m, let the vehicle reverse away, and stopped it without a scan. Something already
inside the vehicle's own circle holds it in every direction. Tests: vehicles 161 (+6 Windows-only), the others unchanged; Kit load test 0 failures.

Earlier runs led to two changes: Nav2's `failure_tolerance` was 0, so its first cycle without a free path ended the drive and interlocked the fleet
(now 5 s); and a "way round" was once a 174 m loop back along the lane (now at most 3 m from the path).

Known limits: the real PhysX ray cast has not run yet, as the Mac has only a stand-in. Loads standing on the floor have no collision shape and are not
seen. A box in the middle of a 4 m lane leaves no room to pass, so the AMR waits until it is gone; another approved route is RB.9. The Collision
Monitor serves the AMRs only; the pallet AGVs do not run Nav2. Its package still has to be installed on the workstation (`WINDOWS_TEST.md`).
Open: that installation; the Isaac check (`WINDOWS_TEST.md`, level 5).

## RB.7 Mixed-fleet coordination: all types together (2026-12-22, code done; Isaac run open)
| Area | Before | Now |
|---|---|---|
| Grants (arch 100, 107; TR-06 to TR-10) | A vehicle got its whole route or waited; one vehicle drove alone 68% of a three-vehicle run | Stretch by stretch (`stretches.py`): about 25 m ahead, extended while it drives, so a vehicle follows another one. It waits only outside junctions and port approaches. AGVs (`guided.py`, `fleet_worker.py`) and AMRs stop at the ungranted boundary with the means they stop for an obstacle; without obstacle detection the whole route is granted as before |
| Preventing gridlock (V8 15, arch 32, 100) | A route was granted when it was free | A stretch is granted only if afterwards everyone can still finish the whole job and drive home, one after another, while the others stand still. The remaining legs come from the lanes (`_onward`) |
| Circular waits | Two waiting vehicles on each other's path | A wait-for graph with circles of any length (`wait_graph.py`). One without load and grant hands its job back; if there is none, the operator is told once and nothing is released |
| Clearing the way | A free place nearby | Home, when its way there is free; else a place clear of everything the others still have to drive, not only of their current leg |
| Ranking (V8 15) | Priority, waiting time, straight-line distance | Also: packing full on both sides (drain it first, +4) and packing empty (feed it, +2), judged at assignment; distance over the vehicle's own lanes; no permitted route = not eligible |
| Decision history (TR-24, arch 25) | Job and route events only | Every assignment, grant, wait (each reason once), stop, release, hand-back and deadlock as `fms_...` in the load's ledger journey; kept while the ledger is away |

Gazebo, test speeds, each on fresh state:

| Run | Whole routes (before) | Stretches (now) |
|---|---|---|
| One of each type: a carton order, a pallet order, a trolley loop | 1,274 s; two or more driving 31% of the time | 851 s; 67% |
| All five vehicles: three carton orders, two pallet orders, a trolley loop | not run | 1,529 s; 73%; all orders delivered, all home |

In both new runs: no contact (smallest gap between two bodies 3.9 m, while parked at the docks), no interlock, never two loads at one place, no repeated
ledger step, ledger check clean, no deadlock. In a traffic model with random jobs on the same lanes (no ROS) the new grants did about 67 jobs an hour
against 41, and no seed locked up. Tests: fms 302 (ROS), vehicles 161 (+6 Windows-only), simulator 221, stations 20, wms 49; Kit load test 0 failures.

Three earlier five- and three-vehicle runs were stopped and led to changes: a vehicle stepped aside onto another one's later route; one at its goal
was counted with more floor than it holds there; and the only free place for the trolley AMR lay behind the vehicle it had to clear the way for.

Known limits: orders carry no dispatch cutoff, so cutoff urgency is not ranked (waiting time is). Payload weight is not checked, only the vehicle type.
Energy is the 30% floor until RB.8. A lane is two-way, so a vehicle still waits at a port while others use its only way out (AGV_01 waited minutes at
the ASRS); alternative routes are RB.9. A vehicle that cleared the way may drive home and be asked again. Open: the Isaac run (`WINDOWS_TEST.md`, level 5).

## UI: one Start button, AGV lanes edited on the map (owner, 2026-12-22; Isaac check open)
Owner: "the UI makes the process of getting the run started too roundabout for now. REFER TO THE PPT for the present UIs, and make sure that
the pathing for the AGV is editable through the UI" (arch 19, 20, 74–87).

| Area | Before | Now |
|---|---|---|
| Starting on a new database | About ten clicks in two places: Discover & Validate; Setup > Routes: load, create routes, validate and save, validate, save, request activation; Initialize Run; Start | **Start simulation**, one click. `run_control.next_step` names the next open step, `_advance_start` carries it out. Each step is tried once; the first failure stops it with the reason |
| Starting with an active graph | Discover & Validate, Initialize Run, Start | One click |
| Starting again after Stop | Refused until the operator stopped the timeline and released the controls under Fleet > Vehicles | One click; the old run's controls are replaced |
| Header | Six buttons | Start simulation / Resume / Cancel start, Pause, Stop. The single steps are under Run & results |
| Overview (S00) | Chips and the vehicle table | Also a checklist: ledger, scene, route graph, run |
| AGV lanes (R02, R04B) | A route had to be named first; two drop-downs added a straight lane, and typed dx/dy moved a point. The existing lanes could not be bent, turned or deleted | **Edit AGV lanes**: the lanes on the map of the floor. Drag points, add bends, draw lanes and holding points, one-way or two-way, close to the AGVs, delete, undo, exact x and y; the free space beside the lane is shown after each edit |
| Route library (R01) | Empty at first; authored lanes could not be loaded again once a graph was active | One route per scene mission from the start; **Load authored lanes** at any time |
| Which lanes an AGV takes | Always the shortest way, also when a longer route had been drawn for the journey | A named route's own lanes come first for its journey (`route_network.DRAWN_COST`) |
| Validation | Connections, room, turns at the drawn corners. Lanes the AGV cannot steer were found during the job | Also the guided AGV's own planner on every loaded and empty trip (`agv_legs.undrivable`, about 2 s off the Kit thread) |
| The place of a failed check (R04) | Never shown: the position was dropped before it reached the page | Circled; **Fix in editor** opens the map there |
| Moving a junction | Its controlled area stayed behind | The area moves along |
| Guides in the scene (arch 20) | Only a route's own lanes, all green | All AGV lanes after an edit: green one-way, blue two-way, amber controlled areas (session layer) |

Gazebo, fresh database: the west trunk lane was dragged 2 m aside with the page's own mouse actions, then **Start simulation** pressed once. Lanes
validated, saved and active as r1 with the run going a few seconds later; AGV_02 delivered a pallet order over the moved lane (8 cm from the new
bend), shipped after 232 s, no fault. Tests: fms 303 (ROS), vehicles 162 (+6 Windows-only), simulator 240, stations 20, wms 49; Kit load test 0
failures. The dry run now presses the same button.

Known limits: the window has not been seen in Isaac; whether the map follows the mouse exactly on the PC's display scaling has to be looked at there
(`WINDOWS_TEST.md`, step 5; the x and y fields do not depend on it). Editing AMR lanes changes the floor Nav2 may use, not a fixed path.

## Route speed and new junctions (2026-12-22; Isaac check open)
| Area | Before | Now |
|---|---|---|
| A route's maximum loaded speed (R03) | Validated and saved; nothing used it | Goes with the job for that journey and holds on the loaded leg: the AGV's cruise speed, or Nav2's `speed_limit` for an AMR (`route_network.loaded_speed`) |
| A junction in the middle of a lane | Could only be authored in the config layer | **Add junction** on the lane map: cuts the lane at the point clicked and adds the controlled area and a holding point outside it on each side; the route that owned the lane owns its pieces |

Gazebo: junction J19 added on the west trunk lane and `BulkToOutbound` limited to 0.8 m/s through the Routes page, then Start. The pallet was shipped after
327 s without a fault; AGV_02 drove 2.5 m/s empty and at most 0.81 m/s loaded. The first try interlocked the fleet: the limit had been put in the scene
plan, which is compared with the scene on every tick. It is now an argument of its own, with a test.

## RB.8 Charging (2026-12-22; Isaac check open)
V8 15 and 17, arch 31, 39, 117. The holding positions serve as the charging positions: existing equipment, no scene change.

| Area | Before | Now |
|---|---|---|
| Battery model | One guess for all: percent per km; levels stood still while nothing drove | Per type from slide 17 (runtime over the 20–80 % window, 90 min recharge) on simulation time: empty, loaded, idle and handling use (`battery.Rates`) |
| When a level rises | Whenever a vehicle stood on its place | Only on a connection Stations confirms: reserve, dock, connect, charge, disconnect, depart (`warehouse_stations/operations/charging.py`) |
| Who charges | The rules existed but nothing called them | Below 30 % when idle, or when no queued job fits the battery; lowest level first; released at 80 %; below 20 % no work. Own position if free, else the nearest one of its type; it drives there if needed |
| Staggered starts | - | While one vehicle of a type charges, another one that may still work goes on working |
| Energy check (TR-20) | A fixed minimum | Job + way to a charger + 10 % reserve; otherwise the job stays queued with the reason. The slides ask for a reserve but give no value: 10 % is an assumption (`charging.reserve_soc`) |
| Operator | - | Battery column on Overview; **Chargers** under Setup > Traffic profiles, each can be disabled (V8 slide 19) |

Gazebo (batteries 30 times faster): AGV_01 at 22 %, AGV_02 at 45 %, AMR_01 at 25 %, AGV_01's own charger disabled. AMR_01 charged where it stood,
25 to 80 %. AGV_01 waited until AGV_02 had left for the pallet order, drove to AGV_02's charger, charged from 19 to 80 % and went home; AGV_02,
back at 26 %, then took the charger and reached 80 %. Order shipped after 222 s, no fault. Tests: charger handshake 5, battery 5, FMS 5.

For a demonstration set `/exts/warehouse.fms/batteryScale` (1 is real; 30 charges 20–80 % in three minutes) and a vehicle's `warehouse:batteryPercent`.
Known limits: the split between empty, loaded, idle and handling use is an assumption; seven bays in the slide, five positions here; the charger
models in the scene stand near the positions, not at them.

## RB.9 Disruptions and recovery (2026-12-22; Isaac check open)
V8 10, 18, 19; arch 32, 39, 104–106; TR-04. Operated under **Run & results > Disruptions**, on the Stations tab and on the Fleet tab.

| Area | Before | Now |
|---|---|---|
| Maintenance visit, route closure | - | Any junction, station or lane can be closed: nobody new enters, what is inside leaves, only then is it closed; it opens again only when the operator says it was checked (`disruptions.py`) |
| Alternative route | A lane could only be taken out by a new route revision | New legs avoid closed lanes and take the way round if there is one. A vehicle already waiting at a closed area is planned again: an empty one through the dispatcher, a loaded one from where it stands, with its load (`_go_round`) |
| Pedestrian crossing | - | The same, for 15 s once clear, then it opens by itself (nothing senses a pedestrian; the time is an assumption) |
| Station fault | A `blocked` slot stopped deliveries, and only the ledger could set it | Taken out of service with a reason: no new job to it, its processing timer stops and keeps what was done, back in service on a click |
| Vehicle fault | Every vehicle stopped until the operator pressed Stop and cleared the fault; the loaded vehicle's job was lost | Only that vehicle stops and keeps its load and its place. After an inspection (it must be measured standing still) it goes on with the load from where it stands, also from the middle of a lane |
| Battery empty | The level reached 0 and the vehicle drove on | It stops where it is, with its load |
| Step-aside of an AGV | Looked at the nearest free place only; both vehicles waited for good when no clear curve led there, or when the curve crossed the floor the other one held | Takes the nearest place with a clear way that the other one does not hold (`_place_aside`) |
| Window | Pages were rebuilt every 3 s, which closed an open drop-down | Only when something shown has changed |

Gazebo, one pallet and one carton order in one run: lane E041 closed, AGV_02 stopped with its pallet and sent on after 15 s, a crossing at J5, the
outbound place out of service for 105 s. AGV_02 went round the closed lane, the pallet was placed after 289 s, both orders were dispatched, no
other vehicle stopped for the fault, and AGV_02 parked at home. In a second run E041 closed after the job was planned: AGV_02 took the way round
from the source and the pallet shipped after 287 s. These runs found the two step-aside faults and the missing reroute above. After the last one the
way back from a far step-aside was extended (12 to 20 m); that change is tested on the real map, not in a run.
Tests: fms 333 (ROS), vehicles 162 (+6 Windows-only), simulator 242, stations 25, ui 40, wms 51 (+6 against the real shop).

The other slide 18 events hold through earlier steps: full buffer, missing load or trolley and a wrong or repeated
transfer (`test_transfer.py`), blocked path (TR-16, step-aside), low battery (RB.8).
Known limits: a vehicle notices a closed lane only when it stands before it, not on its way there. An area cannot be closed for
good while a parked vehicle stands in it: move it out first.

## RB.10 Readiness barrier (2026-12-22); the package move is not done
| Area | Before | Now |
|---|---|---|
| A stopped or failed extension | Start ran until something was missing | Start refuses and names it (`hub.missing`, slides 17 and 52); also in the Overview checklist |
| Stations | Not in the registry | Registers like WMS, FMS and Vehicles |

Not done: folding `warehouse.ui` into `warehouse.simulator/ui`, and RB.12. Both only move files and change no
behaviour, so they wait until RB.4–RB.9 have run in Isaac: a fault there is easier to trace without a move of every file in between.

## RB.11 API v1.0 in the shop (2026-12-22)
Arch 63, 64, 93–95, 104. The shop's own pages are unchanged: they need a payment and an address, which the contract does not have.

| Area | Before | Now |
|---|---|---|
| Checkout | `POST /orders`, retry-safe by its payment | Also `POST /checkouts`: retry-safe by `checkout_id`, all lines or none, checked against the run and the catalog revision; the answer, also a refusal, is recorded with the order in one transaction |
| Lost answer | List all orders | `GET /checkouts/{id}`, `GET /orders/{id}` with a revision |
| Cancellation | At once or `cancelling` | With `cancellation_id` and the expected revision; `GET /cancellations/{id}` tells returning, completed or rejected |
| Refusals | A message | Also a `reason_code` |
| Run | The shop did not know it | The warehouse reports it (`PUT /simulation/run`) whenever it changes; no new checkout during a recovery hold |

Differences from the slides: orders survive a new run (owner, 2026-12-16), so an order is found whatever `run_id` is sent. No 429: nothing queues requests.

## Simpler start, robot tests, plain-language window (owner, 2026-12-23)
Owner, with a photo of the workstation: activation is too complicated, starting should be simpler, a button to test each robot type,
a more intuitive window. The photo showed a dead end: **Request activation** was pressed before any run existed. Its first gate reads
where the vehicles stand, which is known only after Start has set them up, so it could never pass, and the message was cut off.

| Area | Before | Now |
|---|---|---|
| Lanes into use | Validate, Save revision, Request activation, then Start; in the wrong order it waited for ever | **Use these lanes**: one press validates, saves, starts the simulation if needed and activates. The three gates are unchanged; the single steps stay under *Check step by step* |
| Activation without a run | "set measured warehouse:loadedRadius…", cut off | "The robots switch to these lanes by themselves once the simulation runs", with a Start button; Start takes a waiting request along |
| A newer draft while an older one waits | Refused | The older request gives way |
| Robot tests | Only the guided test of a named route, on its page, after activation; it did not start a vehicle's Nav2 | **Test** per type on the Overview: starts the run if needed (orders on hold), wakes one robot, drives its mission empty, reports the end. **Start orders** then lets the shop's orders go |
| A test or charger drive as the first job of a run | The FMS had not adopted the scene yet and would have stopped the vehicle | Every job adopts it first |
| Overview | Chips, a text checklist, *Open Routes* as the green button | A box that says what is going on and what to press, four steps, the test cards, the robots. Errors are shown whole |
| Header and footer | "Phase 1 transport legs - no motion commands sent", "Docking preflight 0/9", amber chips before Start | Empty when there is nothing to do; amber only for a real fault |
| Commissioning page | A green *Auto-commission fleet* looked like a required step | Says that Start does it |

Checked: Gazebo with the real Nav2 and the real buttons, twice. Run 1 began with the photo's situation (activation requested, nothing
running); then the three tests (AGV_01, AMR_01, AMR_03 all arrived), **Start orders**, and one retail and one bulk order dispatched. Run 2
changed an AGV lane while running: saved and active 3 s after the press, then a pallet delivered and dispatched. The pages were looked at
through an HTML stand-in for omni.ui, not in Isaac. Not checked: the look and the buttons in Isaac itself.
Limits: a test drives one fixed mission per type (`TEST_ROUTES`); a test that ends in a fault is cleared under Fleet > Dispatch & traffic.

## A run that is running but moves nobody (owner, 2026-12-23)
Owner, with two photos: "the run isn't actually moving the robots". The window said *Run RUN_0001 running*, **Start simulation** was greyed
out, all lanes were active, and the forklifts stood at their places. Nothing said why. The photos do not show which cause it was; these are
the ones found in the code, each now covered by a test.

| Area | Before | Now |
|---|---|---|
| Pause (the Simulator's or Isaac's own) while a robot has a job | The FMS took the standing clock for lost robots and locked each one. After **Resume** the run was "running" and nobody moved | The jobs wait as they are and go on at **Resume** |
| Stop, then Start in the same Isaac session | Locks, grants and carried loads of the old run stayed | A clock back at zero clears them: every robot stands at its place again |
| A run left open (Isaac closed or crashed, or its own Stop pressed) | Start greyed out, robots not set up in the new session, no way forward but a **Stop** nobody was told about | **Start simulation** stays available, closes that run and starts a new one. **Test** and **Use these lanes** do the same |
| Isaac's own pause during a run | The window went on saying "running" | "Isaac's own clock is paused", with **Resume** |
| Why nobody drives | Only in the Logs and Fleet pages; a locked robot was listed as *Available* | The box on the Overview says it: locked robot, failed or starting navigation, last failure, what a job or order waits for, automatic work off, no order, ledger down |
| ROS router not running | Robots waited 90 s and failed in the log | Start refuses and names terminal A |
| Isaac's own ROS bridge | Depended on a setting only the automated runs made (`ZENOH_CONFIG_OVERRIDE`) | The Vehicles extension sets it, unless it is set already |
| Obstacle rays | At 0.31 and 0.9 m in absolute height, although the floor lies at −0.74 m: they passed over everything lower than 1.05 m | Measured from the floor the vehicle stands on. Checked with rays through the real scene's collision outlines along all job legs: the building blocks nothing |
| Forklift speed after a pause | The controller's ramp ran on while the clock stood | It waits with the clock |

Checked: Gazebo with the real Nav2, the real buttons and the vehicles at the places measured in the real scene. A forklift and a carton AMR
were each paused for 20 s with the Simulator's Pause and 8 s with Isaac's own, stood still with their job, and drove on; then Isaac's Stop,
one press, and each type reached its destination in the new run. Kit load test: 0 failures. Not checked: in Isaac itself.

## Faults an operator can solve from the Overview (owner, 2026-12-23)
Owner: "continue to work on fixes and to ensure that the Isaac Sim extension is working seamlessly".

| Area | Before | Now |
|---|---|---|
| One robot's fault | An error while looking after one robot stopped the jobs of all of them | Only that robot is locked, with its reason |
| Nav2 of a driving AMR dies | The robot rolled on with its last speed command, and its Nav2 stayed down | The robot's own ROS worker sends zero speed; Nav2 is restarted once; **Inspected: go on** gives the robot back |
| A forklift whose command gate shut after 2 s without commands | Shut for the rest of the session | **Inspected: go on** opens it again |
| A robot that may drive but stands | The Overview said "Running" | After 10 simulated seconds: "has a free path but does not move", and whether speed commands reach its wheels |
| Nav2's codes | `follow_path status=6 error=105` | Plain words, for example "it made no progress on its path" |
| Giving a robot back | A button on another page | On the Overview as well, right under the box that says so |
| A load on a robot when a run is stopped | Its destination stayed reserved and that line stood still until a command-line tool was used | The Overview names it: **Put down there**, one press |
| Isaac closed and opened again | Loads waiting at a port were known to the ledger but missing in the scene: robots carried nothing visible | Their objects are made again at their ports |
| Start before the robot models have loaded | Failed with a commissioning error | Start waits and says so |
| Scene file is a Git LFS placeholder | Isaac opened an unreadable file | The message names `git lfs pull` |

Checked: Gazebo with the real Nav2 and the real buttons. (1) AMR_01's Nav2 killed at speed: it stopped, Nav2 came back, and after
**Inspected: go on** a carton AMR finished its journey. (2) **Stop** while AGV_02 carried a pallet, the scene's loads removed, **Start
simulation**, **Put down**: the pallet was received
1 s after the press, and it and the carton order were both dispatched; the ledger reconciles. Kit load test: 0 failures.
Not checked: in Isaac itself, in particular reading the wheels' last command from its graphs, and the forklift gate.
Limits: a trolley or a replenishment pallet that was on its way when Isaac closed travels on without its object or starts again from its source.

## AGVs on the deck's blue lines, and a fleet view that shows it (owner, 2026-12-23)
Owner: "do you see the blue lines in the ppt slide and the actual scene? that is the path the AGV should be following"; and on RViz: "not
helpful at all ... make sure that the full warehouse scene along with the specific areas are highlighted and ... show the robot paths with
dotted lines".

| Area | Before | Now |
|---|---|---|
| Pallet lanes (`fleet_routes.usda`) | Generated from free floor: diagonals across the middle of the hall, shared with the AMRs | The blue network of slide 07 where it is painted on the scene's floor: south spine J1–J3, loop round Z03, west spine, J2, ASRS approach. Differences and reasons: simulator `README.md`, "Route network" |
| ASRS to outbound | 156 m | 338 m: that is the length of the deck's way round |
| Names of junctions | J1–J3 were other places than on the slide | J1, J2, J3 are the deck's; the old J2 and J3 are J20 and J21 |
| New lanes on a PC that already ran | Never used: Start kept to the first lanes ever saved | The delivered lanes are the default at every start of the extension; only lanes drawn on top of them are kept. (The first version took a new file only once and missed it after a broken-off start or **Load authored lanes**: owner's photo, corrected the same day.) The switch is requested before the fleet starts |
| Switching to other lanes | Waited for ever: an idle AGV at its own parking place counted as standing in a changed lane; a junction that moved barred all floor between its two places; new jobs were handed out and then stood before the barred lanes | An idle robot at its own unchanged place does not hold back a changed lane beside it (a changed junction must still be empty); a moved junction counts as two places; new jobs wait for the new lanes (deck R08) |
| AGV parking places | Linked to the lane on their east side only | Linked towards the west, as the deck's Z15 spur, and east through J7. Otherwise an AGV would drive 100 m backwards |
| Traffic on a long two-way lane | Grants looked 25 m ahead for a place to wait. When all of those lay on the other AGV's way home, the second one stood at its place for the whole trip | It is let through to the next safe place, up to 75 m on |
| RViz map | The first robot's keep-out map: everything outside its lanes black | The racks and walls of the whole hall on a light floor, turned like the slide |
| RViz areas | None | 14 named areas of the deck in colour, where their equipment stands; the areas without equipment in the scene (Z05, Z08, Z09, Z12, Z19–Z22) are left out |
| RViz paths | AMRs only, a thin line; forklifts showed nothing | Every robot: name, destination, the rest of its granted path as dots in its own colour, a ring at the end (the ROS worker publishes `/<ns>/route`) |
| RViz panels | Displays and Views beside a small map | The picture and the three AMR cameras |

Checked outside Isaac: all job, empty and home trips on the real scene and map; Gazebo with real Nav2 (two pallets, a carton, a replenishment, everyone
home; both AGVs on the blue lines); 12 random traffic runs without a standstill; one press of Start on a database with the old lanes; the view in real
RViz.
After a restart the robots stand empty at their places, so nothing holds the switch back; it was tried from every lane file ever delivered.

## The AMRs drive at the deck's speeds, and the fleet view says why a robot stands (owner, 2026-12-23)
Owner, with a photo of Isaac and RViz: "there is no visibility or movement again". In the photos the AMRs had turned towards their paths but
never left their places.

Cause: RB.2 passed the slide's acceleration (carton 0.5, trolley 0.3 m/s²) to Nav2's MPPI controller as `ax_max`. MPPI does not use it as
"how fast to gain speed" but as how far a sampled speed may differ from the measured one per step. With 0.5 the robot turned, crept at
0.05 m/s and gave up after 10 s (Nav2 error 105). The Gazebo runs missed it because test motion leaves `nav2.yaml`'s own 3.0; only a normal
**Start simulation** used the slide's value.

| MPPI `ax_max`, real controller, path to the robot's left | Result |
|---|---|
| 0.5 | 0.4 m, then gave up (error 105); the same with and without wheel losses |
| 1.0 / 1.5 / 2.0 (0.1 s lag, 0.04 m/s loss) | Creeps: at most 0.09 / 0.25 / 0.70 m/s |
| 3.0 (same losses) | Drives, 1.18 m/s; gains 0.67 m/s in its fastest second |

| Area | Before | Now |
|---|---|---|
| AMR acceleration | The slide's value as `ax_max` (`--accel`) | `nav2.yaml`'s 3.0 on every start; `--accel` removed. Speeds stay the slide's |
| Fleet RViz, top line | Nothing | The Overview's words: how many robots drive, or what holds them up (red when it needs the operator), and how much slower than real time Isaac runs |
| Fleet RViz, label of a robot | Name and destination | Also what it does or waits for, or why its last job stopped |
| Isaac busy or closed | The view stood still without a word | "Isaac has said nothing for … s" |
| A robot whose last job failed | "Available" in the fleet table | "Its last job stopped: …" until it drives again |

Differs from the deck (corrected in the next entry): the AMRs speed up faster than slide 16 says (0.67 against 0.5 and 0.3 m/s²). Keeping to it needs a speed ramp after
the controller (Nav2's velocity smoother), not built. The AGVs keep the slide's 0.3.
Checked outside Isaac: the controller alone (table above); Gazebo without test motion (a carton delivered, four robots driving at once, no error 105;
its AMR stacks still had the test cruise of 3.0 m/s, a fault of the test harness, corrected in the next entry); the view in real RViz; Kit load test 0 failures. Not run in Isaac itself.

## AMRs on slide 16's speeds and acceleration; new lanes in the middle of a run (owner, 2026-12-23)
Owner: "build the speed ramp so the AMRs match slide 16, and continue working on the remaining items".

The Nova Carter's own drive graph already ramps: its DifferentialController node limits the speed to 1.0 m/s and gains and brakes with 2.0 m/s²
(read in the 6.0 asset; the rule read in the node's 6.0.1 source). So the slide's value goes there and needs no extra node or package.

| Slide 16 | Before | Now (real Nav2 controller) |
|---|---|---|
| Carton AMR, acceleration 0.5 m/s² | 0.67 | 0.50 |
| Trolley AMR, acceleration 0.3 m/s² | 0.65 | 0.30 |
| Carton AMR, 1.5 m/s empty / 1.2 loaded | 1.2 empty | 1.51 / 1.21 in Gazebo |
| Trolley AMR, 1.2 m/s empty | 0.97 | 1.20 |
| Off its path at a rounded corner | 0.16 m | 0.14 m |

| Area | Before | Now |
|---|---|---|
| Ramp (`fleet_control.py`) | The asset's 2.0 m/s² | The slide's, per robot type, when the controls are installed (session layer). Braking stays 2.0. Test motion keeps 2.0 |
| MPPI (`nav2.yaml`) | `vx_std` 0.2, PathAlign weight 14 | 0.4 and 28: it samples up to the full speed and still holds the lane |
| Lanes changed while robots drive | A robot on a changed lane got no new stretch, so it never left it and the switch waited for ever; idle robots were kept from going home or to a charger | Jobs under way finish on their lanes, a job that has not started is handed back, new ones wait, idle robots go home or to their charger, then the new lanes take effect. Gate 3 also counts the later legs of a job |
| The first job after a switch | Could be planned on the old lanes: the FMS read the new ones up to a second later | Planned on the new ones from the moment the switch is recorded |
| An AMR's Nav2 after a switch | Kept planning on the lanes it was started with | Stopped once the robot is free, when its lanes changed; its next job starts it with the new ones |
| A lane closed for maintenance on the way of a loaded robot | It drove up to it before it looked for a way round | It turns off as soon as the closure is ahead of what it is granted; one already in the lane drives out |

Checked outside Isaac: the ramp with the node's own rule on the real Nav2 controller; Gazebo at the deck's speeds with one AGV lane and one AMR lane
moved while both types drove: in use after 280 s of simulation, when AGV_01 had passed; then two pallets and two cartons shipped, everyone home, no
fault; AMRs at most 0.29 m from their lanes. The trolley AMR only on the controller (its run is in the next entry). The turn-off before a closed lane only in unit tests.
Kit load test 0 failures. Not run in Isaac itself.

Not done, and why: moving files into the deck's folder layout (RB.10, RB.12) changes no behaviour and waits for the Isaac run, or a fault there
would be harder to trace; fleet sizing (RB.13) comes after validation and needs the owner's approach.

## The trolley AMR's full loop at slide 16's motion; calling a trolley from the window (owner, 2026-12-23)
Owner: "run the trolley AMR in a full Gazebo test too", then "continue working on the remaining items once the trolley run finishes".

The first run found a fault: AMR_03 stood still with its trolley 2.1 m before the buffer (Nav2 error 105). Cause: the entry above doubled MPPI's lane
keeping (PathAlign 14 to 28). Near the end of a path that could weigh more than the metres still to go, so standing still was the cheapest choice.
The carton AMRs use the same setting. Doubling the pull along the path (PathFollow) as well did not cure it and made corners twice as wide.
A second run, with a breakdown, found two more: AMR_03 stood still sideways while it turned out of dock D5 (the second try got it going), and it was
sent back to the sorter for a trolley it had already delivered.

| From rest about 2 m before the goal, real controller | Before | Now |
|---|---|---|
| Stuck with error 105 / took 10 s or more, of 6 starts | 1 / 1 | 0 / 0 |
| Off the path at a rounded corner, carton / trolley | 0.14 / 0.12 m | 0.15 to 0.20 / 0.16 m |
| Out of dock D5 and 12 m on, six starting headings | 22.9 to 25.7 s | 19.0 to 21.3 s |

| Area | Before | Now |
|---|---|---|
| Lane keeping (`nav2.yaml`, PathAlign) | Weight 28, on until 0.5 m before the goal | Weight 14 again, off for the last 2.5 m, where the goal itself pulls. `vx_std` 0.4 stays: it gives the slide's speeds |
| A load on a vehicle that broke down (`_auto`) | Counted as free: a trolley or a replenishment pallet was queued a second time and fetched again after its delivery | Counts as taken as long as a vehicle carries it |
| A loaded robot whose destination is out of service | Stopped to plan the same way again, about once a minute | Drives up to it and waits there until it is back in service |
| A stall on the fixed lanes (`fleet_worker.follow`) | The robot stood until the operator came | One more try from where it stands, then the operator (arch slide 32: bounded retry) |
| Calling a trolley | Only `ledger_cli.py`; AMR_03 stood still in every normal run | **Orders & inventory > Transport requests > Send a trolley**, with the open retail orders |
| Inventory sheet with problem rows | Only reported when checked | Blocks Initialize and names the first row (arch slides 88, 107); no sheet chosen: nothing changes |
| `ACCEPTANCE_MATRIX.md` | Called built things not built (taking a vehicle out of service, cancellation results) | Corrected |

| Slide 16, trolley AMR in Gazebo | Slide | Measured |
|---|---|---|
| Empty / with the trolley | 1.2 / 1.0 m/s | 1.21 / 1.01 m/s |
| Acceleration | 0.3 m/s² | 0.31 |
| Distance from its lanes over 752 m | - | median 0.03, most 0.39 m |

Checked outside Isaac, Gazebo at the slide's speeds: sorter, buffer, dock D5, the empty trolley back, two cartons and a pallet shipped, everyone home
(927 s of simulation). The same again with AMR_03 stopped with its trolley and sent on, and D5 out of service while the trolley was on its way there
(909 s): each trolley fetched once, no stall, never less than 3.9 m between two robots, AMRs at most 0.41 m from their lanes. The wait at a
destination out of service without planning again: see the next entry. Kit load test 0 failures. Not run in Isaac itself.
Not done: a payload weight check (TR-03), as neither deck gives weights.

## Results of a run in the window, station phases, a second try at a dock (owner, 2026-12-23)
Owner: "run the closed dock fix in Gazebo too", then "continue with the remaining items once the dock run finishes".

The closed dock: D5 went out of service 6 s after AMR_03 left for it with a trolley, for 95 s. The robot stopped once, stood 10.6 m from the dock for
61 s without planning again, and went on 0.7 s after D5 was back (619 s, no fault).

| Area | Before | Now |
|---|---|---|
| **Run & results > Results of this run** (`run_results.py`, `results_view.py`) | Nothing in the window measured a run | Per robot: metres, top speed empty and loaded and acceleration beside slide 16's values, share of the time with a job; deliveries, how many an hour, average and P95 time (V8 slides 16, 139, 233). One photo shows whether Isaac reaches the slide |
| **Stations > What the stations do** (`station_phase.py`) | Only empty, reserved or occupied | The operation of arch slide 98 (idle, awaiting docking, transferring, processing, ready for pickup, blocked, unresolved), for how long, and who or why |
| A missed docking of an AMR (more than 0.25 m or 20 degrees off) | The robot stood until the operator came | One more try, then the operator (arch slide 32: bounded retry, then inspection): it turns to the dock, drives across and turns back. On the real controller this worked from 6 of 6 places up to 0.4 m off, the last metre driven again only from 2 of 6: beside its dock and facing the right way, Nav2's MPPI stands still for good |

A top speed is an average over 3 s and an acceleration over 2 s of simulation; a robot that was put somewhere else, or Isaac's Stop, does not count.
A trip counts from the job to the accepted delivery.

Checked outside Isaac, Gazebo at the slide's speeds: a carton AMR and the trolley AMR, each with its load, pushed 0.4 m sideways as they docked. Both
stood, took their second try and were in their docks about 5 s later; a carton, a pallet and the trolley loop done, everyone home, no fault (849 s).
Two runs before it failed and led to this second try: 0.2 m of path was too short, and the last metre again did not help a sideways miss. The
panel's values for three recorded runs are within 0.01 m/s of a separate measurement. Kit load test 0 failures. The panels have not been seen in
Isaac. Not done: a payload weight check (no weights in either deck), the file moves and the fleet sizing (both after an Isaac run).

## An AGV and an AMR drive together; first drives of the rebuild in Isaac (owner, 2026-12-30)
Owner, with a photo of the run: "why is agv not moving? the run should be such that one agv and one amr are mocing together".

| Area | Before | Now |
|---|---|---|
| Pallets for the AGVs (`_agv_wants_work`) | Two asked for once per run, and only when there was no work at all: one carton order from the shop left both AGVs parked | One when a run starts, and another whenever cartons move and no AGV has a pallet. A customer's bulk order counts. `demoReplenish` 0 turns it off |
| The pallet delivered before | Stayed at the Stingray place, and the next one was set down into it | Goes when the next one arrives |

Gazebo at the slide's speeds, two carton orders: an AGV and an AMR moving at the same time for 92% of the 596 s in which cartons were open; two
cartons and two pallets delivered, everyone home, no fault.

Open: in Isaac AMR_01 stopped for safety 0.68 m off its path as it left SHIPPING_IN for home. Likely cause, not proven: parked Nova Carters slide in
Isaac with a zero command (dry runs of 2026-12-16 and 17, up to 5.7 m, never solved). With that slide imitated here (0.05 m/s) AMR_01 left its own starting
place and could not begin its route. Solved in the next entry.

## AMRs no longer slide: the floor the robots stand on (owner, 2026-12-30)
The slide of the dry runs of 2026-12-16 and 17 is found. NVIDIA's own PhysX (`ovphysx`) with NVIDIA's own Nova Carter shows it on a Mac, without
Isaac and without any of our code. The cause is the floor's collision shape: one mesh of 229 x 154 m. On it the contacts under the Carter's thin wheels
jump about and push the robot. The forklifts have spheres as wheels and stand still on either floor, which is why only AMRs slid.

| Nova Carter, zero or given wheel speeds | Floor mesh (before) | Plane (now) |
|---|---|---|
| Standing 18 s at 60 / 120 steps a second | Turns 40 / 147 degrees, slides up to 0.72 m | Turns 0.4 degrees (60 steps) |
| Standing 58 s, headings 37 and 90 degrees | Turns 97 degrees; slides 0.49 m backwards | Turns at most 0.7 degrees, rolls 0.07 m |
| Driving 10.5 m straight | Up to 2.71 m aside | At most 0.21 m aside |

| Area | Before | Now |
|---|---|---|
| `config/fleet_vehicles.usda` | The vehicles stood on the mesh `/World/Refrence_plane` | They stand on `/World/Fleet/Floor`, an unseen plane at the same height; the mesh is only looked at. `Final_Assembly.usd` is unchanged |

Tried without effect: the second physics scene in the file, solver iterations, joint friction and armature, sleep thresholds (Isaac writes a wheel
command every step, which keeps the robot awake). What is left on the plane, 0.07 m a minute, is the wheels turning very slowly at zero command.
Not proven: that this is what took AMR_01 off its path at SHIPPING_IN; it fits, and the Isaac run has to show it. `ovphysx` runs on the CPU, Isaac may use
the GPU.

## Start keeps one AMR and one AGV at work, the AGV from ASRS to outbound (owner, 2026-12-30)
Owner, with a photo ("No order is waiting. Place one in the shop"): "the amr doesn't run when the agv runs, and vice versa. when run is pressed, at one
time, one amr and one agv should be executing tasks, and the agv path should be from asrs to the outbound area right?"

| Area | Before | Now |
|---|---|---|
| Work for the AMRs | Only customers' orders; without one they stood | When no carton is left to move, the shop places a demo order for one (`_keep_busy`) |
| Work for the AGVs | Since this morning a replenishment, ASRS to the Stingray (179 m), and only at the start or while cartons moved | A demo bulk order: ASRS to the outbound place, 328 m along the blue lines (C2, J2, C1, J1, J3, C4). Replenishments only when asked for |
| Whose orders | The FMS asked the ledger for pallets | The shop's: `POST /simulation/demo-orders`, one unit of the best stocked product for its customer "Warehouse demo". Customers' orders count, so with enough of them none is added |
| Setting | `demoRetail`, `demoBulk`, `demoReplenish` | `/exts/warehouse.fms/keepBusy` (1); 0: only customers' orders |
| A shop not restarted after the pull | - | The Overview says to restart its backend |

Gazebo at the slide's speeds, started with an empty shop, demo orders for the first 900 s: never more than one AMR and one AGV with a task, both at once for
93% of that time; three cartons and two pallets delivered, everyone home, no fault. The AGV drove 340 m with its pallet, from ASRS along the blue lines
to the outbound place. Orders came from the scenario shop there; the real shop's call is tested with the ledger. Not yet run in Isaac.
