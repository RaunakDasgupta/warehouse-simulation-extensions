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
| S00 Overview | Chips: setup restored, active graph, vehicle count. Vehicle / role / live state table (for example `Moving · J5`, `Charging`, `Waiting for AGV_02 at J5`). Open Routes | `window.overview_page`, `warehouse.fms/.../fleet_status.py`, FMS `vehicle_states` | `test_fleet_status.py` |
| R01 Routes | Library of named routes: direction, and status (`Active · r12`, `New in draft`, `Changed in draft`, `Deleted in draft`). New route, Import, Export, Modify, Duplicate, Delete. Delete is refused while a vehicle occupies, holds or is planned through the route's lanes or resource, or while a scene mission uses it. Routes can also be created from the scene missions | `route_workspace.py`, `routes_view.library`, FMS `area_users` | `test_route_workspace.py`, `test_route_activation.py` |
| R02A Endpoints | FROM and TO access points: the port node at the docking pose, its system and role, and its separate load placement | `route_workspace.new_route`, `routes_view.endpoints` | `test_route_workspace.py` |
| R02B Holding point | Places `H01…` before the nearest junction. Refused inside a controlled zone. The loaded footprint is checked in validation | `place_holding`, `routes_view.holding` | same |
| R02 Geometry | The route's own lanes (source → H01 → J01), joined to the existing trunk. Guide curves go in the session layer: non-colliding, not in the Nav2 map | `add_lane`, `routes_view.draw_guides` | same |
| R03 Rules | Vehicle and load profile, one-way or two-way, maximum loaded speed, conflict resource. Any change makes a new candidate, and the old validation no longer counts | `set_rules`, `route_network._check_route` | `test_route_network.py` |
| R04 / R04B | The failed check is located (for example `Loaded turn at H01: required radius 2.0 m, available 1.2 m`) and circled on the schematic. Fix in editor moves the node, which makes a new candidate; Revalidate reruns every check | `route_network.available_radius`, `move_node`, `route_schematic.py` | `test_route_network.py`, `test_route_schematic.py` |
| R05 Passed | The five check groups, each bound to the candidate's hash (route, profile, map and scene together). Save is blocked unless all pass | `route_workspace.check_groups`, `route_editor.controls` | `test_route_workspace.py`, `test_route_editor.py` |
| R06 Saved | Saving is separate from activation. Saved rN and Configuration NN are shown next to the active rM: existing traffic continues | ledger `save_route`, `validate_route` | `test_ledger.py`, `test_handoff.py` |
| R07 Waiting | The FMS finds the affected areas (changed lanes and resources) and holds new grants into them. A vehicle already inside may leave. It waits for 1 full footprint clear, 2 reservation released, 3 state reconciled (no job planned through the area, and the ledger's reconciliation passes). Refresh only reads. Cancel keeps the saved revision. No timer releases anything | `route_activation.py`, FMS `request_activation` / `_poll_activation`, `FleetTraffic.held` | `test_route_activation.py`, `test_fleet_traffic.py` |
| R08 Active | The ledger switches the graph only with all three gates passed. The switch is recorded as an event with the gates and areas, and the current saved setup now restores the new revision. Running jobs keep their paths. Guided route test: each idle, ready vehicle of the profile drives the route empty, and each outcome is kept with the revision | ledger `activate_route`, `route_event(s)`, FMS `guided_test` | `test_ledger.py`, `test_route_activation.py` |
| Journeys (slide 87) | Retail/bulk, replenishment, trolley and cancellation/return are run by the WMS ledger and FMS (below). Their dedicated screens reuse this shell: Orders & inventory (WMS page), Fleet (FMS / Vehicles / Commissioning), Stations, Run & results | `window.py` | — |

## Integrated acceptance (slide 88)

| # | Target | Status | Where | Evidence still needed |
|---|---|---|---|---|
| 01 | Inventory and scene agree; invalid references block initialization | Partly built: the ports, systems and templates the scene binds are checked (Setup chips, run preflight). The sheet check runs in the shop (`client.check_inventory`). A sheet that names an access point missing from the scene does not yet block Initialize Run | `setup_view.chips`, `run_control`, WMS sheet check | Isaac Initialize with a bad sheet |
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
| 01 | Assignment and energy | Built: dispatch-ready and role checks, one active transport per vehicle, battery threshold keeps work queued |
| 02 | Traffic and docking | Built: no conflicting zone grants, held areas during activation. Docking alignment and transfer are confirmed separately (arrival check, then ledger) |
| 03 | Load and resource consistency | Built: an effects table stops duplicate pickup or delivery. A zone is released only when the full footprint leaves it |
| 04 | Charging and availability | Partly built: one vehicle per dock, charge after arrival, return at the leave level. Charging confirmation is simulated by the battery model |
| 05 | Fault and cancellation | Partly built: blocked routes (replan, step-aside, hand-back), interlock and cancellation are handled. Lost feedback, docking failure and destination failure are not yet injected in a test run |
| 06 | Restart and stale events | Built: epoch fencing, obsolete commands rejected, a duplicate transfer event changes nothing |
| 07 | Scenario comparison across rule profiles | Not built: one profile today (Setup > Traffic profiles shows it). Editable profiles and toggles are W1.17; replay comparison comes after |
| 08 | Implementation and calibration | In progress: these wireframes are now built; controller limits are partly calibrated (forklift RPP, Carter MPPI) |

## Vehicles acceptance (slide 121)

| Test | Status |
|---|---|
| Empty and loaded motion | Built: loaded radius per vehicle and permitted lanes for AMRs; forklifts plan freely (Smac Hybrid, 2.0 m turning radius) |
| Obstacles and restricted zones | Partly built: no ungranted zone entry (interlock). Obstacle reaction is not built: no obstacle layer, and lidar is disabled on 6.0.1 (W2.2, needs the owner's go-ahead) |
| Dock, transfer and depart | Built: arrival, then ledger confirmation, the same load ID; zone released after full clearance |
| Localization, communications and restart | Partly built: controlled hold on interlock, stale epochs fenced. Localization and communication loss are not simulated |
| Retries and competing controllers | Built: one worker and scoped controls per vehicle; ledger effects make a repeated pickup or delivery change nothing |
| Commissioning and reset | Partly built: commissioning writes only the session layer; run Reset exists. That a reset restores matching pose, controller and load state needs Isaac evidence |
