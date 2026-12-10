<!-- Slide number: 1 -->
Phase 1 scope of work | Linear status flow
Implementation order, not a percent-complete estimate. Completed milestones do not mean the whole workstream is accepted.
01  PLAN
02  MAP
03  RUNTIME
04  ORDER + LOAD
05  EXECUTE
06  ACCEPT
IN PROGRESS
COMPLETED*
IN PROGRESS
IN PROGRESS
IN PROGRESS
PENDING
Scope + timeline ready
Gate 0 still unproven
Static map validated
14 semantic regions
Five packages split
Scene/config gate open
Existing storefront reused
Load/stock rules pending
Motion + pickup code
Traffic/transfers incomplete
Five-vehicle run
Journey + recovery sign-off
S01
Part of S02
S01-S03
S04-S05
S06-S10
Acceptance in S11
COMPLETED MILESTONES
1. Scope workbook and deadline timeline prepared.
2. Five extension packages created; manifests, module paths and Python syntax checked.
3. Collected-assembly map generated and revalidated; 245 tests + 91 subtests passed.
NEXT BLOCKER: Supply the scene-specific mission configuration and verify its vehicle asset/bindings in Isaac Sim.
*Map completion covers static export validation only. No full scope row is claimed accepted; the five-vehicle runtime is not commissioned.
PHASE 1  |  Status: 7 Dec 2026  |  Delivery target: 24 Dec 2026  |  Original-deck slide keys from scope workbook
1

### Notes:
Evidence basis: Phase1_Warehouse_Simulator_Scope.xlsx, all 11 scope rows; Phase1_Development_Timeline_Dec24_2026.pptx; current five-extension source and manifests; combined pytest result 245 passed, 91 subtests; relocated map validation returned RELOCATED_MAP_VALIDATED and SOURCE_ROOT_UNCHANGED. Existing storefront completion is user-reported, not independently tested. 'In progress' means partial code/evidence, not a claim that a person is actively implementing it. 'Pending' includes acceptance not yet evidenced. The old warehouse.forklift.nav2 folder is empty and locked; no old manifest remains.

<!-- Slide number: 2 -->
Detailed scope flow | 01-06: foundation to dispatch
Downward arrows show work order. Full scope descriptions, acceptance criteria and original-deck slide keys are retained in speaker notes.
Planning and runtime foundation
IN PROGRESS
S01
Evidence: Scope, timeline and five-package split completed.
Still needed: Gate 0; startup readiness; shared contracts; simulation-time and timeout rules.
Warehouse scene, assets, setup tools, and routes
IN PROGRESS
S02
Evidence: Collected scene mapped; temporary reference repairs; 14 semantic regions validated.
Still needed: Asset/CSV binding tools; versioned route editor; loaded-clearance and activation checks.
Saving, restart, recovery, and event history
PENDING
S03
Evidence: Local telemetry output exists, but is not a resumable checkpoint.
Still needed: Durable run state; database/scene consistency; RecoveryHold; stale-command rejection.
Stock, orders, and customer website
IN PROGRESS
S04
Evidence: Storefront already built (user-reported); WMS HTTP client and tests implemented.
Still needed: Verify atomic reservations, idempotency, cancellation and shipping-based completion with the API.
Create one load at a source and keep its identity
IN PROGRESS
S05
Evidence: Prototype creates a carton prim and moves it through pickup stages.
Still needed: Source authorization; reservation-before-spawn; stable load IDs; retry/reload reconciliation.
Fleet assignment and traffic control
IN PROGRESS
S06
Evidence: Basic mission acceptance, polling and Nav2 handoff policy implemented.
Still needed: Capability/battery selection; destination + zone grants; fairness; full-clearance release.
Source: scope workbook rows 2-7. S01-S06 original-deck slide keys and full acceptance criteria are in speaker notes.
PHASE 1  |  Status: 7 Dec 2026  |  Delivery target: 24 Dec 2026  |  Original-deck slide keys from scope workbook
2

### Notes:
S01: Planning and runtime foundation
Status: IN PROGRESS
Evidence: Scope, timeline and five-package split completed.
Still needed: Gate 0; startup readiness; shared contracts; simulation-time and timeout rules.
Original deck slide key: 15-18, 50-53, 69, 71-73, 88-91

