# Warehouse Simulator: end-to-end flow and success criteria

Status date: 2026-12-10. Delivery target (timeline deck): 2026-12-24.
Sources: `Warehouse_Simulator_Architecture_and_Runtime.pptx` (cited as "slide N"), `Phase1_Warehouse_Simulator_Scope 1.xlsx`
(cited as "S01–S11"), `Phase1_Scope_Status_Linear_Flow.pptx`, `extensions/warehouse.simulator/HANDOVER.md`, and the code in this repository.

---

## 1. Problem statement

Build a simulated warehouse in NVIDIA Isaac Sim where **five vehicles** move **identified loads** between **stations** to fulfil
**real storefront orders**, under one fleet authority, with inventory, load identity and station capacity always consistent,
including through cancellation, faults and restarts (slides 3, 14, 15).

| Vehicle | Count | IDs | Role token | What it carries | How it moves (design) |
|---|---|---|---|---|---|
| Forklift AGV | 2 | `AGV_01`, `AGV_02` | `pallet` | Full pallets | **Validated guided routes**, closed-loop wheel/steer control, no reverse unless validated, loaded turning limits (slides 34, 40, 58) |
| Carton AMR (Nova Carter) | 2 | `AMR_01`, `AMR_02` | `carton` | Retail cartons on its platform | **Nav2** inside FMS-granted corridors, local obstacle avoidance (slides 34, 57) |
| Trolley AMR (Nova Carter) | 1 | `AMR_03` | `trolley` | A prepared loaded trolley | **Nav2**, trolley footprint and clearance (slides 9, 34) |

Out of scope for Phase 1: OEM connectors, detailed handling physics, payments, partial cancellation, post-dispatch returns,
Unbox carton-to-trolley sorting (slides 3, 125).

### The seven missions (transport legs)

| Mission | Role | Source port → destination port | Journey | Slide |
|---|---|---|---|---|
| `RetailToPacking` | carton | `AUTOSTORE_OUT` → `PACKING_IN` | Retail leg 1 | 6, 43 |
| `RetailToShipping` | carton | `PACKING_OUT` → `SHIPPING_IN` | Retail leg 2 (any carton AMR, same carton ID) | 6, 43 |
| `BulkToOutbound` | pallet | `ASRS_OUT` → `OUTBOUND_PALLET` | Bulk, one pallet per mission | 7 |
| `InboundToStingray` | pallet | `INBOUND_OUT` → `STINGRAY_IN` | Replenishment (new stock) | 8 |
| `AsrsToStingray` | pallet | `ASRS_OUT` → `STINGRAY_IN` | Replenishment (relocated stock) | 8 |
| `TrolleyToStaging` | trolley | `SORTING_OUT` → `TROLLEY_STAGING` | Prepared trolley to the buffer | 9 |
| `TrolleyToDispatch` | trolley | `TROLLEY_STAGING` → `TROLLEY_DISPATCH` | The same trolley to truck dock D5 | 9 (V8 09) |
| `TrolleyReturn` | trolley | `TROLLEY_DISPATCH` → `SORTING_OUT` | An empty trolley back to the sorter | V8 09 |

Ports (`/World/Fleet/Ports`, `extensions/warehouse.simulator/config/fleet_missions.usda`): 10 total. Only `AUTOSTORE_OUT`, `ASRS_OUT`,
`INBOUND_OUT`, `SORTING_OUT` may create a new load (`warehouse:allowsNewLoad`, slide 101). `PACKING_OUT` hands off the existing
carton; all others are delivery ports that stay empty until a delivery.

Route draft (`extensions/warehouse.simulator/config/fleet_routes.usda`): 75 nodes (10 port, 5 charge dock, 22 junction, 37 holding, 1 via),
64 lanes (58 all roles, 3 carton+trolley, 3 carton only), no one-way lanes authored yet.

---

## 2. Who owns what

