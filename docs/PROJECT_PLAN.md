# Project plan: two weeks to a working five-vehicle fleet (14–24 Dec 2026)

Same main deliverables as `Phase1_Project_Plan.docx` (the plan of 17 Dec, brought up to date on 22 Dec), same tasks as `Phase1_Weekly_Deliverables.xlsx` (2026-12-22: six main deliverables per week, by the Phase 1 sections of the decks, written for the Windows workstation). Progress lives in `STATUS.md`. Platform: Windows 11, Isaac Sim 6.0.1, ROS 2 Jazzy with
Zenoh, Nav2 with MPPI.

## Goal

A digital twin of the five-vehicle warehouse (2 forklift AGVs, 2 carton AMRs, 1 trolley AMR), driven by the storefront: all four
journeys live with five vehicles under one traffic authority, fair and deadlock-free, then the acceptance run on 24 Dec.
Live faults are fixed one at a time: stop, fix, resume from there.

## Week 1 (14–20 December): completed

| # | Deliverable | Category | Task | Status | Done | Comment |
|---|---|---|---|---|---|---|
| 1.1 | **Windows workstation and warehouse scene** | Environment (step 1A) | Set up Isaac Sim, ROS 2 and the database on Windows | Completed | 15 Dec | Start-up check passed |
| 1.2 | **Windows workstation and warehouse scene** | Environment (step 1A) | Load the warehouse with its map and five vehicles | Completed | 15 Dec | 2 AGVs, 2 carton AMRs and 1 trolley AMR |
| 1.3 | **Windows workstation and warehouse scene** | Environment (step 1A) | Separate pick-up and drop-off points | Completed | 17 Dec | Pallets take turns between two conveyors |
| 2.1 | **AGV movement** | Robot movement (step 1B) | Drive forward and in reverse | Completed | 15 Dec | Vehicle movement active |
| 2.2 | **AGV movement** | Robot movement (step 1B) | Go straight in and out of the pallet ports | Completed | 15 Dec | Includes reversing out after a pick-up |
| 2.3 | **AGV movement** | Robot movement (step 1B) | Move pallets in Isaac Sim | Completed | 17 Dec | Both AGVs delivered pallets on 17 Dec |
| 3.1 | **AMR movement** | Robot movement (step 1B) | Start Nav2 navigation for each AMR | Completed | 15 Dec | Nav2 active |
| 3.2 | **AMR movement** | Robot movement (step 1B) | Carry cartons with the two carton AMRs | Completed | 17 Dec | Cartons reached packing and shipping on 17 Dec |
| 3.3 | **AMR movement** | Robot movement (step 1B) | Move the trolley with the trolley AMR | Completed | 17 Dec | Trolley delivered on 17 Dec |
| 4.1 | **Fleet management and traffic policies** | Fleet management (step 1C) | Give each job to a suitable free vehicle | Completed | 14 Dec | Checks vehicle type, battery, priority and waiting time |
| 4.2 | **Fleet management and traffic policies** | Fleet management (step 1C) | Reserve the path before moving | Completed | 17 Dec | One vehicle per junction, longest wait first, no overtaking |
| 4.3 | **Fleet management and traffic policies** | Fleet management (step 1C) | Move parked vehicles out of the way | Completed | 17 Dec | A job also waits until its pick-up point is clear |
| 4.4 | **Fleet management and traffic policies** | Fleet management (step 1C) | First run with all five vehicles | Completed | 17 Dec | All five worked without a fault; stopped at the 45-minute limit |
| 5.1 | **Storefront orders and warehouse database** | Orders and stock | Turn shop orders into warehouse jobs | Completed | 16 Dec | Order link built; live run with the shop is in week 2 |
| 5.2 | **Storefront orders and warehouse database** | Orders and stock | Keep stock, loads and jobs in the store's database | Completed | 17 Dec | Added all necessary tables to the DB |
| 6.1 | **Operator window and RViz cameras** | Monitoring and screens | One window for setup, orders, fleet, stations and logs | Completed | 11 Dec | FMS and WMS are tabs in one extension |
| 6.2 | **Operator window and RViz cameras** | Monitoring and screens | RViz view with the map and all vehicles | Completed | 17 Dec | Opens by itself when navigation starts |
| 6.3 | **Operator window and RViz cameras** | Monitoring and screens | Front cameras of the three AMRs in RViz | Completed | 17 Dec | All three camera feeds shown |

## Week 2 (21–24 December): in progress