Workbook work description:
1) Confirm Phase 1 scope, work sequence, owners, and acceptance evidence.
2) Lock software versions and prepare a repeatable launch.
3) Set up shared Simulator services and the WMS, FMS, Vehicles, and Stations extensions.
4) Keep scene updates on the Kit thread; keep network and database work out of the physics loop.

Workbook acceptance criteria:
1) Gate 0 passes bridge, wheel-control, and API tests; launch is reproducible.
2) Startup checks provider readiness, scene bindings, active route revision, and vehicle readiness.
3) Reload retains setup; source-spawn and load-identity tests pass.
4) Pause freezes simulation-time timers; timeouts do not release occupied resources.

S02: Warehouse scene, assets, setup tools, and routes
Status: IN PROGRESS
Evidence: Collected scene mapped; temporary reference repairs; 14 semantic regions validated.
Still needed: Asset/CSV binding tools; versioned route editor; loaded-clearance and activation checks.
Original deck slide key: 4-5, 17-20, 26, 44-49, 54-55, 74-86, 88, 101, 111-119

Workbook work description:
1) Prepare the warehouse scene and reusable robot, load, and station assets.
2) Add setup tools for IDs, frames, profiles, save, and reload.
3) Build route editing, checks, versioned route maps, and safe activation.

Workbook acceptance criteria:
1) Valid CSV resolves systems, SKUs, asset definitions, and access points; invalid references block initialization.
2) Approved source release creates one identified load; occupied sources wait and delivery points do not spawn copies.
3) Route checks pass for connectivity, loaded clearance and turns, direction, conflict resources, holding points, and docking links.
4) Any edit requires revalidation; activation waits for full clearance and resource reconciliation.

S03: Saving, restart, recovery, and event history
Status: PENDING
Evidence: Local telemetry output exists, but is not a resumable checkpoint.
Still needed: Durable run state; database/scene consistency; RecoveryHold; stale-command rejection.
Original deck slide key: 12-14, 32-39, 41, 53-54, 60, 65-69, 88-89, 98, 108, 120-123

Workbook work description:
1) Save orders, stock changes, jobs, station use, and vehicle state for each run.
2) On restart, compare saved records with the scene and vehicle state before resuming.
3) Hold work when ownership or location is uncertain; reject old commands after restart.

Workbook acceptance criteria:
1) A checkpoint is resumable only when the saved database, scene, and manifest are consistent.
2) Reload enters RecoveryHold, rejects stale commands, and reconciles ownership before motion resumes.
3) Unknown occupancy stays blocked until reconciled; timeout or disconnect does not clear it.
4) A new run gets a new ID and imports starting stock once.

S04: Stock, orders, and customer website
Status: IN PROGRESS
Evidence: Storefront already built (user-reported); WMS HTTP client and tests implemented.
Still needed: Verify atomic reservations, idempotency, cancellation and shipping-based completion with the API.
Original deck slide key: 6-7, 21-24, 41-43, 60, 63-68, 88-89, 93-95, 114-115

Workbook work description:
1) Build the product list, stock import, orders, stock reservations, fulfillment, and cancellation.
2) Add a website for browsing, demo checkout, order tracking, and eligible cancellation.
3) Import starting stock only when a new run is created.

Workbook acceptance criteria:
1) All checkout lines reserve together or none do; a repeated ID and payload returns the saved result, while changed data is rejected.
2) Invalid carts and shortages are rejected without partial reservations.
3) Retries do not duplicate orders, stock changes, or loads.
4) Ready for dispatch is shown only after every order load reaches shipping.

S05: Create one load at a source and keep its identity
Status: IN PROGRESS
Evidence: Prototype creates a carton prim and moves it through pickup stages.
Still needed: Source authorization; reservation-before-spawn; stable load IDs; retry/reload reconciliation.
Original deck slide key: 4-5, 19, 38, 42-43, 54, 60, 62, 66-67, 88, 101, 114-115

Workbook work description:
1) Create a load only after stock and source space are reserved.
2) Keep the same load ID, contents, and object through pickup, packing, delivery, return, and reload.
3) Record scene changes and check the result before retrying them.

Workbook acceptance criteria:
1) Only approved source roles create loads; occupied sources wait for space.
2) Retries reuse request and load IDs; one load keeps its identity through packing and delivery.
3) After a scene-effect crash, the system verifies the object or enters RecoveryRequired; it never blindly spawns again.
4) Reload restores the saved load identity and binding.

