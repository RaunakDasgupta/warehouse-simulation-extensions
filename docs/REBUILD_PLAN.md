# Rebuild plan: the code around the architecture deck and the Version 8 layout

Owner, 2026-12-21: the decks are the primary source of truth and the code is rebuilt around them, for clean code and readability.
Deviations need the owner's word. This plan merges the DC.1–DC.7 proposals of `DECK_COMPLIANCE.md` and was restructured the same day
around the Version 8 slides 04–27.

## 0 The two sources and how they fit
| Source | Text | Governs |
|---|---|---|
| Architecture deck, 125 slides | `source/architecture_deck_text.md` | Software: ownership (17), package layout (52), command lifecycle (35), station handshakes (37–38), API v1.0 (93–96), operational rules TR-01–TR-24 (107–108), editable parameters (109–110), asset contracts (111–119), acceptance (120–124) |
| Version 8 deck, slides 04–27 | `source/layout_v8_text.md` | The physical site and its numbers: 230 × 140 m frame, zones Z01–Z22, H1, H2, docks D1–D5 (04, 24, 25), the three route networks and footpaths (07–10), Phase 1 architecture (11), steps 1A–1E (12), timed equipment and backpressure (13), transfer handshake (14), assignment rules (15), fleet and motion numbers (16), charging (17), failure handling (18), scenario tests (19), Step 1A deliverables (21), conveyor interfaces (23), handoff anchors (26), parameter record (27) |

They agree on the architecture: the architecture deck's slide 26 already draws the same zones in the same frame, and both decks give
guided AGVs a route-graph controller and AMRs Nav2 (architecture 51, Version 8 slide 11). Version 8 adds the geometry, the numbers and
the order of work. Where they differ, section 3 lists it.

## 1 Rules the rebuild follows
1. **One authority per resource** (arch 17). WMS owns fulfilment and stock; FMS owns missions, reservations, traffic and charging;
   Stations owns slots, readiness, timed equipment and transfer authorization; Vehicles owns motion; Simulator owns the scene, routes,
   parameters, lifecycle and UI.
2. **Five extensions, no cycles** (arch 52). `warehouse.simulator/{contracts, services, scene, routes, persistence, ui}`,
   `warehouse.wms/{domain, api, inventory, workflows}`, `warehouse.fms/{dispatch, router, scheduler, recovery}`,
   `warehouse.vehicles/{controllers, ros2, docking}`, `warehouse.stations/{profiles, slots, operations}`. No sixth shared extension.
3. **One site frame** (V8 04, 24–26). Everything is authored in the Version 8 frame: origin at the south-west corner, X east, Y north,
   metres, dock faces at Y = 0. The scene sits at a fixed transform from it, recorded once in the environment contract (arch 119).
4. **Contracts are explicit** (arch 111–119). USD properties use the deck's `warehouse:` names; one authority per property; USD physics
   and transforms are never duplicated.
5. **One parameter baseline** (arch 109–110, V8 27). No tunable constant in code. Each parameter records unit, baseline, low/base/high
   range, source basis (agreed, derived, assumption, manufacturer, to validate), confidence, owner, validation status and phase; every
   run records the baseline revision.
6. **AGVs are guided, AMRs navigate** (arch 51, V8 11). Pallet AGVs track the route graph and dock; carton and trolley AMRs use Nav2 within
   their permitted corridors. One namespace per robot; shared clock, TF and odometry; the loaded footprint is applied.
7. **Reserve before motion, confirm before commit** (V8 14, arch 35, 97, 103, TR-14, TR-21). Every move is the six-step handshake
   (request, reserve destination and route, dispatch, arrive with align and interlock, transfer with receipt, commit location and
   release) under one transfer ID. A repeated message never makes a second physical transfer; a timeout or mismatch holds the mission
   for reconciliation and never proves clearance.
8. **Backpressure is mandatory** (V8 13). A full receiver blocks delivery; a missing source load blocks pickup; every buffer is finite.
9. **Scale only after the check passes** (V8 12). Steps 1A–1E each end with their completion check; start with three vehicles.
10. **Code shape.** Domain logic is pure Python with pytest; Kit and ROS layers are thin adapters; a module does one job and stays under
    about 400 lines; names are the decks' names (zone IDs, transfer states, parameter names).

