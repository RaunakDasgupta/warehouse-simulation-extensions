# Rebuild plan: the code around the architecture deck and the Version 8 layout

Owner, 2026-12-21: the decks are the primary source of truth and the code is rebuilt around them, for clean code and readability.
Deviations need the owner's word. This plan merges the DC.1–DC.7 proposals of `DECK_COMPLIANCE.md` and was restructured the same day
around the Version 8 slides 02–27. Owner, the same day: build each robot type first, then make them work together; keep 3D scene
changes to the minimum (rule 11).

## 0 The two sources and how they fit
| Source | Text | Governs |
|---|---|---|
| Architecture deck, 125 slides | `source/architecture_deck_text.md` | Software: ownership (17), package layout (52), command lifecycle (35), station handshakes (37–38), API v1.0 (93–96), operational rules TR-01–TR-24 (107–108), editable parameters (109–110), asset contracts (111–119), acceptance (120–124) |
| Version 8 deck, slides 02–27 | `source/layout_v8_text.md` | The first release and the order of work (02, 12), the design baseline (03), the physical site and its numbers: 230 × 140 m frame, zones Z01–Z22, H1, H2, docks D1–D5 (04, 24, 25), the three route networks and footpaths (07–10), Phase 1 architecture (11), steps 1A–1E (12), timed equipment and backpressure (13), transfer handshake (14), assignment rules (15), fleet and motion numbers (16), charging (17), failure handling (18), scenario tests (19), Step 1A deliverables (21), conveyor interfaces (23), handoff anchors (26), parameter record (27) |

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
9. **Scale only after the check passes** (V8 12). Steps 1A–1E each end with their completion check. The first demonstration is one
   vehicle of each type (V8 02); the 12 / 10 / 3 fleet is a candidate scale for later testing, and fleet sizing follows validation.
10. **Code shape.** Domain logic is pure Python with pytest; Kit and ROS layers are thin adapters; a module does one job and stays under
    about 400 lines; names are the decks' names (zone IDs, transfer states, parameter names). Code a step touches moves into the slide 52
    layout in that step; untouched code is restructured later (RB.12).
11. **3D scene changes only when absolutely necessary** (owner, 2026-12-21). The scene's geometry stays as it is. Zones, handoff anchors,
    routes, charging bays and the site-frame transform are data in the config text layers, not new or moved 3D assets. A 3D change is made
    only when a plan step cannot show its capability without it, is named in that step with the reason, and waits for the owner's word.
    None is planned today.

## 2 The code today against both decks
### 2.1 Structure (architecture deck)
| Area | Accomplishes | Does not |
|---|---|---|
| `warehouse.simulator` | Scene load, Discover & Validate, run control, commissioning flags, load spawn at sources, route authoring R01–R08, operator window | `extension.py` is 1,234 lines mixing UI, lifecycle, ledger calls and scene edits; no provider registry or lifecycle barrier (it imports the other extensions); no contract validator; no parameter baseline |
| `warehouse.ui` | Theme, widgets, icons, log collection, tab hub | Is a sixth shared extension, which slide 52 rules out; belongs in `warehouse.simulator/ui` |
| `warehouse.wms` | Ledger on PostgreSQL (runs, epochs, missions, slots, loads, transports, returns, quarantine), order sync with the shop, WMS page | `ledger.py` is 995 lines holding WMS, Stations (slots) and FMS (missions) state together; no `domain / api / inventory / workflows` split |
| `warehouse.fms` | Scheduler with priority aging, capacity-one whole-path grants, junction zones, step-aside, hand-back, route activation gates, guided route test, battery model, auto dispatch | `extension.py` is 1,257 lines (Kit console, job loop, ledger calls, activation, tests); route code split over six modules; no wait-for-graph deadlock check; forklifts plan freely instead of following the graph |
| `warehouse.vehicles` (as it was; fleet only since RB.4e) | One Nav2 stack per vehicle, fleet RViz view, map export, docking clearance checks, commissioning panel | Package is still `forklift_nav2`; `extension.py` (1,031 lines) keeps the original single-forklift controller (`nav_client.py`, `graph.py`, `runtime.py`) beside the fleet code; no command lifecycle; no guided AGV controller |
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
| Topic | Sources say | Today | Decision |
|---|---|---|---|
| AGV control | Route graph and docking, project path tracking (arch 51, V8 11) | MPPI with free Smac planning for every vehicle (owner, 2026-12-11) | **Decided 2026-12-21 (owner: go with the decks).** Guided AGV controller on the route graph with docking; AMRs keep Nav2 inside their corridors |
| Fleet | V8 02: first demonstration with one pallet AGV, one carton AMR, one trolley AMR; 12 / 10 / 3 (25 in all) is a candidate scale for later testing (02, 03, 16). Arch 41, 601: 2 forklift AGVs, 2 carton AMRs, 1 trolley AMR | Five vehicles | One of each type first (RB.4–RB.6), then the scene's five together (RB.7). Sizing to the candidate scale comes after validation (RB.13) and is not planned in detail yet |
| Scene geometry | V8 positions (24, 25) | The same blocks, turned −88.5° and 0.7–9.4 m off | **Decided 2026-12-21 (owner): minimal 3D changes** (rule 11). The scene stays; its transform to the Version 8 frame is recorded as data; nothing is moved |
| Platform | Arch 50: Ubuntu 24.04, Isaac 6.1.0, Fast DDS | Windows 11, Isaac 6.0.1, Zenoh (owner, 2026-12-11) | Kept; Gate 0 records it |
| Persistence | Arch 50: per-run SQLite | PostgreSQL, the store's, schema `warehouse` (owner, 2026-12-17) | Kept; the persistence layer hides the engine |
| Storefront API | Arch 23, 50: embedded in WMS on 127.0.0.1:8765 | Separate shop in `storefront/` on port 8001 (owner, 2026-12-16) | Kept; API v1.0 added to the shop |
| Libraries | Arch 51: Pydantic 2, NetworkX, Shapely | Not used | Dataclasses now; adopt once Gate 0 proves they load in Kit's Python |
| Phases | V8 20: four phases, Phase 1 = steps 1A–1E. Arch 124: milestones 1–5 | — | Mapped in section 5; both are tracked |