| Part | Owns | Never does |
|---|---|---|
| Storefront API (the WMS backend, separate repo) | Orders, stock, loads, slot ledger, missions, run + epoch, route revisions, returns | Move a vehicle, edit the scene |
| `warehouse.wms` | HTTP client for every storefront call; WMS tab (read views, return decisions, inventory sheet check) | Claim or update missions from the UI |
| `warehouse.simulator` | The one window; run buttons; scene loading; commissioning flags (session layer); route authoring/validation/save; load creation at sources; Nav2 stack start via Vehicles | Decide which vehicle drives where |
| `warehouse.fms` | Queue, scheduler, destination reservation, route selection, traffic grants, one ROS worker per vehicle, handoff confirmation, packing emulation, receipts, step-aside | Create orders, author routes |
| `warehouse.vehicles` | Scoped wheel/steer controls, command gate, one namespaced Nav2 stack per vehicle, occupancy maps | Take goals on its own |
| `warehouse.stations` | Station/slot workflow state, transfer authorization rules | Draw UI |
| `warehouse.ui` | Shared theme, widgets, the tab hub (`warehouse_ui.hub`) | Business logic |

Threading rule (slide 53, S01): only the Kit thread writes USD; every HTTP/ROS/file call runs on an executor or a subprocess;
timers use the simulation clock so Pause freezes them.

---

## 3. End-to-end flow, step by step

Each step lists the owner, what goes in and out, the **success criteria** (what must be observably true before the next step
may run), and the current status. Status keys: ✅ done and tested · 🟡 built, not proven live · 🔴 missing or broken.

### E0. Environment and Gate 0
- **Owner:** Simulator tools (`tools/gate0`).
- **In:** Isaac Sim (deck target 6.1.0 on Ubuntu 24.04, current workstation 6.0.1 on Windows 11), ROS 2 Jazzy via pixi, Zenoh
  router, storefront API on port 8001 + PostgreSQL, `WAREHOUSE_MISSION_TOKEN` in both environments.
- **Success:** baseline manifest verifies (368 hashed inputs); API answers; isolated ROS/PhysX wheel probe moves a wheel and
  stops; odom and TF agree; no input drift before vs after (S01-1).
- **Status:** ✅ on the Windows workstation (Gate 0 run 04). 🔴 Not portable: `forklift_nav2/process.py` is Windows-only
  (`ctypes.WinDLL`, `CREATE_NO_WINDOW`, `python.exe`), so the stack cannot start on the Linux Brev L40S instance yet.

### E1. Scene load and Discover & Validate
- **Owner:** Simulator.
- **In:** `Final_Assembly.usd` + `config/fleet_missions.usda` + `config/fleet_vehicles.usda`.
- **Out:** discovered vehicles, ports, placements, templates, missions; setup chips.
- **Success:** 5 vehicle records each bind exactly one robot prim, role and namespace; 10 ports each bind a placement marker and
  role; every mission binds one source and one destination; the occupancy map at `/World/Fleet.warehouse:map` resolves; startup
  check names any missing binding and blocks Initialize (S01-2, S02-1, TR-01).
- **Status:** 🟡 discovery and chips built and unit-tested; placement markers still unvalidated by the artist; a single startup
  gate (readiness of providers, bindings, active route revision, vehicles) is not yet one check.

### E2. Route network: author → validate → save → activate
- **Owner:** Simulator authors and validates; FMS activates (slides 20, 26, 55, 84–86).
- **In:** draft from `tools/routes/generate.py` (occupancy map + docking poses), loaded envelopes, turning limits.
- **Out:** a versioned, hashed revision in the storefront; the FMS adopts the active revision.
- **Success:** validation passes connectivity, lane direction, loaded clearance, turn limits, junction resources, holding points
  and docking links for the same geometry/profile/map revision; any edit changes the hash and clears the old validation; save is
  refused unless validated; activation only when no traffic is held and no job is active, recorded as an event (S02-3, S02-4).
- **Status:** 🟡 draft validates with 0 issues; save and activation built; route screens not clicked through live. 🔴 Clearance
  uses estimated radii (pallet 1.94 m, carton 0.8 m, trolley 1.4 m); corner rounding is angle-based, not turning-radius-based;
  no **fixed AGV route table** and no **dynamic AMR rerouting** yet (see `ROUTING_DESIGN.md`).

### E3. Initialize Run
- **Owner:** Simulator → storefront.
- **In:** SHA-256 fingerprints of the scene and the two config layers.
- **Success:** the storefront returns a new run ID in state `ready`; a new run imports opening stock once; commissioning flags
  exist for every vehicle (simulation commissioning when none were set by hand); a leftover `RecoveryHold` is shown and must be
  closed with Stop (S03-1, S03-4). **Start simulation** carries out E1–E4 in one press and stops with the reason at the first failure.