S06: Fleet assignment and traffic control
Status: IN PROGRESS
Evidence: Basic mission acceptance, polling and Nav2 handoff policy implemented.
Still needed: Capability/battery selection; destination + zone grants; fairness; full-clearance release.
Original deck slide key: 16-17, 25-33, 55-56, 61, 96, 100, 102, 107-110, 120

Workbook work description:
1) Choose a suitable, available vehicle for each job and check its battery.
2) Reserve destination space before pickup. Grant access to shared areas before entry.
3) Control one-way routes, narrow aisles, waiting points, closures, charging, and recovery.

Workbook acceptance criteria:
1) Only eligible vehicles receive work; each has at most one active mission.
2) No vehicle enters a controlled area without a grant and available exit space; conflicting grants are not issued.
3) Queueing follows priority, bounded aging, and FIFO ties; lower-priority work eventually receives service in the fairness test.
4) Resources remain held until the full vehicle and load clear; timeout is not proof of clearance.

<!-- Slide number: 3 -->
Detailed scope flow | 07-11: execution to handover
Downward arrows show work order. Full scope descriptions, acceptance criteria and original-deck slide keys are retained in speaker notes.
Robot movement, navigation, and docking
IN PROGRESS
S07
Evidence: Forklift Nav2/docking code retained; Carter setup adapter extracted.
Still needed: Qualify 2 carton AMRs, 1 trolley AMR and 2 forklifts; isolate commands and loaded motion.
Deck slides: 34-36, 40, 44-47, 57-58, 97, 113, 121
Stations, slots, and load handoffs
IN PROGRESS
S08
Evidence: AutoStore retrieval/pickup choreography and scene adapter implemented and unit-tested.
Still needed: Slot ownership; reservation conflicts; confirmed attach/place; packing and charging handshakes.
Deck slides: 8-9, 16, 29-30, 37-39, 59, 62, 97-99, 102-103, 116-117, 122
Four journeys, cancellation, and recovery
IN PROGRESS
S09
Evidence: Retail pickup prototype reaches pickup_complete; no shipping proof.
Still needed: Retail packing-to-shipping; bulk; replenishment; trolley; cancellation, returns and reconciliation.
Deck slides: 6-14, 42-43, 64, 68, 87-89, 99, 104-106
Operator screens and safe controls
IN PROGRESS
S10
Evidence: Basic mission run/pause/reset and forklift navigation controls exist.
Still needed: Setup/route/stock/station views; held zones; blocking reason; guarded activation and reset.
Deck slides: 18-20, 22, 25, 32-39, 63-64, 74-87, 96, 98, 109-110
Testing, commissioning, and handover
IN PROGRESS
S11
Evidence: 245 automated tests + 91 subtests pass; static map revalidated.
Still needed: Full-journey/fault evidence; five-vehicle soak; hardware metrics; release hashes and owner sign-off.
Deck slides: 46-47, 70-73, 88-91, 107-110, 113, 117-124
PHASE 1  |  Status: 7 Dec 2026  |  Delivery target: 24 Dec 2026  |  Original-deck slide keys from scope workbook
3

### Notes:
S07: Robot movement, navigation, and docking
Status: IN PROGRESS
Evidence: Forklift Nav2/docking code retained; Carter setup adapter extracted.
Still needed: Qualify 2 carton AMRs, 1 trolley AMR and 2 forklifts; isolate commands and loaded motion.
Original deck slide key: 34-36, 40, 44-47, 57-58, 97, 113, 121

Workbook work description:
1) Set up ROS 2 navigation for two carton AMRs and one trolley AMR.
2) Control two forklifts with simulated wheel and steering motion, not teleporting.
3) Add safe stops, docking, simple load handling, and clear controller handover.

Workbook acceptance criteria:
1) All vehicle types follow capability limits, permitted routes, and loaded clearances.
2) Obstacle response is observable; no ungranted entry, stale-command restart, or cross-robot command occurs.
3) Dock, transfer, and departure are confirmed separately; the same load ID is retained and zones release only after full clearance.
4) Only one controller owns a vehicle; duplicate commands do not execute twice.