Values that are only wrong (charging thresholds, motion settings, docking speed) need no decision: they move into the parameter
baseline with the slide values.

## 4 The plan: each robot type, then all of them together
Order (owner, 2026-12-21): first what each robot type needs to do its own work, then the robots working together, then charging and
disruptions; restructuring the code nobody touched and fleet sizing come last. Each RB step ends with tests, docs, a STATUS entry,
commit and push; the owner approves each next step. A stage ends with its V8 slide 12 completion check, run in Isaac and recorded.

### Stage A: groundwork the robots stand on (only what they need)
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.1 Contracts and registers** (done 2026-12-21, `REBUILD_LOG.md`) | arch 111–119; V8 03, 16, 21, 24–26 | `warehouse.simulator/contracts`: robot contract per type (payload, load interface, loaded footprint, route permissions, motion class), load contract (pallet, 4-carton batch, trolley), station / access point contract; the Version 8 frame and the scene's transform as data; the interface register (handoff anchors of slide 26 each robot uses, with load type and queue), the charger register (3 + 3 + 1 positions as data). A pure validator reports what the scene and config layers lack | The validator runs read-only on the real scene; pytest covers each contract |
| **RB.2 Parameter baseline** (done 2026-12-21) | arch 109–110; V8 03, 16, 17, 27 | Parameter records with the slide 27 fields, seeded from the slides: speeds loaded / unloaded, acceleration, docking approach, SOC thresholds, buffer limits, cycle times. `Policy`, `speed_for`, Nav2 limits and docking speed read from it | Motion and charging values match slides 16 and 17; no tunable constant left in the code these steps touch |
| **RB.3 Equipment endpoints and the handshake** (done 2026-12-21) | V8 02, 13, 14; arch 37–38, 98–99, 116–117 | In `warehouse.stations`: timed sources and destinations with finite buffers, inventory counters and ready / busy / fault states, for the endpoints the three robots serve (ASRS and processing, Inbound, AutoStore pick faces, packing, H1, sort, trolley buffer, docks D4 and D5); the six-step transfer handshake keyed by transfer ID, with load ID, source, destination, status and event time; backpressure | A full destination blocks delivery and a missing load blocks pickup, in tests; a repeated or late acknowledgement never makes a second transfer |