- **Status:** 🟡 built and API-tested.

### E4. Start
- **Owner:** Simulator → Vehicles → FMS.
- **Success:** on a stopped timeline, scoped controls install on every commissioned vehicle; one Nav2 stack per vehicle starts,
  6 s apart; a stack is `running` only when every Nav2 server is lifecycle ACTIVE; then the timeline plays; the FMS starts one
  long-lived worker per running stack and assigns nothing to a vehicle before that; a stack not ACTIVE within 240 s restarts
  once, then is marked failed (slides 35, 57).
- **Status:** 🟡 AGV stacks reach ACTIVE in about 10 s; AMR stacks stall on "Waiting for service map_server/get_state"; ROS
  discovery of new processes is slow under load (HANDOVER §4). Persistent workers built, not yet run live.

### E5. Demand
- **Owner:** storefront (checkout) or FMS demo seeding.
- **Success:** checkout reserves all lines or none; a repeated request returns the saved order; shortages are rejected with no
  partial reservation; each order yields load rows (`CARTON_*`, `PALLET_*`) in state `planned`; replenishment and trolley
  requests yield transport rows in state `requested` (S04-1..3).
- **Status:** ✅ at API level (checkout p95 ≈ 19 ms; 31/31 race/retry/cancel cases).

### E6. Source release: create one identified load
- **Owner:** FMS asks; Simulator executes; Stations/ledger authorize (slides 4, 5, 67, 101).
- **Flow:** reserve the source slot (API also checks stock) → journal the scene effect → create the object once at the placement
  marker on the Kit thread → verify the journal entry → confirm the spawn in the ledger.
- **Success:** only approved source roles create loads; an occupied source makes the load wait; a retry reuses the same request
  and load IDs and never creates a second object; after a crash the object is verified or the run enters RecoveryRequired, never
  blindly re-spawned (S05-1..3).
- **Status:** 🟡 cartons spawn live; pallets and the replenishment pallet spawn; trolley load not live. 🔴 RecoveryRequired state.

### E7. Assignment and destination reservation
- **Owner:** FMS (`fleet_scheduler.py`, slides 27, 56, 102).
- **Rules:** priority with bounded aging (1 pt/min, cap 10), FIFO ties; eligibility = role, dispatch approval, commissioned
  controls, idle, not charging/faulted, battery ≥ 30 %; choose the nearest eligible vehicle (deck asks for lowest permitted-route
  ETA); reserve the destination slot before the vehicle leaves to collect.
- **Success:** only eligible vehicles receive work; at most one active mission per vehicle; a full destination keeps the work
  queued with a stated reason; lower-priority work is eventually served in the fairness test (S06-1, S06-3, TR-17, TR-20).
- **Status:** ✅ unit-tested. 🟡 Selection uses straight-line distance, not route ETA. 🔴 Charging orders are never issued
  (`charge_orders` unused), so a vehicle below 30 % would stop taking work.

### E8. Route selection and traffic grant
- **Owner:** FMS (`route_network.py`, `fleet_traffic.py`), slides 29, 56, 100, TR-02..TR-15.
- **AGV:** take the **fixed, pre-optimised lane sequence** for its mission (target design). **AMR:** compute a **dynamic route**
  over permitted lanes using live congestion and closures (target design). Today both use one Dijkstra by length when a revision
  is active, otherwise free Nav2 planning.
- **Success:** a vehicle enters a controlled junction or narrow lane only with a grant that also covers its exit space; no two
  conflicting grants exist; a higher-priority mission never pre-empts an active grant; resources stay held until the full vehicle
  and load footprint has cleared; timeout or lost telemetry never releases a resource (S06-2, S06-4, TR-06..TR-14, TR-21).
- **Status:** 🟡 capacity-one grants on the actual Nav2 path, corridor-breach and peer-intrusion interlocks, step-aside for an
  idle blocker (`yield_spot.py`). 🔴 Exit-space reservation, wait-for-graph deadlock detection, durable grants.

### E9. Execution (motion)
- **Owner:** worker (`fleet_worker.py`) → Nav2 `FollowPath` → Vehicles command gate → PhysX articulation.
- **Success:** the vehicle moves only along a granted path, by wheel/steer commands (no teleport); the chassis stays inside the
  granted corridor every FMS tick; Nav2 arrival must agree with the live PhysX chassis within 0.35 m; obstacle response is
  observable; any breach, lost telemetry or worker exit interlocks the vehicle and stops the fleet (slides 35, 40, 121).