## 2 The code today against both decks
### 2.1 Structure (architecture deck)
| Area | Accomplishes | Does not |
|---|---|---|
| `warehouse.simulator` | Scene load, Discover & Validate, run control, commissioning flags, load spawn at sources, route authoring R01–R08, operator window | `extension.py` is 1,234 lines mixing UI, lifecycle, ledger calls and scene edits; no provider registry or lifecycle barrier (it imports the other extensions); no contract validator; no parameter baseline |
| `warehouse.ui` | Theme, widgets, icons, log collection, tab hub | Is a sixth shared extension, which slide 52 rules out; belongs in `warehouse.simulator/ui` |
| `warehouse.wms` | Ledger on PostgreSQL (runs, epochs, missions, slots, loads, transports, returns, quarantine), order sync with the shop, WMS page | `ledger.py` is 995 lines holding WMS, Stations (slots) and FMS (missions) state together; no `domain / api / inventory / workflows` split |
| `warehouse.fms` | Scheduler with priority aging, capacity-one whole-path grants, junction zones, step-aside, hand-back, route activation gates, guided route test, battery model, auto dispatch | `extension.py` is 1,257 lines (Kit console, job loop, ledger calls, activation, tests); route code split over six modules; no wait-for-graph deadlock check; forklifts plan freely instead of following the graph |
| `warehouse.vehicles` | One Nav2 stack per vehicle, fleet RViz view, map export, docking clearance checks, commissioning panel | Package is still `forklift_nav2`; `extension.py` (1,031 lines) keeps the original single-forklift controller (`nav_client.py`, `graph.py`, `runtime.py`) beside the fleet code; no command lifecycle; no guided AGV controller |
| `warehouse.stations` | Legacy AutoStore choreography for the original single mission | Owns nothing the decks give it: slots, readiness, timed equipment, queues and handshakes live in the WMS ledger or nowhere |
| Scene config layers | 13 ports with placements, vehicle records, route nodes and edges, load templates | Project names (`portRole`, `placementXform`, `a`/`b`, `xy`), not the deck's contracts; positions in scene coordinates |
| Shop (`storefront/`) | Catalog, checkout with retry safety, all-or-nothing stock, cancellation cutoffs, thin order API | API v1.0 contract (`/api/v1/checkouts`, `checkout_id`, `run_id`, `schema_version`, `catalog_revision`) missing |