### Stage B: each robot type on its own (V8 02 first demonstration; check: each completes pickup, travel, delivery and return)
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.4 Pallet AGV** | arch 34–36, 51, 112–113; V8 07, 11, 16, 26 | The AGV route graph as route data (south spine, ASRS approach, processing loop, Z15 spine with H2, branches to D1–D4, J1–J3, conflict and truck-entry zones; 6 / 4 / 3 m widths); the guided AGV controller that tracks the graph, honours direction and reverse segments, and docks at 0.2 m/s; the vehicle command lifecycle (Received, Accepted, Executing, Stopping, Held, Succeeded / Cancelled / Failed), shared by all types; loaded / unloaded speeds. The forklift's free Nav2 planning and the single-forklift legacy code are removed | One pallet AGV runs ASRS → processing → D4 and Inbound → ASRS through the handshake and returns to H2, on the graph's paths, in Isaac |
| **RB.5 Carton AMR** | V8 08, 11, 16, 26 | The carton corridor as route data (C2 to the packing stations K1–K6, the four batch faces at the pick ports, H1, Z16), the matching Nav2 keep-out so the AMR stays in it; four-carton batch pickup and delivery through the handshake; loaded footprint | One carton AMR runs pick face → packing and back to H1, inside the corridor, in Isaac |
| **RB.6 Trolley AMR** | V8 09, 11, 16, 26 | The trolley loop as route data (Z11 sort, Z14 buffer, D5, Z17); lift and carry with the coupled trolley footprint, which sets turning and stopping; full trolley out, empty trolley back | One trolley AMR runs sort → buffer → D5 and returns an empty trolley, in Isaac |

### Stage C: the robots working together (V8 12 step 1C; check: conflicting missions finish without collision or unresolved deadlock)
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.7 Mixed-fleet coordination** | arch 25, 100, 107–108; V8 15, 19 invariants | FMS `dispatch / router / scheduler` for all three types at once: eligibility by payload, load interface, route permission and energy; ranking by cutoff urgency, threatened overflow, station starvation and travel time; reservations of destination capacity, intersections and truck-entry zones in one consistent order; hold outside busy stations; shared crossings between the AGV graph and the AMR corridors; wait-for-graph deadlock check; occupancy reconciled before an expired reservation is released; every grant, wait and release recorded | The three, then the scene's five vehicles (2 AGVs, 2 carton AMRs, 1 trolley AMR) run concurrent missions with no collision, overflow, conflicting reservation, duplicate transfer or unresolved deadlock |

### Stage D: charging and disruptions (V8 12 step 1D; check: vehicles wait, reroute, recover or charge from known states)
| Step | Slides | What is built | Done when |
|---|---|---|---|
| **RB.8 Charging** | V8 15, 17; arch 102 | SOC model per type (runtime, 20–80 % in 90 min); request below 30 %, release at 80 %, no new work below 20 %; energy for task plus charger travel; charger reservation, staggered starts, one compatible vehicle per position | Charging scenarios hold the thresholds and never strand a vehicle |
| **RB.9 Disruptions and recovery** | V8 10, 18; arch 104–106, TR-04, TR-16 | The slide 18 events as FMS and Stations rules; route closures and obstacles; footpath crossings that pause motion; maintenance visit: close zone, visit, release after checks | Each slide 18 event has a scenario test with its recovery condition |

### Stage E: later
| Step | Slides | What is built |
|---|---|---|
| **RB.10 Registry and lifecycle** | arch 17, 52 | Provider registry and lifecycle barrier; the UI queries providers; `warehouse.ui` folded into `warehouse.simulator/ui` |
| **RB.11 WMS and shop contract** | arch 21–23, 93–96, 104–106 | WMS `domain / api / inventory / workflows`; API v1.0 in the shop |
| **RB.12 Remaining restructure** | arch 52 | Code no earlier step touched moved into the slide 52 layout; leftover `extension.py` bulk split |
| **RB.13 Scenarios and fleet sizing** | V8 02, 03, 16, 19, 27; arch 120–124 | Scenario runner, metrics and evidence records; sizing towards the candidate scale only after validation, with the approach agreed with the owner then |

## 5 How the two phase schemes line up
| Arch milestone (124) | Version 8 step (12) | RB steps |
|---|---|---|
| 1 Environment and source release | 1A Environment and interfaces | RB.1–RB.3 |
| 2 One complete retail journey | 1B One vehicle of each type | RB.4–RB.6 |
| 3 Customer ordering and bulk | (beside 1B–1C) | RB.11 |
| 4 Concurrent warehouse operation | 1C Small mixed fleet, 1D charging | RB.7, RB.8 |
| 5 Recovery and handover | 1D disruptions, 1E sizing | RB.9, RB.13 |
Version 8 phases 2–4 and the architecture deck's future scope (125) stay out of this plan; the timed endpoints of RB.3 are where they
will plug in.