S08: Stations, slots, and load handoffs
Status: IN PROGRESS
Evidence: AutoStore retrieval/pickup choreography and scene adapter implemented and unit-tested.
Still needed: Slot ownership; reservation conflicts; confirmed attach/place; packing and charging handshakes.
Original deck slide key: 8-9, 16, 29-30, 37-39, 59, 62, 97-99, 102-103, 116-117, 122

Workbook work description:
1) Track station readiness, slot space, reservations, timers, faults, and charging.
2) Check the vehicle and load before each handoff. Confirm pickup or placement separately from docking.
3) Keep shared docking poses tied to the same physical slot.

Workbook acceptance criteria:
1) Only the valid owner uses a slot; competing work cannot double-occupy it.
2) Wrong vehicle/load is rejected; duplicate confirmation causes no second state change.
3) Blocked packing keeps the carton in place without a duplicate asset or inventory transaction.
4) Unknown occupancy requires reconciliation; charging needs a confirmed connection and departure clears the bay.

S09: Four journeys, cancellation, and recovery
Status: IN PROGRESS
Evidence: Retail pickup prototype reaches pickup_complete; no shipping proof.
Still needed: Retail packing-to-shipping; bulk; replenishment; trolley; cancellation, returns and reconciliation.
Original deck slide key: 6-14, 42-43, 64, 68, 87-89, 99, 104-106

Workbook work description:
1) Deliver retail cartons from AutoStore to packing and shipping.
2) Move full pallets from ASRS to outbound; handle replenishment from inbound or ASRS.
3) Deliver a prepared, loaded trolley with the trolley AMR.
4) Return eligible cartons and pallets; keep uncertain returns out of sellable stock.

Workbook acceptance criteria:
1) Retail, bulk, replenishment, and trolley journeys reach confirmed outcomes with event traces, scene checks, and inventory reconciliation.
2) Cancellation and trolley/dispatch commitments serialize: whichever commits first blocks the competing action.
3) Returned quantities become available only after target acceptance; rejected or uncertain contents remain quarantined and non-orderable.
4) Replenishment abort and destination acceptance cannot both commit; acceptance first rejects abort.

S10: Operator screens and safe controls
Status: IN PROGRESS
Evidence: Basic mission run/pause/reset and forklift navigation controls exist.
Still needed: Setup/route/stock/station views; held zones; blocking reason; guarded activation and reset.
Original deck slide key: 18-20, 22, 25, 32-39, 63-64, 74-87, 96, 98, 109-110

Workbook work description:
1) Provide screens for setup, routes, orders, stock, vehicles, stations, and run results.
2) Show IDs, progress, occupied areas, reasons for delays, and the next allowed action.
3) Guide operators through route checks, saving, safe activation, and a test run.

Workbook acceptance criteria:
1) Failed route checks explain the issue and block save/activation; an edit clears the old validation result.
2) Saved routes remain separate from the active graph; activation waits for traffic clearance and records the new revision.
3) The operator view shows mission progress, vehicle/load IDs, held zones, blocking reason, and next permitted action.
4) The customer API has no operator reset controls and reports cancellation progress without false completion.

S11: Testing, commissioning, and handover
Status: IN PROGRESS
Evidence: 245 automated tests + 91 subtests pass; static map revalidated.
Still needed: Full-journey/fault evidence; five-vehicle soak; hardware metrics; release hashes and owner sign-off.
Original deck slide key: 46-47, 70-73, 88-91, 107-110, 113, 117-124

Workbook work description:
1) Test service rules, robot connections, customer orders, full journeys, and restart/fault cases.
2) Run all five vehicles on the agreed hardware. Record settings, logs, stock checks, movement, and performance.
3) Provide test results and operating instructions for handover.

Workbook acceptance criteria:
1) Run at least 100 transport legs, 20 cancellation/race/retry cases, and 60 minutes with five vehicles; pass with zero invariant violations.
2) Record initial targets on agreed hardware: real-time factor >=0.9, VRAM headroom >=15%, local checkout p95 <1s, and FMS decision p95 <100ms after durable input is ready.
3) Record dock targets: XY <=0.03m, yaw <=2 deg, speed <=0.01m/s, yaw rate <=1 deg/s, dwell 0.5s. Tune by vehicle, load, and access point.
4) Attach test results, hashes, traces, inventory checks, and owner sign-off to each asset revision.