### 2.2 Site, numbers and behaviour (Version 8)
| Version 8 requires | The code today | Gap |
|---|---|---|
| Site frame and zones Z01–Z22, H1, H2, D1–D5 (04, 24, 25) | The scene holds all six equipment blocks, but turned −88.5° from the Version 8 frame; under the best-fit transform their centres are 0.7–9.4 m off (ASRS 7.8 m and 57 m long instead of 50; Inbound 9.4 m); floor 154 × 229 m instead of 140 × 230 | No frame transform, no zone register; every authored position is in scene coordinates |
| Interface register: named poses, queues, load types, handshakes (21, 26) | 13 ports (`ASRS_OUT`, `STINGRAY_IN`, `PACKING_IN`, …) with placements | Anchors of slide 26 missing: 3 inbound docks and buffers, ASRS entry and exit apart, 2 processing faces, palletizer, pallet buffer, D4, 4 picking batch faces, packing, 3 H1 slots, trolley sort, buffer and D5; no queues or load types per interface |
| Seven chargers: 3 AGV at Z15, 3 carton at Z16, 1 trolley at Z17 (17, 25) | Two charger models in the scene (one forklift charger, one iw.hub charger); "one vehicle per charging position" in the scheduler | No charger register, no per-class compatibility, no charger reservation or staggering |
| Three route networks and footpaths (07–10): 6 m AGV spines, 4 m loops and corridors, 3 m spurs, 2 m footpaths, junctions J1–J3, crossings C1 and C2, merge M1, truck-entry zones | Route layer with holding nodes and lanes for AMRs; forklifts plan freely with Nav2 | No AGV graph, no carton corridor from C2 to K1–K6 and R1–R4, no trolley loop around Z14, no footpaths, crossings or pedestrian gates |
| Motion settings (16): loaded / unloaded 1.2 / 1.5 m/s (AGV, carton), 1.0 / 1.2 (trolley); acceleration 0.3 / 0.5 / 0.3 m/s²; docking approach 0.2 m/s | One cruise speed per vehicle (1.5 m/s default, `speed_for`); `ax_max` 3.0 m/s²; docking 0.36 m/s | No loaded / unloaded split; acceleration and docking speed far above the slide |
| Charging (17): request below 30 %, release at 80 %, no new work below 20 %, energy for task plus charger travel; 20–80 % in 90 min; runtime 8 h AGV, 6 h AMR | `Policy`: charge below 35 %, leave at 90 %, accept work from 30 %; battery model | Thresholds differ; no energy-reserve test; no per-class runtime and recharge |
| Timed equipment with finite queues (13): ASRS ready signals, 8-carton output queue per AutoStore port, packing 120 in / 60 out, 40 cartons per pallet, 20 per trolley, dock schedule | Loads spawn at sources; a delivery needs an empty port slot | No counters, timers, queue limits or ready signals; backpressure only as "slot occupied" |
| Transfer handshake (14): transfer ID, load ID, source, destination, status, event time; duplicates harmless | `transports` table: kind, state, source, destination, sku, qty, order IDs, created time | No transfer ID as idempotency key, no load ID, no time per status, no align-and-interlock or receipt step |
| Assignment and traffic rules (15) | Priority with aging, battery minimum, path grants | No eligibility by payload, load interface and route permission; no ranking by cutoff, buffer threat or starvation; no consistent reservation order; no reconcile-before-expire |
| Failure handling (18) and maintenance (10) | Quarantine in the ledger; hold and step-aside | No per-event response table, no zone closure for a maintenance visit, no crossing pause |
| Scenario tests (19): 8 h at 50 / 100 / 150 % of 600 cartons/h; invariants | Short dry runs with run evidence | No scenario runner, no throughput / P95 / backlog metrics, no invariant checker |
| Parameter record (27) | Constants in code and some settings | Nothing records unit, range, source, confidence or validation status |

## 3 Where the sources, or the owner's earlier decisions, differ
| Topic | Sources say | Today | Proposal |
|---|---|---|---|
| AGV control | Route graph and docking, project path tracking (arch 51, V8 11) | MPPI with free Smac planning for every vehicle (owner, 2026-12-11) | **Decided 2026-12-21 (owner: go with the decks).** Guided AGV controller on the route graph with docking; AMRs keep Nav2 inside their corridors |
| Initial fleet | Arch: 2 forklift AGVs, 2 carton AMRs, 1 trolley AMR. V8: begin with three vehicles (one per type); candidates 12 / 10 / 3 for sizing | Five vehicles | No conflict: 1B runs one of each type, 1C the five, 1E sizes. **Owner decides** how 1E runs 25 vehicles, since the scene runs at about 0.2× real time; proposed: a kinematic fast mode on the same route graph, with Isaac used to confirm samples |
| Scene geometry | V8 positions (24, 25) | The same blocks, turned and 0.7–9.4 m off | **Owner decides.** Proposed: keep the scene, record its transform, and move ASRS and Inbound in a text layer only if the loaded-clearance review (21) needs it; the 767 MB LFS base stays untouched |
| Platform | Arch 50: Ubuntu 24.04, Isaac 6.1.0, Fast DDS | Windows 11, Isaac 6.0.1, Zenoh (owner, 2026-12-11) | Kept; Gate 0 records it |
| Persistence | Arch 50: per-run SQLite | PostgreSQL, the store's, schema `warehouse` (owner, 2026-12-17) | Kept; the persistence layer hides the engine |
| Storefront API | Arch 23, 50: embedded in WMS on 127.0.0.1:8765 | Separate shop in `storefront/` on port 8001 (owner, 2026-12-16) | Kept; API v1.0 added to the shop |
| Libraries | Arch 51: Pydantic 2, NetworkX, Shapely | Not used | Dataclasses now; adopt once Gate 0 proves they load in Kit's Python |
| Phases | V8 20: four phases, Phase 1 = steps 1A–1E. Arch 124: milestones 1–5 | — | Mapped in section 5; both are tracked |

