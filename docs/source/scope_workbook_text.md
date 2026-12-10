## Phase 1 Scope 12 7
Work item | Work description | Acceptance criteria | Slide key | Completed | In progress | Not started
Planning and runtime foundation | 1) Confirm Phase 1 scope, work sequence, owners, and acceptance evidence.
2) Lock software versions and prepare a repeatable launch.
3) Set up shared Simulator services and the WMS, FMS, Vehicles, and Stations extensions.
4) Keep scene updates on the Kit thread; keep network and database work out of the physics loop. | 1) Gate 0 passes bridge, wheel-control, and API tests; launch is reproducible.
2) Startup checks provider readiness, scene bindings, active route revision, and vehicle readiness.
3) Reload retains setup; source-spawn and load-identity tests pass.
4) Pause freezes simulation-time timers; timeouts do not release occupied resources. | 15-18, 50-53, 69, 71-73, 88-91 | - Gate 0 passed: API, ROS bridge, wheel motion (slides 51, 73)
- Input files hashed; repeatable run (slides 51, 71) | - Startup checks exist, not one startup gate (slides 18, 50)
- Reload keeps setup; run tied to scene hash (slides 53, 69)
- Timers on simulation clock (slide 53)
- Gate 0 owner sign-off pending (slide 123) | - Test: Pause freezes timers (slide 69)
- Test: timeout never frees a held resource (slides 69, 89)
- Auto check of saved data vs scene on reload (slide 69)
- Startup check in live Isaac (slide 50)
Warehouse scene, assets, setup tools, and routes | 1) Prepare the warehouse scene and reusable robot, load, and station assets.
2) Add setup tools for IDs, frames, profiles, save, and reload.
3) Build route editing, checks, versioned route maps, and safe activation. | 1) Valid CSV resolves systems, SKUs, asset definitions, and access points; invalid references block initialization.
2) Approved source release creates one identified load; occupied sources wait and delivery points do not spawn copies.
3) Route checks pass for connectivity, loaded clearance and turns, direction, conflict resources, holding points, and docking links.
4) Any edit requires revalidation; activation waits for full clearance and resource reconciliation. | 4-5, 17-20, 26, 44-49, 54-55, 74-86, 88, 101, 111-119 | - Route draft from real map, 0 issues (slides 26, 55, 118)
- Spawn templates and source roles (slides 19, 101, 114)
- Route edit needs revalidation; gated activation (slides 84-86) | - WMS CSV validate; import can skip bad rows (slides 4, 88)
- Create load at source: not run live (slides 5, 101)
- Clearance uses estimated sizes (slides 26, 119)
- Route screens built, not clicked live (slides 76-86) | - Block Initialize Run on bad references (slide 88)
- Pallet and trolley loads at sources (slide 101)
- Carton closes at packing (slides 5, 114)
- One-way and narrow lanes (slides 55, 79-80)
Saving, restart, recovery, and event history | 1) Save orders, stock changes, jobs, station use, and vehicle state for each run.
2) On restart, compare saved records with the scene and vehicle state before resuming.
3) Hold work when ownership or location is uncertain; reject old commands after restart. | 1) A checkpoint is resumable only when the saved database, scene, and manifest are consistent.
2) Reload enters RecoveryHold, rejects stale commands, and reconciles ownership before motion resumes.
3) Unknown occupancy stays blocked until reconciled; timeout or disconnect does not clear it.
4) A new run gets a new ID and imports starting stock once. | 12-14, 32-39, 41, 53-54, 60, 65-69, 88-89, 98, 108, 120-123 | - Run tied to manifest and scene hash (slides 65, 69)
- Restart gives recovery hold; stale commands rejected (slides 33, 69)
- Unknown slot blocked until reconciled (slides 32, 98)
- New run ID and opening-stock snapshot (slide 66) | - Saved: orders, stock, slots, loads (slide 65)
- Reconcile covers missions and slots only (slide 33)
- Opening stock is a snapshot, not the CSV import (slide 66) | - Vehicle and station state saved (slides 98, 123)
- Auto database vs scene check before resume (slide 123)
- Durable FMS grants and queue (slides 32, 56)
- Restart test in live scene (slide 33)
Stock, orders, and customer website | 1) Build the product list, stock import, orders, stock reservations, fulfillment, and cancellation.
2) Add a website for browsing, demo checkout, order tracking, and eligible cancellation.
3) Import starting stock only when a new run is created. | 1) All checkout lines reserve together or none do; a repeated ID and payload returns the saved result, while changed data is rejected.
2) Invalid carts and shortages are rejected without partial reservations.
3) Retries do not duplicate orders, stock changes, or loads.
4) Ready for dispatch is shown only after every order load reaches shipping. | 6-7, 21-24, 41-43, 60, 63-68, 88-89, 93-95, 114-115 | - All-or-none checkout; shortages rejected (slides 94, 95)
- Repeat request returns saved order (slides 60, 94)
- Ready for dispatch only after all loads at shipping (slides 43, 88)
- Duplicate-receipt bug fixed (slide 60) | - Retry safety proven in API and database only (slides 60, 67)
- Shipping receipt posted by an operator (slide 43) | - Retry test through real load creation (slide 67)
- Automatic shipping receipt from FMS (slide 43)
Create one load at a source and keep its identity | 1) Create a load only after stock and source space are reserved.
2) Keep the same load ID, contents, and object through pickup, packing, delivery, return, and reload.
3) Record scene changes and check the result before retrying them. | 1) Only approved source roles create loads; occupied sources wait for space.
2) Retries reuse request and load IDs; one load keeps its identity through packing and delivery.
3) After a scene-effect crash, the system verifies the object or enters RecoveryRequired; it never blindly spawns again.
4) Reload restores the saved load identity and binding. | 4-5, 19, 38, 42-43, 54, 60, 62, 66-67, 88, 101, 114-115 | - Approved sources only; occupied source refused (slides 88, 101)
- Create flow with journal and scene check (slide 67)
- One load ID kept in database (slides 66, 115) | - Cartons only; not run live (slides 5, 101)
- Same object in scene through packing (slides 114, 115)
- Crash recovery uses recovery hold only (slides 59, 67) | - Auto wait for source space, then spawn (slide 101)
- RecoveryRequired state (slides 59, 67)
- Restore load identity after reload (slides 33, 115)
Fleet assignment and traffic control | 1) Choose a suitable, available vehicle for each job and check its battery.
2) Reserve destination space before pickup. Grant access to shared areas before entry.
3) Control one-way routes, narrow aisles, waiting points, closures, charging, and recovery. | 1) Only eligible vehicles receive work; each has at most one active mission.
2) No vehicle enters a controlled area without a grant and available exit space; conflicting grants are not issued.
3) Queueing follows priority, bounded aging, and FIFO ties; lower-priority work eventually receives service in the fairness test.
4) Resources remain held until the full vehicle and load clear; timeout is not proof of clearance. | 16-17, 25-33, 55-56, 61, 96, 100, 102, 107-110, 120 | - Eligible vehicles only; one job each (slides 27, 28)
- Grant before entry; destination reserved before pickup (slides 29, 102)
- Priority queue with aging; fairness test (slides 100, 107) | - Battery is a model with example rates (slides 31, 110)
- Junctions, holding points tested on simulated ROS (slides 56, 100)
- Release at approach, not full clearance (slide 102) | - Real charger connection (slide 31)
- Exit-space reservation (slide 29)
- Grants kept across restart (slide 32)
- Live five-vehicle run (slide 120)
Robot movement, navigation, and docking | 1) Set up ROS 2 navigation for two carton AMRs and one trolley AMR.
2) Control two forklifts with simulated wheel and steering motion, not teleporting.
3) Add safe stops, docking, simple load handling, and clear controller handover. | 1) All vehicle types follow capability limits, permitted routes, and loaded clearances.
2) Obstacle response is observable; no ungranted entry, stale-command restart, or cross-robot command occurs.
3) Dock, transfer, and departure are confirmed separately; the same load ID is retained and zones release only after full clearance.
4) Only one controller owns a vehicle; duplicate commands do not execute twice. | 34-36, 40, 44-47, 57-58, 97, 113, 121 | - Real wheel control on AGV_01 (slides 40, 58)
- Watchdog, stale-command rejection, single controller (slides 35, 36)
- Docking pass/fail gate (slides 30, 97) | - Five vehicles bound, one driven live (slides 44, 121)
- Loaded sizes estimated; AMR untrusted (slides 46, 113)
- Dock steps confirmed by operator (slides 30, 97) | - Loaded commissioning per vehicle (slides 36, 113)
- Live obstacle stop and resume (slides 57, 121)
- Measured dock, transfer, departure (slides 58, 113)
- Lidar run (slides 34, 57)
- Duplicate-command test after restart (slide 35)
Stations, slots, and load handoffs | 1) Track station readiness, slot space, reservations, timers, faults, and charging.
2) Check the vehicle and load before each handoff. Confirm pickup or placement separately from docking.
3) Keep shared docking poses tied to the same physical slot. | 1) Only the valid owner uses a slot; competing work cannot double-occupy it.
2) Wrong vehicle/load is rejected; duplicate confirmation causes no second state change.
3) Blocked packing keeps the carton in place without a duplicate asset or inventory transaction.
4) Unknown occupancy requires reconciliation; charging needs a confirmed connection and departure clears the bay. | 8-9, 16, 29-30, 37-39, 59, 62, 97-99, 102-103, 116-117, 122 | - Slot ledger: only the owner uses a slot (slides 37, 59, 122)
- Wrong load rejected; duplicate receipt safe (slides 38, 103)
- Blocked slot keeps carton in place (slides 39, 99)
- Unknown slot must be reconciled (slide 98) | - Vehicle + load + slot check partly covered (slides 38, 103)
- Vehicles use ledger via operator confirmations (slide 59) | - Packing station engine for blocked packing (slide 39)
- Charger connection and state (slides 39, 117)
- Bay departure clears the bay (slides 39, 117)
Four journeys, cancellation, and recovery | 1) Deliver retail cartons from AutoStore to packing and shipping.
2) Move full pallets from ASRS to outbound; handle replenishment from inbound or ASRS.
3) Deliver a prepared, loaded trolley with the trolley AMR.
4) Return eligible cartons and pallets; keep uncertain returns out of sellable stock. | 1) Retail, bulk, replenishment, and trolley journeys reach confirmed outcomes with event traces, scene checks, and inventory reconciliation.
2) Cancellation and trolley/dispatch commitments serialize: whichever commits first blocks the competing action.
3) Returned quantities become available only after target acceptance; rejected or uncertain contents remain quarantined and non-orderable.
4) Replenishment abort and destination acceptance cannot both commit; acceptance first rejects abort. | 6-14, 42-43, 64, 68, 87-89, 99, 104-106 | - Four journeys configured; trace and reconciliation (slides 6-9, 89)
- Cancel vs trolley/dispatch race (slides 10, 68)
- Returns: stock after acceptance; quarantine (slides 12, 105)
- Replenishment accept vs abort exclusive (slides 13, 106) | - 100 legs at ledger level only (slide 88)
- Tested at API level, not with vehicles (slide 89) | - Vehicle-driven legs for any journey (slides 6-9)
- FMS-requested replenishment, trolley, return (slides 8, 9, 12)
- Customer return screen (slide 105)
- Refused pickup after cancel treated as abort (slide 10)
Operator screens and safe controls | 1) Provide screens for setup, routes, orders, stock, vehicles, stations, and run results.
2) Show IDs, progress, occupied areas, reasons for delays, and the next allowed action.
3) Guide operators through route checks, saving, safe activation, and a test run. | 1) Failed route checks explain the issue and block save/activation; an edit clears the old validation result.
2) Saved routes remain separate from the active graph; activation waits for traffic clearance and records the new revision.
3) The operator view shows mission progress, vehicle/load IDs, held zones, blocking reason, and next permitted action.
4) The customer API has no operator reset controls and reports cancellation progress without false completion. | 18-20, 22, 25, 32-39, 63-64, 74-87, 96, 98, 109-110 | - Simulator, WMS, FMS windows built (slides 18, 22, 25)
- Preflight explains blockers (slides 81-83)
- Saved vs active revision; activation records hash (slides 84-86)
- Customer site: browse, checkout, cancel (slides 23, 64) | - Tested with sample data, not live Isaac (slides 19, 22)
- Admin guard off by default (slide 63) | - Click-through test in live Isaac (slides 74-87)
- Docked layout check
- Run-results screen (slide 96)
- Customer and operator login separation (slide 63)
Testing, commissioning, and handover | 1) Test service rules, robot connections, customer orders, full journeys, and restart/fault cases.
2) Run all five vehicles on the agreed hardware. Record settings, logs, stock checks, movement, and performance.
3) Provide test results and operating instructions for handover. | 1) Run at least 100 transport legs, 20 cancellation/race/retry cases, and 60 minutes with five vehicles; pass with zero invariant violations.
2) Record initial targets on agreed hardware: real-time factor >=0.9, VRAM headroom >=15%, local checkout p95 <1s, and FMS decision p95 <100ms after durable input is ready.
3) Record dock targets: XY <=0.03m, yaw <=2 deg, speed <=0.01m/s, yaw rate <=1 deg/s, dwell 0.5s. Tune by vehicle, load, and access point.
4) Attach test results, hashes, traces, inventory checks, and owner sign-off to each asset revision. | 46-47, 70-73, 88-91, 107-110, 113, 117-124 | - 31 race, retry, cancel cases pass; target 20 (slide 72)
- Checkout p95 19 ms; FMS decision p95 34 ms (slides 70, 72)
- HANDOVER, hashes, Gate 0, acceptance results (slides 123, 124) | - 100 legs at ledger level, not vehicle (slide 72)
- FMS decision time from non-durable queue (slide 70)
- Owner sign-off pending (slide 123) | - 60-minute five-vehicle run (slide 72)
- Real-time factor and VRAM (slide 70)
- Dock measurements per vehicle, load, port (slides 70, 113)
- Owner named (slide 123)
- Results attached per asset revision (slides 113, 123)