| # | Deliverable | Category | Task | Status | Due | Comment |
|---|---|---|---|---|---|---|
| 1.1 | **Warehouse points and route planning** | Environment (step 1A) | List and check every pick-up, drop-off, waiting and charging place | WIP | 23 Dec | List built; existing equipment stands in for missing places |
| 1.2 | **Warehouse points and route planning** | Environment (step 1A) | Draw, check, save and activate routes in the Simulator window | WIP | 23 Dec | Screens built; new routes still to be activated on Windows |
| 2.1 | **AGV on fixed routes** | Robot movement (step 1B) | Follow set lanes and slow down in curves | WIP | 23 Dec | Built; Windows run left |
| 2.2 | **AGV on fixed routes** | Robot movement (step 1B) | Dock slowly and return to the waiting place | WIP | 23 Dec | Built; Windows run left |
| 3.1 | **Carton and trolley AMR routes** | Robot movement (step 1B) | Carry up to four cartons together, set by the storefront order | WIP | 23 Dec | Built; Windows run left |
| 3.2 | **Carton and trolley AMR routes** | Robot movement (step 1B) | Keep the carton AMRs in their own lanes and bring them back | WIP | 23 Dec | Built; Windows run left |
| 3.3 | **Carton and trolley AMR routes** | Robot movement (step 1B) | Take a full trolley to dispatch and bring an empty one back | Not started | 23 Dec | Simple trolley delivery worked in week 1 |
| 4.1 | **All vehicles working together** | Fleet management (step 1C) | Policies tab with on/off switches | Not started | 23 Dec | Rules work and are shown; the switches are left |
| 4.2 | **All vehicles working together** | Fleet management (step 1C) | Safe load handover: reserve, move, confirm | WIP | 23 Dec | Built; Windows run left |
| 4.3 | **All vehicles working together** | Fleet management (step 1C) | Stop deliveries when a station is full | WIP | 23 Dec | Station logic built; to be connected to the live system |
| 4.4 | **All vehicles working together** | Fleet management (step 1C) | Cancellations and returns with vehicles | WIP | 24 Dec | Order and stock rules built; test with vehicles left |
| 4.5 | **All vehicles working together** | Fleet management (step 1C) | Run live storefront orders with five vehicles | Not started | 24 Dec | No collision and no deadlock allowed |
| 5.1 | **Charging and disruptions** | Charging and disruptions (step 1D) | Charge below 30%, return at 80%, no new job below 20% | WIP | 24 Dec | Battery limits set; charger booking left |
| 5.2 | **Charging and disruptions** | Charging and disruptions (step 1D) | Handle blocked routes, vehicle faults and crossings | Not started | 24 Dec | Laser scanner is off because it crashes Isaac Sim 6.0.1 |
| 6.1 | **Testing and acceptance** | Testing and acceptance (step 1E) | Measure vehicle size, speed and docking accuracy | WIP | 24 Dec | Simulation speed measured; sizes are still estimates |
| 6.2 | **Testing and acceptance** | Testing and acceptance (step 1E) | 60-minute run with five vehicles and a result for each deliverable | Not started | 24 Dec | Needs the deliverables above |
| 6.3 | **Testing and acceptance** | Testing and acceptance (step 1E) | Compare 50%, 100% and 150% demand to choose the fleet size | Not started | 24 Dec | Likely to move past 24 Dec |

## Task numbers used in STATUS.md (plan of 14 Dec; week 2 days and rows W2.9–W2.11 updated 22 Dec)

| # | Task | Exit check |
|---|---|---|
| W1.1 | Pass Gate 0 on the workstation | Gate 0 `verified: true` |
| W1.2 | Start five Nav2 stacks, one per vehicle, on one map | `WINDOWS_TEST.md` level 3b passes |
| W1.3 | MPPI and reversing for all vehicles; straight moves out of and into pallet ports | Every mission type reaches its port |
| W1.4 | Traffic policies: whole-path grants, longest wait first, no overtaking, no wait timeout | FMS tests cover each rule |
| W1.5 | Step-aside for parked vehicles; jobs wait until their pickup is clear | FMS tests; no deadlock in W1.6 |
| W1.6 | Full order-to-dispatch flow outside Isaac with physics vehicles | Every order dispatched, every transport accepted |
| W1.7 | Dry run and live run in Isaac Sim; fix each fault and resume | Level 4 `"finished": true`, `"problems": []`; level 5 with five vehicles |
| W1.8 | Measure the real-time factor; commission each vehicle's size, turning and speed | `"rtf"` recorded; measured values in the scene |