Values that are only wrong (charging thresholds, motion settings, docking speed) need no decision: they move into the parameter
baseline with the slide values.

## 4 The plan, by Phase 1 step
Each RB step ends with tests, docs, a STATUS entry, commit and push; the owner approves each next step. A stage ends with its slide 12
completion check, run in Isaac and recorded as evidence.

### Step 1A Environment and interfaces — check: every required source and destination is reachable
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.1 Contracts, site frame and registers** | arch 52, 111–119; V8 04, 21, 24–26 | `warehouse.simulator/contracts`: the asset contracts (common, robot, load, station / access point, route, environment) as typed dataclasses; the Version 8 frame and its scene transform; the zone register (Z01–Z22, H1, H2, D1–D5 with footprints); the interface register (slide 26 anchors, load types, queues, handshake kind); the charger register (7 bays). A pure validator reports missing, mistyped or dangling properties and how far each scene block is from its register footprint | The validator runs read-only on the real scene and lists every failure; pytest covers each contract |
| **RB.2 Parameter baseline** | arch 109–110, 20; V8 13, 15–17, 27 | `warehouse.simulator/contracts/parameters`: records with the slide 27 fields, seeded from the slides (motion, charging, buffers, cycle times, demand, fleet candidates); baseline revisions; Setup shows effective value and source; runs record the revision. `Policy`, `speed_for`, Nav2 limits and docking speed read from it | No tunable constant left in code; charging is 30 / 80 / 20 %, motion and docking match slide 16 |
| **RB.3 Scene on Version 8** | V8 04, 06, 10, 21, 25 | A text layer with zone, interface and charger markers in the Version 8 frame, 7 charging bays, holding bays H1 and H2, service gates and crossings; config layers renamed to the deck's contracts; Initialize blocked while the validator fails | The real scene passes the validator; geometry and loaded-clearance review recorded |
| **RB.4 Route networks** | arch 26, 118, TR-02, TR-15; V8 07–10, 23 | In the 118 route schema: the AGV graph (south spine, ASRS approach, processing loop, Z15 spine J2–H2, branches to D1–D4, J1, J3 to Z12 and Z13; widths 6 / 4 / 3 m; conflict and truck-entry zones), the carton corridor (C2 to K1–K6, pick-port and R1–R4 spurs, Z16, H1), the trolley loop (Z14, Z11, D5, Z17), footpaths with crossings; the AMR occupancy map from the same source. Route code merged into `warehouse.simulator/routes` (authoring) and `warehouse.fms/router` (search and execution) | A path exists for every pallet mission; each AMR reaches each required source and destination (search on the Mac, then driven in Isaac) |

### Step 1B One vehicle of each type — check: all three types complete a full transport cycle
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.5 Registry and lifecycle** | arch 17, 52 | Provider registry and lifecycle barrier in `warehouse.simulator/services`; the UI queries providers instead of importing them; `warehouse.ui` folded into `warehouse.simulator/ui` | Five extensions; no imports between providers; Run enabled only after every provider registers |
| **RB.6 Vehicles** | arch 34–36, 97, 103, 112–113; V8 11, 16 | Command lifecycle (Received, Accepted, Executing, Stopping, Held, Succeeded / Cancelled / Failed); guided AGV controller that tracks the route graph and docks at 0.2 m/s; AMRs on Nav2 in their corridors; loaded / unloaded speeds and acceleration from the baseline; loaded footprint applied; package renamed, single-forklift code removed | Each command leaves an evidence trace; duplicate command IDs return the prior state |
| **RB.7 Stations, timed equipment and the handshake** | arch 37–38, 98–99, 102, 116–117; V8 13, 14, 23 | Stations owns slots, readiness and finite queues; timed models with counters and ready signals (ASRS, Stingray, AutoStore ports with 8-carton queues, packing 120 / 60, palletizer 40, sorter 20 per trolley, dock schedule); conveyor interfaces C1, C2, M1 as timed transfers with release requirements; the six-step handshake keyed by transfer ID, with load ID, source, destination, status and event time | Backpressure blocks delivery and pickup in tests; a repeated or late message never makes a second transfer |