- **Status:** 🟡 AGV_01 driven live; five vehicles bound. 🔴 Lidar crashes this Isaac build when the timeline plays, so there is
  no obstacle sensing; the planar scan is disabled.

### E10. Pickup handoff
- **Owner:** FMS + Stations + ledger (slides 30, 38, 97, 103).
- **Success:** arrival is confirmed against the live chassis; docking is confirmed separately; the ledger shows this load in this
  source slot and its scene object is at the port; then the departure is posted once; the load object rides on the vehicle with
  the same ID; a duplicate confirmation causes no second state change (S08-2, TR-18).
- **Status:** 🟡 automated. 🔴 Bug: the vehicle is marked released **before** the ledger accepts the departure, so a refused or
  timed-out call is never retried (audit finding 2).

### E11. Delivery handoff
- **Success:** at the destination, docking within the dock targets (XY ≤ 0.03 m, yaw ≤ 2°, speed ≤ 0.01 m/s, yaw rate ≤ 1°/s,
  0.5 s dwell, S11-3); placement is posted once and converts the reservation into occupancy; the load object is set on the
  placement marker; traffic and docking zones release only after the full vehicle has left (slide 102).
- **Status:** 🔴 Bug: the worker sends `arrived`, `done`, `idle` back-to-back, so the job jumps from Moving to "Delivered to
  approach" in one poll and the automatic placement (and the operator button) never fire (audit finding 1, reproduced).
  Docking is gated at Nav2's 0.35 m arrival tolerance, not the 0.03 m target.

### E12. Station processing and receipts
- **Packing (retail):** 6 s emulated packing moves the carton from `PACKING_IN` to `PACKING_OUT` under the name `PACKING`; the
  carton becomes closed, same load ID (slide 6). **Shipping:** receipt posted at `SHIPPING_IN`. **Bulk:** pallet staged at
  `OUTBOUND_PALLET`. **Replenishment:** destination accepts the transport; abort and accept are exclusive (slide 106).
  **Trolley:** delivery accepted; dispatch is a separate explicit step (slide 9).
- **Success:** blocked packing keeps the carton in place with no duplicate asset or stock change; each receipt/acceptance applies
  once (S08-3, S09-4).
- **Status:** 🟡 automated in code. 🔴 Never reached live because of E11.

### E13. Order completion and reconciliation
- **Success:** "Ready for dispatch" only after every load of the order is at shipping (retail) or staged (bulk); the event trace,
  scene check and inventory reconciliation agree (S04-4, S09-1).
- **Status:** ✅ rule at API level; 🔴 no order completed live (HANDOVER §3).

### E14. Pause, Stop, Reset, Recovery
- **Success:** Pause freezes simulation-time timers and all automatic actions; Stop/Reset stops the stacks; restart enters
  RecoveryHold, rejects stale commands and reconciles ownership before motion; unknown occupancy stays blocked; a vehicle with an
  interlock is cleared only on a stopped timeline after the operator confirms standstill (S03-2, S03-3, TR-23).
- **Status:** 🟡 RecoveryHold and epoch built and API-tested; 🔴 FMS queue and grants are in memory, not durable.

### E15. Qualification and handover (S11)
- **Success:** ≥ 100 vehicle transport legs, ≥ 20 cancellation/race/retry cases, 60 minutes with all five vehicles, zero
  invariant violations; real-time factor ≥ 0.9; VRAM headroom ≥ 15 %; checkout p95 < 1 s; FMS decision p95 < 100 ms from durable
  input; dock targets recorded per vehicle/load/port; owner sign-off.
- **Status:** 🔴 not run (needs E9–E13 live).

---

## 4. Journey flows

Every journey uses E6 → E7 → E8 → E9 → E10 → E8 → E9 → E11 → E12 → E13. The differences:

