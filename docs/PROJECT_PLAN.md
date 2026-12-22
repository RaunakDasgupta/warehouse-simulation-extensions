# Project plan: two weeks to a working five-vehicle fleet (14–24 Dec 2026)

Same deliverables as `Phase1_Project_Plan.docx` and `Phase1_Weekly_Deliverables.xlsx` (rewritten 2026-12-22 by the Phase 1 sections of the decks: completed work in week 1, pending in week 2). Progress lives in `STATUS.md`. Platform: Windows 11, Isaac Sim 6.0.1, ROS 2 Jazzy with
Zenoh, Nav2 with MPPI.

## Goal

A digital twin of the five-vehicle warehouse (2 forklift AGVs, 2 carton AMRs, 1 trolley AMR), driven by the storefront: all four
journeys live with five vehicles under one traffic authority, fair and deadlock-free, then the acceptance run on 24 Dec.
Live faults are fixed one at a time: stop, fix, resume from there.

## Week 1 (14–20 December): completed

| Section | Deliverable | What it means | Status | Done | Comment | Deck slides |
|---|---|---|---|---|---|---|
| Environment and interfaces (step 1A) | **Warehouse scene, map and five vehicles ready** | The warehouse opens in Isaac Sim with 2 AGVs, 2 carton AMRs and 1 trolley AMR on one map. | Completed | 15 Dec | Start-up check passed on the workstation | Layout 11, 21 |
| Environment and interfaces (step 1A) | **Separate pick-up and drop-off points** | Each AGV has its own place to load and unload; pallets arrive on two conveyors. | Completed | 17 Dec | Pallets take turns between the two conveyors | Layout 21, 26 |
| Robot movement (step 1B) | **AGV movement** | Both AGVs drive forward and in reverse, and go straight in and out of the pallet ports. | Completed | 15 Dec | Both AGVs moved pallets in Isaac Sim on 17 Dec | Layout 11, 12 |
| Robot movement (step 1B) | **AMR movement** | The two carton AMRs and the trolley AMR find their own way with ROS 2 Nav2. | Completed | 14 Dec | All three AMRs did jobs in Isaac Sim on 17 Dec | Layout 11, 12 |
| Fleet management and policies (step 1C) | **Job assignment** | Each job goes to a free vehicle of the right type with enough battery. Urgent and long-waiting jobs go first. | Completed | 14 Dec | One job per vehicle at a time | Layout 15 |
| Fleet management and policies (step 1C) | **Traffic policies** | A vehicle reserves its path before moving. One vehicle per junction, longest wait first, no overtaking. | Completed | 17 Dec | Every rule has an automated test | Layout 15 |
| Fleet management and policies (step 1C) | **Step-aside for blocked vehicles** | A parked vehicle moves out of the way, and a job waits until its pick-up point is clear. | Completed | 17 Dec | Worked in the Isaac Sim run on 17 Dec | Layout 15 |
| Orders, stock and stations | **Storefront orders drive the warehouse** | An order placed in the shop becomes warehouse work, and the shop shows its progress. | Completed | 16 Dec | Shop owns orders; extensions own warehouse work | Architecture 6, 21-23 |
| Orders, stock and stations | **One database for warehouse stock and jobs** | Stock, loads and jobs are saved in the store's database and survive a restart. | Completed | 17 Dec | Added all necessary tables to the DB | Architecture 21, 65 |
| Monitoring and screens | **One operator window** | Setup, orders, fleet, stations and logs are tabs in one window. | Completed | 11 Dec | FMS and WMS are tabs in one extension | Architecture 18, 74 |
| Monitoring and screens | **RViz view with robot cameras** | RViz shows the map, every vehicle and the front cameras of the three AMRs. | Completed | 17 Dec | Opened on the workstation with all three camera feeds | Layout 11 |
| Testing and acceptance (step 1E) | **Full order flow outside Isaac Sim** | Orders run from pick-up to dispatch with all five vehicles in a test simulator. | Completed | 17 Dec | 22 loads and 2 replenishments delivered without a fault | Layout 12, 19 |

## Week 2 (21–24 December): pending

