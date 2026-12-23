# Phase 1 acceptance matrix: where the extension stands

Source: architecture deck (baseline v1.0, frozen 8 Nov 2026): wireframes slides 74–87, integrated acceptance slide 88, scenario
matrix slide 89, FMS acceptance slide 120, Vehicles acceptance slide 121. Status as of 17 Dec 2026.

**Built** means the logic exists and has automated tests (Mac, no Kit). **Partly built** means a named piece is missing.
**Not built** means it is planned, not done. No row has Isaac evidence yet. Phase 1 acceptance needs the evidence column filled from
dry runs on the agreed hardware (`docs/WINDOWS_TEST.md`). Numeric tolerances and workload targets are still commissioning inputs
(deck note on slide 89).

## Operator workspace (wireframes S00, R01–R08)

| Screen | What the extension does | Code | Tests |
|---|---|---|---|
| Shell | Top tabs Setup · Orders & inventory · Fleet · Stations · Run & results. The Setup side navigation has MAIN WAREHOUSE: Overview, Assets & points, Inventory sources, Routes, Traffic profiles, Configurations, with "Saved setup NN / Reload restores setup" below it. Each Routes screen has a status line in the wireframe's wording | `warehouse.simulator/.../window.py` (`setup_shell`, `embedded_page`) | window smoke test (local) |
| S00 Overview | Chips: setup restored, active graph, vehicle count. Vehicle / role / live state table (for example `Moving · J5`, `Charging`, `Waiting for AGV_02 at J5`). Open Routes. A box says in plain words what is going on and what to press, above the four steps shop, scene, lanes, running; **Start simulation** does whatever is open. **Test** per robot type: one robot drives its journey empty, orders on hold | `window.overview_page`, `run_control.guide`, FMS `test_robot`, `warehouse.fms/.../fleet_status.py`, FMS `vehicle_states` | `test_fleet_status.py`, `test_robot_drives.py`, `test_run_control.py` |
| R01 Routes | Library of named routes: direction, and status (`Active · r12`, `New in draft`, `Changed in draft`, `Deleted in draft`). New route, Import, Export, Modify, Duplicate, Delete. Delete is refused while a vehicle occupies, holds or is planned through the route's lanes or resource, or while a scene mission uses it. Routes can also be created from the scene missions | `route_workspace.py`, `routes_view.library`, FMS `area_users` | `test_route_workspace.py`, `test_route_activation.py` |
| R02A Endpoints | FROM and TO access points: the port node at the docking pose, its system and role, and its separate load placement | `route_workspace.new_route`, `routes_view.endpoints` | `test_route_workspace.py` |
| R02B Holding point | Places `H01…` before the nearest junction. Refused inside a controlled zone. The loaded footprint is checked in validation | `place_holding`, `routes_view.holding` | same |
| R02 Geometry | The lanes on the map of the floor, edited with the mouse: drag points, add bends, draw source → H01 → J01, one-way or two-way, delete, undo. Works on the existing AGV lanes too (**Edit AGV lanes**). Guides in the scene (session layer, non-colliding, not in the Nav2 map): green one-way, blue two-way, amber areas (slide 20) | `route_workspace` (`move_point`, `draw_lane`, `pick`), `route_schematic.View`, `routes_view.geometry` | `test_route_workspace.py`, `test_route_schematic.py`, `test_window_smoke.py` |
| R03 Rules | Vehicle and load profile, one-way or two-way, maximum loaded speed, conflict resource. Any change makes a new candidate, and the old validation no longer counts | `set_rules`, `route_network._check_route` | `test_route_network.py` |
| R04 / R04B | The failed check is located (for example `Loaded turn at H01: required radius 2.0 m, available 1.2 m`) and circled on the map. Fix in editor opens the map at that place. The checks include the guided AGV's own planner on every loaded and empty trip. Every edit makes a new candidate; Revalidate reruns every check | `route_network.available_radius`, `move_node`, `route_schematic.py` | `test_route_network.py`, `test_route_schematic.py` |
| R05 Passed | The five check groups, each bound to the candidate's hash (route, profile, map and scene together). Save is blocked unless all pass | `route_workspace.check_groups`, `route_editor.controls` | `test_route_workspace.py`, `test_route_editor.py` |
| R06 Saved | Saving is separate from activation. Saved rN and Configuration NN are shown next to the active rM: existing traffic continues | ledger `save_route`, `validate_route` | `test_ledger.py`, `test_handoff.py` |
| R07 Waiting | The FMS finds the affected areas (changed lanes and resources) (a lane that only changes who may use it concerns only those vehicle types). New jobs, and jobs that have not started, wait for the new lanes; jobs under way finish on theirs, and idle vehicles drive home or to their charger, which clears the lanes. It waits for 1 full footprint clear, 2 reservation released, 3 state reconciled (no job planned through the area on this leg or a later one, and the ledger's reconciliation passes). **Use these lanes** does R04–R08 with one press and starts the simulation first when it does not run, because gate 1 needs live vehicle positions. Refresh only reads. Cancel keeps the saved revision. No timer releases anything | `route_activation.py`, FMS `request_activation` / `_poll_activation`, `_assign` | `test_route_activation.py`, `test_fleet_traffic.py` |
| R08 Active | The ledger switches the graph only with all three gates passed. The switch is recorded as an event with the gates and areas, and the current saved setup now restores the new revision. Running jobs keep their paths. Guided route test: each idle, ready vehicle of the profile drives the route empty, and each outcome is kept with the revision | ledger `activate_route`, `route_event(s)`, FMS `guided_test` | `test_ledger.py`, `test_route_activation.py` |
| Journeys (slide 87) | Retail/bulk, replenishment, trolley and cancellation/return are run by the WMS ledger and FMS (below). Their dedicated screens reuse this shell: Orders & inventory (WMS page), Fleet (FMS / Vehicles / Commissioning), Stations, Run & results | `window.py` | — |

## Integrated acceptance (slide 88)

| # | Target | Status | Where | Evidence still needed |
|---|---|---|---|---|
| 01 | Inventory and scene agree; invalid references block initialization | Partly built: the ports, systems and templates the scene binds are checked (Setup chips, run preflight). A chosen inventory sheet with problem rows blocks Initialize, with the first row named. The sheet has no access points, so those are only checked in the scene | `setup_view.chips`, `run_control.sheet_problem`, `client.validate_inventory_file` | Isaac Initialize with a bad sheet |
| 02 | Source-only creation, one identified load | Built | ledger `slot_spawn`, `load_spawn.py` | dry run trace |
| 03 | Same load to the end; inventory changes once | Built | ledger `slot_departure` / `slot_placement`, `load_carry.py` | dry run trace |
| 04 | No over-reservation; retries create nothing twice | Built: shop checkout, retry-safe accept and commit, a mission claimed once | storefront `test_orders.py`, ledger `concurrent_claims…`, `two_connections…` | — |
| 05 | Reload restores live state; reset erases nothing silently | Built: ledger survives a restart, stale epochs are fenced, saved setups restore the graph | `test_ledger.py` (`survives_a_restart`, `runs_fence_stale_epochs…`), `save_configuration` | Isaac reload mid-run |
| 06 | Customer status accurate; ready only when every load is at shipping | Built | ledger `progress`, storefront feed | dry run |
| 07 | Recovery and cancellation | Built: cancel cutoffs, Stingray returns, quarantine, replenishment abort. Faults keep load ownership (interlock) | `test_ledger.py`, storefront `test_orders.py` | Isaac fault injection |
| 08 | Fleet qualification, all four journeys with five vehicles | Not proven: Mac fleet runs pass (e2e-29 to e2e-31); Isaac runs are still faulting | `tools/e2e` (local) | W1.7 level 5 / W2 acceptance run |

## Scenario matrix (slide 89)

| Scenario | Status |
|---|---|
| Four normal journeys | Built; Mac runs deliver every load; Isaac pending |
| Five-vehicle concurrency | Built: capacity-one grants, junction zones, turn order, step-aside, hand-back. Mac runs show no conflicting grant |
| Checkout retry / shortage | Built (shop) |
| Cancellation at each eligible stage | Built (ledger and shop tests) |
| Trolley / dispatch race | Built: trolley all-or-none, one committed decision |
| Restock / inspection hold | Built: receipt adds once, quarantine is not orderable |
| Abort / acceptance race | Built: replenishment abort versus acceptance |
| Fault / full buffer / reload | Partly built: interlock keeps ownership and stale epochs are rejected. A full destination buffer waits on its slot reservation. Reload mid-run is not yet tested in Isaac |

## FMS acceptance (slide 120)

| # | Target | Status |
|---|---|---|
| 01 | Assignment and energy | Built: dispatch-ready and role checks, one active transport per vehicle; a job starts only if the battery covers it, the way to a charger and a reserve |
| 02 | Traffic and docking | Built: no conflicting zone grants, new jobs wait during activation. Docking alignment and transfer are confirmed separately (arrival check, then ledger) |
| 03 | Load and resource consistency | Built: an effects table stops duplicate pickup or delivery. A zone is released only when the full footprint leaves it |
| 04 | Charging and availability | Built: reserve, dock, connect, charge, disconnect, depart (`operations/charging.py`); no connection means no charging. Seven bays in the slide, five positions here |
| 05 | Fault and cancellation | Partly built: blocked routes (replan, step-aside, hand-back), interlock, inspection and going on with the load, and cancellation are handled. In Gazebo: a vehicle stopped with its load (AGV, trolley AMR), a destination out of service while a load is on its way, an AMR's Nav2 killed while it drives. A docking failure is not yet injected |
| 06 | Restart and stale events | Built: epoch fencing, obsolete commands rejected, a duplicate transfer event changes nothing |
| 07 | Scenario comparison across rule profiles | Not built: one profile today (Setup > Traffic profiles shows it). Editable profiles and toggles are W1.17; replay comparison comes after |
| 08 | Implementation and calibration | In progress: these wireframes are now built; controller limits are partly calibrated (forklift RPP, Carter MPPI) |

## Vehicles acceptance (slide 121)

| Test | Status |
|---|---|
| Empty and loaded motion | Built: loaded radius per vehicle and permitted lanes for AMRs; forklifts plan freely (Smac Hybrid, 2.0 m turning radius) |
| Obstacles and restricted zones | Built, tested in Gazebo, not in Isaac: no ungranted zone entry (interlock); a vehicle stops for objects and other vehicles, waits with the reason shown and goes on by itself (`forklift_nav2/obstacles.py`, ray casts in place of the disabled lidar) |
| Dock, transfer and depart | Built: arrival, then ledger confirmation, the same load ID; zone released after full clearance |
| Localization, communications and restart | Partly built: controlled hold on interlock, stale epochs fenced. Localization and communication loss are not simulated |
| Retries and competing controllers | Built: one worker and scoped controls per vehicle; ledger effects make a repeated pickup or delivery change nothing |
| Commissioning and reset | Partly built: commissioning writes only the session layer; run Reset exists. That a reset restores matching pose, controller and load state needs Isaac evidence |

## Technical reference (slides 93–108)
Status from reading the code and its tests on 2026-12-17; nothing here has been run in Isaac yet. The deck names the WMS as the
inventory authority. In this repo the shop holds sellable stock and orders, and the warehouse ledger (`warehouse.wms`) holds warehouse
stock, slots, loads and transports (owner, 2026-12-11).

### Storefront API and checkout (slides 93–95)
| Requirement | Status | Where / what is missing |
|---|---|---|
| Catalog and sellable quantities | Built | shop products and stock; ledger bays for warehouse stock |
| Checkout validates SKU, quantity, stock; one order per checkout | Built | `services/orders.py` `create_orders`: products locked, all lines reserved in one transaction or none |
| Retry without duplicates: same request, same result; changed contents, conflict | Built | the payment `ref` is the checkout ID; a request fingerprint returns the same orders or 409 |
| `checkout_id` named field | Built | `POST /checkouts` (`services/checkouts.py`, `test_checkouts.py`); on the shop's own pages the payment `ref` plays this role |
| `schema_version`; `run_id` / `catalog_revision` rejection of stale runs or catalogs | Built | `GET /session` gives both, `POST /checkouts` refuses `STALE_RUN` and `STALE_CATALOG`; the shop's own pages re-check prices against the paid total |
| Shortage without partial reservation | Built | 409 names the first product short; nothing is taken |
| Accepted / Reserved / Queued shown separately | Partly built | `commitment` (open, committed, cancelling, cancelled) plus `step`; no separate Reserved state |
| Reload / lost response: look up before resubmitting | Built | the order is stored with its payment; a resubmit returns it |
| Paused or unavailable: queue while healthy, reject while recovering; stale status shown | Partly built | `POST /checkouts` accepts while paused and answers 503 `RECOVERY_HOLD` while recovering; the site's stale display is not checked |
| Tracking with a state revision; cancellation progress shown apart | Built | `GET /orders/{id}` with `revision`, `GET /cancellations/{id}`; the shop's own pages show cancelling as its own state |
| API handlers separate from fulfilment logic | Built | thin order API `/simulation` (`order_api.py`) |

### FMS interfaces, completion and stations (slides 96–99)
| Requirement | Status | Where / what is missing |
|---|---|---|
| WMS → FMS transport requests and cancellation | Built | ledger transports, `auto_dispatch.py` |
| Approved alternate destination | Not built | |
| Vehicles: pose, progress, faults; navigate, hold, cancel | Built | `fleet_worker.py`, `fleet_status.py` |
| Stations: capacity grants, occupancy, transfer results | Built | ledger slots (`slot_reserve` / `slot_spawn` / `slot_departure` / `slot_placement`) |
| Charging requests and confirmed connection | Built | `operations/charging.py`, `test_charging.py` |
| Simulator → FMS: validated route revision, scene and load state, battery | Built | route activation gates, `load_carry.py`, `battery.py` |
| Operator view: mission progress, vehicle and load IDs, held zones, blocking reason | Built | Setup → Overview and Fleet → Dispatch & traffic |
| Operator requests: retry, replan, cancel | Built | FMS console |
| Operator requests: resume; remove a vehicle from service | Built | run control; Fleet > Dispatch & traffic (`take_out`, `bring_back` after inspection, `test_console_queue.py`) |
| Navigate, dock, transfer, depart each confirmed before the next step | Partly built | separate job states and approach / placement markers; dock settle time and tolerances not measured in Isaac |
| Docking failure: bounded retries | Built | a refused path: three attempts, growing wait (`fleet_operations.py`); a stall or a missed docking of an AMR: one more try, then the operator (`fleet_worker.follow`) |
| Station readiness Ready / Disabled / Faulted / Recovery hold | Partly built | out of service with its reason, by the operator (`slot_block`); no recovery hold as a named state |
| Slot occupancy Empty / Occupied / Unknown; Unknown blocks reuse | Built | ledger `reconcile_slot` |
| Station operation phases with elapsed time and blocking reason | Built | Stations > What the stations do (`station_phase.py`) |
| Never clear occupancy or a reservation on a timer, a disconnect or a reload | Built | TR-21; ledger survives a restart |
| Station profiles: Inbound / ASRS / AutoStore sources, packing timer, staging, shipping | Built | `auto_dispatch.py` (`PACK_SECONDS`, `DISPATCH_SECONDS`) |
| Stingray return decanting | Partly built | ledger returns and quarantine; not driven in the scene |

### Traffic, sources, reservations, docking (slides 100–103)
| Requirement | Status | Where / what is missing |
|---|---|---|
| Claim versus allocation: only an active grant permits entry | Built | `fleet_traffic.py` whole-path grants |
| Exclusive passage plus exit space; one resource both ways | Built | capacity-one cells and junction zones |
| Queue fairness: bounded aging, FIFO ties | Built | `fleet_scheduler.py` |
| Deadlock: circular wait detected, recovery keeps occupied resources | Built | no grant that would leave somebody unable to finish and drive home (`stretches.py`); wait-for graph over circles of any length (`wait_graph.py`): an unloaded vehicle hands its job back and steps aside, otherwise the operator is told; nothing occupied is released |
| Confirmed release; a timeout never proves clearance | Built | TR-21 |
| Loads appear only at approved sources; destinations stay empty until delivery | Built | `portRole` / `allowsNewLoad`, `load_spawn.py`; new pallets take turns between ASRS conveyors 05 and 11 |
| Retries reuse request and load IDs; an occupied source waits | Built | ledger `slot_spawn`, `auto_dispatch.py` |
| Destination capacity before collection; docking areas acquired as execution advances | Built | ledger `slot_reserve`, FMS grants |
| Approach, dock, load and departure poses kept distinct | Partly built | approach pose and placement marker are separate; no departure pose |
| Transfer confirmed once with the correct load ID | Built | ledger slot actions are idempotent per load |

### Cancellation, returns, bulk abort (slides 104–106)
| Requirement | Status | Where / what is missing |
|---|---|---|
| Cancel allowed until a carton enters a trolley or anything dispatches | Built | shop `cancel`, ledger commit at pickup; refused with 409 |
| Named result for a cancel after the cutoff | Built | API v1.0 answers 409 with `CANCELLATION_CUTOFF`, the name on slide 64; slide 104 calls it `CANCELLATION_CUTOFF_REACHED` |
| A cancelled load in transit recovers through the return flow | Partly built | ledger discards the load and restocks; the physical return trip is not driven |
| Returns: separate slot roles, non-orderable status, quarantine | Partly built | ledger returns and `items.quarantined`; no return slot roles in the scene |
| Requested → RecoveryInProgress → Completed | Built | `GET /cancellations/{id}`: RETURNING, COMPLETED or REJECTED with the reason (the names of slide 63) |
| Replenishment abort before collection | Built | ledger `abort_transport` |
| Pallet carried by an AGV: redirect to compatible receiving capacity | Not built | |

### Transportation rules TR-01–TR-24 (slides 107–108)
| Rule | Status | Note |
|---|---|---|
| TR-01 Validated configuration | Built | route validation gates activation; a sheet with problem rows blocks Initialize |
| TR-02 Direction, TR-06 Entry permission, TR-07 Zone capacity, TR-08 Exit space, TR-09 Two-way access | Built | `fleet_traffic.py`, `route_network.py` |
| TR-03 Compatibility | Partly built | role per mission and lane, and a permitted route on the vehicle's own lanes before assignment. No payload weight check: neither deck gives weights |
| TR-04 Closures | Built | `disruptions.py`, `test_disruptions.py`: junction, station or lane; clear before closed, reopened only after the operator's check |
| TR-05 Movement limits | Partly built | role speed caps; a route's maximum loaded speed holds on the loaded leg (`route_network.loaded_speed`) |
| TR-10 Separation | Built | a vehicle follows another one stretch by stretch and never overtakes; the distance is the grant's margin around both |
| TR-11 Active grants, TR-12 Fair queues, TR-13 Holding positions, TR-14 Full clearance, TR-17 Receiving capacity, TR-18 Transfer evidence, TR-21 Uncertain state | Built | FMS and ledger |
| TR-15 Mixed fleet | Built | one traffic authority; AMRs on permitted lanes, forklifts plan freely inside their grants |
| TR-16 Obstacles | Partly built | AGVs stop and wait; AMRs also go round inside their own lanes with a new grant. Nav2's Collision Monitor is the AMRs' extra stop layer. Missing: an approved alternative route for a lasting obstacle (RB.9) |
| TR-19 Load ownership | Partly built | kept through faults and retries; a carried load is not continued after a restart (L.2, L.3) |
| TR-20 Energy | Built | job + way to a charger + reserve; charger reserved before the trip (`test_battery.py`, `test_charging.py`) |
| TR-22 Reversing | Built | reversing allowed per vehicle (owner, 2026-12-11) |
| TR-23 Pause and restart | Partly built | ledger survives; FMS queue and grants are not durable |
| TR-24 Decision history | Built | ledger journey and route events; every assignment, grant, wait, stop, release, hand-back and deadlock as `fms_…` in the load's journey |
