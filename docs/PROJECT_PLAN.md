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

## Definition of done

Every W1 and W2 exit check has evidence from the workstation, or is reported as partial in W2.8. L rows stay open, never passed.
