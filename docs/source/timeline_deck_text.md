<!-- Slide number: 1 -->
Warehouse Simulator
Phase 1 Development Timeline
Linear delivery plan  |  7-24 December 2026
Build the five-extension runtime around the supplied Final_Assembly.usd, reuse the existing storefront and forklift navigation work, then prove the primary source-to-destination journey.
Architecture: warehouse.simulator -> warehouse.stations -> warehouse.fms -> warehouse.vehicles
Runtime handoff: WMS order -> FMS reservation and dispatch -> vehicle motion/docking -> station transfer -> Simulator scene confirmation -> WMS status.
Delivery target is aggressive: assumes immediate asset access, parallel owners, and an existing storefront/API ready for integration.

<!-- Slide number: 2 -->
Linear build flow (1 of 2)
Each step exits with evidence required by the next step; do not start dependent integration on unverified scene/map inputs.
Plan and qualify (Gate 0)
1
7 Dec
Confirm scope, owners, extension boundaries, target runtime, ROS bridge, and test evidence. Select the supplied assembly as the single scene baseline.
Generate and validate the warehouse map
2
8-9 Dec
Run the map exporter on the supplied Final_Assembly.usd. Resolve missing references, map/scene alignment, blocked areas, and robot footprints; save a repeatable map artifact.
Build Simulator foundation
3
10-11 Dec
Create shared contracts, extension registry/startup checks, scene bindings, route/config versioning, source-only load hooks, and run identity.
Implement Stations ownership
4
14-15 Dec
Model station readiness, source/output slots, reservations, transfer authorization, confirmed load attach/place, charging handshakes, and full-clearance evidence.
2
PHASE 1 IMPLEMENTATION PLAN  |  TARGET: 24 DEC 2026

<!-- Slide number: 3 -->
Linear build flow (2 of 2)
No workstream is accepted on code presence alone; each gate requires repeatable evidence on the target scene and runtime.
Implement FMS mission and traffic control
5
16-17 Dec
Queue and assign eligible missions; reserve station capacity and shared zones; grant entry only with exit space; keep occupied resources through recovery.
Integrate vehicle execution
6
18-21 Dec
Adapt the commissioned forklift Nav2/control extension; connect AMR Nav2, docking, stop/feedback, and load profiles. Gate on availability of all five compatible assets.
Run the primary retail journey end to end
7
22 Dec
Use the existing storefront/API: checkout -> reserve stock -> release one carton at AutoStore -> FMS dispatch -> vehicle pickup -> packing handoff -> second leg to shipping -> confirmed WMS status.
Add recovery and remaining journey paths
8
23 Dec
Exercise retries, blocked slots, cancellation/return, bulk, replenishment, and prepared-trolley paths. Keep unimplemented/deferred paths visible rather than marking them passed.
Acceptance run and handover
9
24 Dec
3
PHASE 1 IMPLEMENTATION PLAN  |  TARGET: 24 DEC 2026
Run the agreed scenario set; collect traces, map/scene revisions, stock reconciliation, docking/motion results, defects, and an explicit pass/fail/partial sign-off.

<!-- Slide number: 4 -->
Ownership, integration gates, and deadline risks
Use the extension split from the supplied architecture images; storefront build is excluded, storefront integration remains in scope.
KIT EXTENSIONS
CRITICAL EXIT GATES
Map gate: final assembly opens; map repeats; frames and occupied/blocked areas are checked.
warehouse.simulator
Contracts, scene/load state, routes, lifecycle, shared UI
1
Runtime gate: extensions register; contracts and provider readiness validate before run.
warehouse.wms
Existing storefront/API integration; order and inventory authority
2
warehouse.fms
Mission queue, assignments, traffic grants, charging/recovery
Transfer gate: load ID remains the same; station and scene confirm each attach/place once.
3
warehouse.vehicles
Forklift control + AMR Nav2, docking, measured motion
Journey gate: checkout acknowledgement is not fulfillment; ready status follows shipping arrival.
4
warehouse.stations
Readiness, slots, reservations, transfer confirmation
Release gate: report what passed, what remains partial, and which hardware/profile targets are unqualified.
5
Schedule risk: five custom extensions, five-vehicle qualification, and recovery scenarios by 24 Dec require parallel owners and assets ready at Gate 0. If the five-vehicle run cannot be evidenced, report it as incomplete; do not substitute unit tests.
4
PHASE 1 IMPLEMENTATION PLAN  |  TARGET: 24 DEC 2026