### Step 1C Small mixed fleet — check: conflicting missions finish without collision or unresolved deadlock
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.8 FMS dispatch and traffic** | arch 25, 100, 107–108; V8 15 | `dispatch / router / scheduler / recovery` split. Eligibility by payload, load interface, route permission and energy; ranking by cutoff urgency, threatened overflow, station starvation and travel time; reservations of destination capacity, intersections and truck-entry zones in one consistent order; hold outside busy stations; wait-for-graph deadlock check; occupancy reconciled before an expired reservation is released; every grant, wait and release recorded | The five-vehicle run passes with the slide 19 invariants checked; the console is a thin layer over these modules |

### Step 1D Charging and disruptions — check: vehicles wait, reroute, recover or charge from known states
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.9 Charging** | V8 15, 17; arch 102 | SOC model per class (runtime, 20–80 % in 90 min); charge request below 30 %, release at 80 %, no new work below 20 %; energy for task plus charger travel; charger reservation, staggered starts, one compatible vehicle per bay; occupancy and waiting time tracked | Charging scenarios hold the thresholds and never strand a vehicle |
| **RB.10 Recovery and disruptions** | V8 10, 18; arch 104–106, TR-04, TR-16 | The slide 18 table as FMS and Stations rules (packing unavailable, order buffer full, trolley absent or full, dock unavailable, robot fault or lost link, transfer ID mismatch); route closures and obstacles; pedestrian crossings that pause motion; maintenance visit: close zone, visit, release after checks | Each slide 18 event has a scenario test with its recovery condition |

### Step 1E Fleet sizing and acceptance — check: throughput, delay, congestion and charger demand compared
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.11 Scenarios and evidence** | V8 16, 19, 27; arch 113, 117, 120–124 | Scenario runner over 8 operating hours at 50 / 100 / 150 % of 600 cartons/h, inbound bursts, outbound waves, outages, faults, duplicate messages; metrics (throughput, backlog, average and P95 completion, buffer occupancy, waits, missed cutoffs, SOC and charger queues); invariant checker; candidate fleets up to 12 / 10 / 3; evidence record per gate (threshold, result, scene and baseline revisions, versions, owner, Pass / Fail / N/A); measured values fed back into the baseline as "validated" | Each scenario of slide 19 and each milestone of arch 124 has an evidence record |

### In parallel, independent of 1A–1E
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.12 WMS and shop contract** | arch 21–23, 93–96, 104–106 | WMS `domain / api / inventory / workflows` split; API v1.0 fields and endpoints in the shop; Reserved state; `CANCELLATION_CUTOFF_REACHED`; `RecoveryInProgress`; alternate destination | Contract tests in the shop and the ledger |

## 5 How the two phase schemes line up
| Arch milestone (124) | Version 8 step (12) | RB steps |
|---|---|---|
| 1 Environment and source release | 1A Environment and interfaces | RB.1–RB.4 |
| 2 One complete retail journey | 1B One vehicle of each type | RB.5–RB.7 |
| 3 Customer ordering and bulk | (runs beside 1B–1C) | RB.12 |
| 4 Concurrent warehouse operation | 1C Small mixed fleet, 1D charging | RB.8, RB.9 |
| 5 Recovery and handover | 1D disruptions, 1E sizing | RB.10, RB.11 |
Version 8 phases 2–4 (material flow, equipment and workforce, optimization) and the architecture deck's future scope (125) stay out of
this plan; the timed interfaces of RB.7 are where they will plug in.