| Section | Deliverable | What it means | Status | Due | Comment | Deck slides |
|---|---|---|---|---|---|---|
| Environment and interfaces (step 1A) | **All warehouse points reachable** | Every pick-up, drop-off, waiting and charging place in the deck is listed and can be reached. | WIP | 23 Dec | List and scene check built; some places are not in the 3D scene, so existing equipment stands in | Layout 21, 24-26 |
| Environment and interfaces (step 1A) | **Route planning screens** | Draw a route, check it, save it and make it active from the Simulator window. | WIP | 23 Dec | Screens built; new routes must be activated and checked in Isaac Sim | Architecture 74-86 |
| Robot movement (step 1B) | **AGV on fixed routes** | AGVs follow set lanes, dock slowly, and return to their waiting place after a job. | WIP | 23 Dec | Built; one pallet order and the return completed in the test simulator; Isaac Sim run left | Layout 7, 16 |
| Robot movement (step 1B) | **Carton AMR in its own lanes** | The storefront order decides the cartons: up to four travel together to packing. The AMR stays in its lanes and returns. | WIP | 23 Dec | Built; one order completed in the test simulator; Isaac Sim run left | Layout 8, 16 |
| Robot movement (step 1B) | **Trolley AMR loop** | Take a full trolley from sorting to dispatch and bring an empty one back. | Not started | 23 Dec | Basic trolley move already works; the full loop is left | Layout 9, 16 |
| Fleet management and policies (step 1C) | **Safe load handover** | Every load is requested, reserved, moved and confirmed in the same six steps, and never moved twice. | WIP | 23 Dec | Built and tested; Isaac Sim run left | Layout 14 |
| Fleet management and policies (step 1C) | **Policies tab with on/off switches** | Show order priority, blocked-path and safety rules in the Simulator window, each with a switch. | Not started | 23 Dec | Rules work and are shown today; the switches are left | Layout 15 |
| Fleet management and policies (step 1C) | **All vehicles working together** | Five vehicles run live storefront orders with no collision and no deadlock. | WIP | 24 Dec | All five drove on 17 Dec, but the run reached its time limit; repeat after the new movement work | Layout 12, 15 |
| Orders, stock and stations | **Station timing and full buffers** | Stations take time to process. A full station blocks delivery and a missing load blocks pick-up. | WIP | 23 Dec | Station logic built; still to be connected to the live system | Layout 13 |
| Orders, stock and stations | **Cancellations and returns with vehicles** | A cancelled order is stopped or returned, and stock is corrected once. | WIP | 24 Dec | Order and stock rules built; test with moving vehicles left | Architecture 10-13, 90 |
| Charging and disruptions (step 1D) | **Charging** | Vehicles ask for a charger below 30%, go back to work at 80%, and take no new job below 20%. | WIP | 24 Dec | Battery limits set; charger booking and queues left | Layout 17 |
| Charging and disruptions (step 1D) | **Blocked routes, faults and crossings** | Vehicles stop, wait or take another route, and continue safely after a fault. | Not started | 24 Dec | Laser scanner is off because it crashes Isaac Sim 6.0.1 | Layout 10, 18 |
| Testing and acceptance (step 1E) | **Vehicle and docking measurements** | Measure each vehicle's size, speed and docking accuracy in Isaac Sim. | WIP | 24 Dec | Simulation speed measured; vehicle sizes are still estimates | Layout 16, 27 |
| Testing and acceptance (step 1E) | **Acceptance run and results** | 60 minutes with five vehicles, then a pass, partial or fail result for each deliverable. | Not started | 24 Dec | Needs all items above | Layout 19, Architecture 88-89 |
| Testing and acceptance (step 1E) | **Fleet size test** | Compare 50%, 100% and 150% of the planned demand to choose the number of vehicles. | Not started | 24 Dec | Starts after the acceptance run; likely to move past 24 Dec | Layout 12, 16 |

## Task numbers used in STATUS.md (plan of 14 Dec)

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
| W2.1 | 21 Dec | Fixed, validated forklift paths in the route revision | Forklifts drive the lanes; curvature ≤ 0.5 m⁻¹ |
| W2.2 | 21 Dec | Every Nav2 stack sees the other vehicles (no lidar in Isaac 6.0.1) | An AMR stack sees a parked AGV |
| W2.3 | 22 Dec | AMR rerouting; fleet-wide deadlock detection and recovery | A forced circular wait is resolved or held with a reason |
| W2.4 | 22 Dec | Entry only with exit space; release only after full clearance | No grant without exit space; no release at approach |
| W2.5 | 23 Dec | Precise docking (XY ≤ 0.03 m, yaw ≤ 2°) | Dock measured per vehicle and port |
| W2.6 | 23 Dec | Retail, bulk, replenishment and trolley journeys live | Each journey confirmed; ledger reconciles |
| W2.7 | 24 Dec | 60-minute five-vehicle run with performance measurements | ≥ 100 legs, zero violations; RTF, VRAM, FMS p95 recorded |
| W2.8 | 24 Dec | Acceptance evidence for sign-off | Pass, partial or fail for every scope row |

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
| L.1 | Charging with the charger handshake |
| L.2 | Restart recovery with grants and loads intact |
| L.3 | Continuing a carried load after a stop |
| L.4 | Fault runs: blocked route, docking failure, lost feedback |
| L.5 | Cancellation and returns with vehicles |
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