<!-- Slide number: 4 -->
Primary retail journey | What runs next
Business-flow view. Existing storefront is reused; checkout acknowledgement is not shipment completion.
CHECKOUT
RESERVE + SPAWN
AUTOSTORE
DISPATCH + PICKUP
PACKING
SHIPPING
IN PROGRESS
PENDING
IN PROGRESS
IN PROGRESS
PENDING
PENDING
Storefront exists*
API proof pending
Stock + source grant
One identified carton
Retrieval animation
Real bindings pending
Handoff prototype
Grants not complete
Confirmed placement
Own slot; retain ID
Second transport leg
Confirm arrival + stock
S04
S04-S05
S08
S06-S08
S08-S09
S04, S09
OTHER REQUIRED JOURNEYS | PENDING END-TO-END EVIDENCE (S09)
ASRS -> full-pallet release -> forklift pickup -> outbound confirmation
BULK
Inbound / ASRS -> reserve destination -> move -> target acceptance
REPLENISHMENT
Prepared loaded trolley -> commitment -> trolley AMR delivery -> confirmation
TROLLEY
Across every journey: cancel / retry / return / blocked slot / restart must preserve load identity, stock and ownership.
*Storefront completion is user-reported. No full journey on the collected scene has been evidenced.
PHASE 1  |  Status: 7 Dec 2026  |  Delivery target: 24 Dec 2026  |  Original-deck slide keys from scope workbook
4

### Notes:
Source: S04-S09 in scope workbook. Deck slide keys: S04 6-7, 21-24, 41-43, 60, 63-68, 88-89, 93-95, 114-115; S05 4-5, 19, 38, 42-43, 54, 60, 62, 66-67, 88, 101, 114-115; S06 16-17, 25-33, 55-56, 61, 96, 100, 102, 107-110, 120; S07 34-36, 40, 44-47, 57-58, 97, 113, 121; S08 8-9, 16, 29-30, 37-39, 59, 62, 97-99, 102-103, 116-117, 122; S09 6-14, 42-43, 64, 68, 87-89, 99, 104-106. StationWorkflow.frame ends in pickup_complete, not shipment completion. Simulator _load_stage requires configPath or missing fulfillment_mission.json. Scene-specific Carter asset existence is checked only at runtime and remains unverified.

<!-- Slide number: 5 -->
Remaining linear work | Gates to Phase 1 acceptance
Complete the missing behavior, then collect evidence. Static maps and unit tests cannot substitute for these runtime gates.
Bind and launch
Mission config + exact scene/asset bindings; bridge, wheel and API Gate 0.
1
S01-S02
Protect stock and transfers
One source load; atomic stock reservation; slot grants; confirmed pickup/place.
2
S04-S05, S08
Control fleet and traffic
Eligible assignment; destination/zone grants; one controller; five isolated vehicles.
3
S06-S07
Prove the retail flow
Checkout -> AutoStore -> packing -> shipping; reconcile stock and load identity.
4
S04-S09
Complete remaining paths
Bulk, replenishment, trolley, cancellation/return; checkpoint + recovery holds.
5
S03, S09-S10
Run acceptance and handover
Collect scenario traces, metrics, hashes, defects and owner sign-off.
6
S11
DECK-BASED RELEASE EVIDENCE | S11 | Slides 46-47, 70-73, 88-91, 107-110, 113, 117-124
1. At least 100 transport legs; 20 cancellation/race/retry cases; 60 min with five vehicles; zero invariant violations.
2. Record initial hardware targets: RTF >=0.9; VRAM headroom >=15%; checkout p95 <1 s; FMS decision p95 <100 ms.
3. Record dock targets: XY <=0.03 m; yaw <=2 deg; speed <=0.01 m/s; yaw rate <=1 deg/s; dwell 0.5 s.
PHASE 1  |  Status: 7 Dec 2026  |  Delivery target: 24 Dec 2026  |  Original-deck slide keys from scope workbook
5

### Notes:
Acceptance criteria are copied in concise form from S11 of the scope workbook, whose original-deck slide key is 46-47, 70-73, 88-91, 107-110, 113, 117-124. FMS timing is after durable input is ready. Hardware metrics are initial targets on agreed hardware. Dock targets are tuned by vehicle, load and access point. No threshold in this slide is claimed measured or passed. Required evidence includes inventory reconciliation, event traces and owner sign-off. S03 recovery is cross-cutting and must be designed before stateful journey work; gate 5 exercises it rather than deferring its design.