| # | Day | Task | Exit check |
|---|---|---|---|
| W2.1 | 23 Dec | Fixed, validated forklift paths in the route revision | Forklifts drive the lanes; curvature ≤ 0.5 m⁻¹ |
| W2.2 | 24 Dec | Every Nav2 stack sees the other vehicles (no lidar in Isaac 6.0.1) | An AMR stack sees a parked AGV |
| W2.3 | 24 Dec | AMR rerouting; fleet-wide deadlock detection and recovery | A forced circular wait is resolved or held with a reason |
| W2.4 | 24 Dec | Entry only with exit space; release only after full clearance | No grant without exit space; no release at approach |
| W2.5 | 24 Dec | Measure vehicle sizes and docking accuracy (XY ≤ 0.03 m, yaw ≤ 2°) | Size measured per vehicle; dock measured per vehicle and port |
| W2.6 | 24 Dec | Retail, bulk, replenishment and trolley journeys live | Each journey confirmed; ledger reconciles |
| W2.7 | 24 Dec | 60-minute five-vehicle run with performance measurements | ≥ 100 legs, zero violations; RTF, VRAM, FMS p95 recorded |
| W2.8 | 24 Dec | Acceptance evidence for sign-off | Pass, partial or fail for every scope row |
| W2.9 | 24 Dec | Charging: charge below 30%, return at 80%, no new job below 20% (was L.1) | Each vehicle charges and returns to work at the set limits |
| W2.10 | 24 Dec | Fault runs: blocked route, docking failure, lost feedback (was L.4) | Vehicles stop, wait or reroute, then continue safely |
| W2.11 | 24 Dec | Cancellation and returns with vehicles (was L.5) | Order stopped or returned; stock corrected once |

## Warehouse state moves into the extensions (WS, owner 2026-12-16; WS.1–WS.5 built, the WS.4 dry run not yet run)

The storefront keeps orders, what the customer sees, cancellation, returns and sellable stock. Everything the warehouse does moves
into the extensions. Today the shop's `/simulation` API (about 30 endpoints, `app/services/warehouse.py`, 811 lines, in the shop's
Postgres) runs:
- runs and epochs;
- the mission queue;
- port slots and load states;
- route revisions;
- transports, returns handling and bay-level stock;
- journeys, reconciliation and the side-effect log.

Checkout also creates the warehouse's load and mission rows, and cancellation reads their states. The architecture deck already places
WMS in `warehouse.wms` (slide 4).

**Thin order API** (storefront; every call idempotent, the mission bearer token as now):

| Call | Purpose |
|---|---|
| `GET /simulation/orders?since=<cursor>` | New and changed orders: lines (SKU, qty), channel, commitment, step, return requests |
| `POST /simulation/orders/{code}/accept` | Warehouse takes the order: `open` → `accepted`; 409 if already cancelled |
| `POST /simulation/orders/{code}/commit` | At pickup: `accepted` → `committed`; 409 if cancelling (the one cancel/pickup race point) |
| `POST /simulation/orders/{code}/progress` | `step` only goes up: Preparing, Packed, Ready for dispatch |
| `POST /simulation/orders/{code}/cancelled` | Warehouse has discarded the load of a `cancelling` order: shop restocks, order `cancelled` |
| `POST /simulation/returns/{code}/outcome` | Accepted or rejected after inspection: shop restocks and refunds |
| `POST /simulation/stock/receipts` | Units that became sellable (accepted replenishment) |

**Cancellation.** If the warehouse has not yet accepted the order, the shop cancels it at once (accept and cancel are both
compare-and-set). Once accepted, a cancel makes it `cancelling`. The warehouse then discards its load and confirms, or wins at
`commit` and the shop refuses the cancel.