### Retail (2 carton AMRs, slides 6, 43)
1. Checkout reserves contents → load `CARTON_<order>` planned.
2. FMS claims the retail mission → Simulator creates the open carton at `AUTOSTORE_OUT`.
3. Leg 1 `RetailToPacking`: reserve `PACKING_IN` → AMR drives (dynamic route) → pickup → delivery → placement.
4. Packing 6 s: carton closes; ledger `PACKING_IN` → `PACKING_OUT`.
5. Leg 2 `RetailToShipping`: any eligible carton AMR; same carton ID → placement at `SHIPPING_IN` → shipping receipt.
6. **Success:** same carton prim and ID from creation to shipping; two independent missions; order "ready for dispatch" only after
   the carton is at shipping; cancellation allowed until trolley loading or dispatch commits.

### Bulk (2 forklift AGVs, slide 7)
1. Bulk checkout reserves pallets → `PALLET_*` planned → created at `ASRS_OUT` one at a time as output space allows.
2. `BulkToOutbound` per pallet: reserve an `OUTBOUND_PALLET` slot → AGV drives its **fixed route** → pickup → delivery.
3. **Success:** one pallet per mission; both pallets staged before the order is ready; full AGV departure confirmed.

### Replenishment (forklift AGVs, slide 8)
1. Operator request or stock threshold → transport row `requested`, source `INBOUND_OUT` (new stock) or `ASRS_OUT` (relocation).
2. Pallet object created at the source → `InboundToStingray` / `AsrsToStingray` → delivery accepted at `STINGRAY_IN`.
3. **Success:** same pallet through delivery; acceptance and abort cannot both commit; receiving stock committed by WMS; the
   external load is removed before the slot frees.

### Prepared trolley (trolley AMR, slide 9)
1. WMS commits the order-to-trolley mapping (cancellation closes) → trolley at `SORTING_OUT`.
2. `TrolleyToStaging`: reserve `TROLLEY_STAGING` → AMR lifts and carries → placement.
3. The trolley waits for the simulated dispatch (`dispatchSeconds`) → `TrolleyToDispatch`, the same trolley ID, to dock D5.
4. The truck takes it (`dispatchSeconds` again) and leaves an empty trolley → `TrolleyReturn` to `SORTING_OUT`.
5. **Success:** trolley footprint and clearance applied while loaded; placement and full AMR departure confirmed; one trolley in the
   loop at a time.

---

## 5. Success criteria per extension

| Extension | Must be true to accept it |
|---|---|
| `warehouse.wms` | Every storefront call has a 5 s timeout and runs off the Kit thread; 409 is surfaced as `ConflictError`; the mission token is never sent to storefront (customer) endpoints; the WMS tab only writes return decisions. |
| `warehouse.simulator` | One window with all tabs; Discover blocks on missing bindings; route draft validates and saves only when validated; Initialize binds the run to scene and config fingerprints; Start installs controls on a stopped timeline then plays; loads are created once, only at approved sources, at the placement marker; all scene writes on the Kit thread. |
| `warehouse.fms` | Only eligible vehicles get work; one job per vehicle; destination reserved before pickup; no movement without a grant; no conflicting grants; corridor breach or lost telemetry interlocks; pickup and placement each posted exactly once and retried until accepted; packing, receipts and transport acceptance automated; AGVs use fixed optimized routes, AMRs dynamic routes; decision p95 < 100 ms. |
| `warehouse.vehicles` | One controller per vehicle; wheel/steer motion, never teleport; stale commands rejected after 2 s sim time; one Nav2 stack per vehicle reaches ACTIVE; loaded footprint applied; runs on Windows and Linux. |
| `warehouse.stations` | Only the valid owner uses a slot; wrong vehicle/load rejected; duplicate confirmation is a no-op; blocked packing keeps the carton in place. |
| `warehouse.ui` | Shared theme; tab hub registers and unregisters cleanly on extension reload. |

---

## 6. Open defects that block the flow (from the 2026-12-10 audit)

1. Placement never posted (E11) — `fleet_operations.py:172-185`, `extension.py:505`. Reproduced.
2. Departure marked done before the ledger accepts it; never retried (E10) — `extension.py:442-446`.
3. Mission status update marked sent before it succeeds; never retried (E10) — `extension.py:720-726`.
4. Manual handoff buttons can overwrite an in-flight ledger call (E10/E11) — `extension.py:404-405`.
5. `process.py` is Windows-only, so Linux (Brev) cannot start ROS workers or Nav2 stacks (E0, E4).
6. Lidar disabled (Isaac 6.0.1 crash), so no obstacle sensing (E9).
