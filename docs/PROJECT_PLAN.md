# Project plan: two weeks to a working five-vehicle fleet (14–24 Dec 2026)

Same plan as `Phase1_Project_Plan.docx`. Progress lives in `STATUS.md`. Platform: Windows 11, Isaac Sim 6.0.1, ROS 2 Jazzy with
Zenoh, Nav2 with MPPI.

## Goal

A digital twin of the five-vehicle warehouse (2 forklift AGVs, 2 carton AMRs, 1 trolley AMR), driven by the storefront: all four
journeys live with five vehicles under one traffic authority, fair and deadlock-free, then the acceptance run on 24 Dec.
Live faults are fixed one at a time: stop, fix, resume from there.

## Week 1 (14–20 Dec): fleet runtime, traffic policies and first live runs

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

### Key deliverables, week 1

Status on 17 Dec 2026: ✅ done · 🔄 in progress · ⬜ planned. Task list with acceptance criteria and subtasks: `Phase1_Weekly_Deliverables.xlsx`.

Planned for week 1:
- ✅ W1.1 Gate 0 passed on the workstation
- ✅ W1.2 Five Nav2 stacks start and answer (level 3b); a stack runs only while its vehicle has work
- ✅ W1.3 MPPI and reversing for every vehicle; all four journeys reach their ports with real Nav2
- ✅ W1.4 Traffic policies, each covered by FMS tests (149 pass)
- ✅ W1.5 Step-aside and pickup-clear rule; two vehicles blocking each other are resolved by a hand-back
- ✅ W1.6 Order-to-dispatch outside Isaac: 22 loads and 2 replenishments delivered with no fault (17 Dec)
- 🔄 W1.7 Level 4 dry run in Isaac, to pass by 20 Dec: run 6 drove all five vehicles with no fault but ran out of time
- 🔄 W1.8 Real-time factor known (about 0.2×); vehicle sizes still estimates, to measure by 20 Dec

Added during week 1 (owner requests):
- ✅ WS Warehouse state in the extensions (WS.1–WS.5): thin order API, warehouse ledger, order sync, shop cleanup
- ✅ W1.9 One database: the warehouse ledger lives in the store's database
- ✅ W1.10 One repository for the extensions, storefront backend and storefront frontend
- ✅ W1.11 Off-Isaac fleet rehearsal on the Mac with real Nav2, run before every push
- ✅ W1.12 Dry run brief readable from a photo; dry run gives all five vehicles work
- ✅ W1.13 Faster missions: higher speeds; a grant gives back the corridor already driven
- ✅ W1.14 Separate pick-up and drop-off places for both forklifts, pallets at two ASRS conveyors, two carton loops

To finish this week (by 20 Dec):
- ✅ W1.15 Shorter hold after a hand-back: at least 15 s (was 60 s), until the other vehicle has its grant
- ⬜ W1.16 Second waiting place per port
- ⬜ W1.17 Policies tab in the Simulator window: order priority, blocked paths, safety, each with an on/off switch

## Week 2 (21–24 Dec): fleet-wide end-to-end navigation and acceptance run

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

### Key deliverables, week 2

Status on 17 Dec 2026: ✅ done · 🔄 in progress · ⬜ planned. Task list with acceptance criteria and subtasks: `Phase1_Weekly_Deliverables.xlsx`.

- ⬜ W2.9 Reserve only the next stretch of a path (the largest wait left: junctions held for a whole trip)
- ⬜ W1.7 Level 5 live run with five vehicles and the storefront (moved from week 1: needs the level 4 pass)
- ⬜ W2.1 Forklifts drive fixed, validated lanes (today Nav2 plans their paths freely)
- ⬜ W2.2 Every Nav2 stack sees the other vehicles
- 🔄 W2.3 Deadlock recovery: mutual blocks and chained step-asides resolved; fleet-wide circular waits open
- ⬜ W2.4 Entry only with exit space; release only after full clearance
- ⬜ W2.5 Precise docking, measured per vehicle and port
- 🔄 W2.6 All four journeys work outside Isaac; to confirm live in Isaac with a reconciled ledger
- ⬜ W2.7 60-minute five-vehicle run with performance measurements
- ⬜ W2.8 Acceptance evidence for sign-off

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