**In the extensions.** A Kit-free `warehouse_wms/ledger.py` holds the moved logic. It keeps the same methods `WmsClient` has
today, so callers barely change. It stores state in its own PostgreSQL database on the workstation (`warehouse_ledger` on the same server as the shop, never the shop's database; `WAREHOUSE_LEDGER_URL`), so it survives an Isaac crash. Kit's pip installs the driver (`psycopg[binary]`). Calls go through
the executor, never the Kit thread. Bay stock starts from the inventory CSV.

| # | Task | Exit check |
|---|---|---|
| WS.1 | Thin order API in `storefront/backend`, beside the old routes | Backend tests for each call, the accept/commit/cancel races and idempotent retries |
| WS.2 | `ledger.py`: slots, loads, missions, runs and epochs, routes, transports, returns handling, bay stock, journeys, effects | The backend's warehouse tests ported and passing against PostgreSQL |
| WS.3 | Order sync in `warehouse.wms` behind one order source, chosen by `/exts/warehouse.wms/orderSource`: `storefront` (the thin API) or `scenario` (a local orders file with timed cancellations and returns, replacing the shop's demo seeding). The source creates loads and missions; cancellations and returns flow both ways | Checkout to discard and checkout to `commit` pass off-Isaac with both sources |
| WS.4 | FMS, Stations and Simulator use the ledger. The dry run uses the `scenario` source: `run.py` creates a scratch ledger database on the workstation's PostgreSQL (as it does a scratch shop database today) but no longer needs the storefront database or API (it still runs from the backend's Python, for the Postgres credentials in its `.env`) | fms, stations, simulator suites pass; a dry run on the workstation with Isaac, Zenoh, PostgreSQL and the extensions only (no storefront) |
| WS.5 | Remove the old warehouse routes, tables and checkout rows from the shop; project rule: storefront owns orders, extensions own warehouse state | Shop suite passes; no `/simulation` call outside the thin API |

Estimate: three to four working days. W1.7 dry runs continued on the old launcher until WS.4: their faults are in vehicles and Nav2,
not in the ledger. Since WS.4 (`run.py --source scenario`, the default), W1.7's level 4 dry run takes its orders from the extension (`scenario`) and needs no storefront backend (PostgreSQL stays, for the ledger). The brief,
logs and exit check (`"finished": true`, `"problems": []`) stay the same. Level 5, the live run, uses the `storefront` source, so the
thin API is proved end to end.
Decision for the owner: start WS now and accept a later W2 schedule, or after W1.7 passes.

## Operator workspace per the approved wireframe (OP, owner 2026-12-17; OP.1–OP.7 built off Isaac the same day)

The architecture deck's wireframe walkthrough (slides 74–87: S00, R01, R02A, R02B, R02, R03, R04, R04B, R05, R06, R07, R08) is
the operator UI to build, and slides 88, 89, 120 and 121 are the acceptance the extension must follow. Gaps found on 17 Dec:
five top tabs instead of eight; no Setup side navigation; no saved setups; routes exist only as one hand-authored network (no
named routes, no in-UI editing); validation reports codes, not the five check groups with a located, fixable issue; activation
needs the whole fleet idle instead of holding only the affected area; no activation event or guided route test.

| # | Task | Exit check |
|---|---|---|
| OP.1 | Five top tabs: Setup, Orders & inventory, Fleet, Stations, Run & results. Setup side navigation: Overview, Assets & points, Inventory sources, Routes, Traffic profiles, Configurations; status chips (setup, active graph, vehicles) and the saved-setup footer. S00 vehicle table with live state | Every current page reachable; Kit load test |
| OP.2 | Saved setups (configurations) in the ledger: number, route revision, traffic profile; reload restores them and never reseeds inventory | Ledger tests |
| OP.3 | Named routes in the network (R01): New, Modify, Duplicate, Delete (blocked while occupied or referenced), Import, Export; every edit makes a draft revision | Route tests |
| OP.4 | Route editor (R02A–R03): endpoints by access point (approach and dock pose), holding point placement with the loaded footprint, geometry on a schematic map, rules (vehicle and load profile, direction, maximum loaded speed, conflict resource); guide overlay in the session layer, excluded from occupancy | Route tests |
| OP.5 | Validation (R04–R05): five check groups; each issue located, with Fix in editor; loaded turn radius required against available; result bound to the candidate, profile and map; an edit clears it | Route tests |
| OP.6 | Save is not activation (R06). Activation request (R07): the FMS holds new grants into the affected areas and waits for full footprint clear, reservations released and state reconciled; cancel keeps the saved revision. Activation (R08) is a recorded event; running jobs keep their path; guided route test per allowed loaded profile | FMS and ledger tests; Mac run |
| OP.7 | Acceptance matrix (slides 88, 89, 120, 121): each row mapped to code, test and evidence; gaps fixed or listed | `docs/ACCEPTANCE_MATRIX.md` |

## Rebuild around the decks (owner 2026-12-21)
The architecture deck and the Version 8 layout deck are the source of truth; the code is rebuilt around them in steps RB.1–RB.13: each robot type first, then all together, grouped by the
Phase 1 steps 1A–1E: see `REBUILD_PLAN.md`.

## After 24 Dec

| # | Task |
|---|---|
| L.2 | Restart recovery with grants and loads intact |
| L.3 | Continuing a carried load after a stop |
| L.6 | Lidar (Isaac Sim 6.1) and Unbox transfer (Phase 2) |

## Risks

| Risk | Mitigation |
|---|---|
| Week 2 has four days of unbuilt work | Fix live faults first; a shorter W2.7 run is reported as partial |
| Real-time factor ~0.2 | Fastest render setting (W1.8); timers on simulation time |
| ROS discovery stalls | Staggered launch; restart Zenoh before a run |
| No lidar in Isaac 6.0.1 | Shared vehicle positions (W2.2) |
| Physics tested outside Isaac | Nothing accepted on off-Isaac evidence |
| WS moves 800 lines of ledger logic before 24 Dec | Same method names, backend tests ported first, old routes removed only after a dry run passes on the ledger |

## Definition of done

Every W1 and W2 exit check has evidence from the workstation, or is reported as partial in W2.8. L rows stay open, never passed.
