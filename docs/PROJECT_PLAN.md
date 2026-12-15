# Project plan: two weeks to a cuOpt-planned five-vehicle fleet (14–24 Dec 2026)

Same plan as `Phase1_Project_Plan.docx`. Progress lives in `STATUS.md`. Platform: Windows 11, Isaac Sim 6.0.1, ROS 2 Jazzy with
Zenoh, Nav2 with MPPI, NVIDIA cuOpt server in WSL2 on the same workstation.

## Goal

A digital twin of the five-vehicle warehouse (2 forklift AGVs, 2 carton AMRs, 1 trolley AMR), driven by the storefront: all four
journeys live with five vehicles, **cuOpt planning which vehicle does which job and in what order**, one traffic authority keeping
them fair and deadlock-free, then the acceptance run and a cuOpt fleet-sizing study on 24 Dec.
Live faults are fixed one at a time: stop, fix, resume from there.

## Who does what

| Layer | Owner | Why |
|---|---|---|
| Job assignment and sequencing, congestion replanning, fleet sizing | **cuOpt** | Fleet-wide optimisation over real travel times (today: greedy, straight-line distance) |
| Conflicts, junction grants, deadlock, exit space, clearance | FMS traffic rules | cuOpt plans assume vehicles never meet |
| Paths that fit each vehicle, path following, docking | Nav2 (Smac + MPPI) | cuOpt returns stop orders on a graph, not motion |
| Fallback when cuOpt is slow or down | Today's priority scheduler | Dispatch never waits on the solver |

## Week 1 (14–20 Dec): fleet runtime, traffic policies and the cuOpt planning layer

| # | Day | Task | Exit check |
|---|---|---|---|
| W1.1 | | Pass Gate 0 on the workstation | Gate 0 `verified: true` |
| W1.2 | | Start five Nav2 stacks, one per vehicle, on one map | `WINDOWS_TEST.md` level 3b passes |
| W1.3 | | MPPI and reversing for all vehicles; straight moves out of and into pallet ports | Every mission type reaches its port |
| W1.4 | | Traffic policies: whole-path grants, longest wait first, no overtaking, no wait timeout | FMS tests cover each rule |
| W1.5 | | Step-aside for parked vehicles; jobs wait until their pickup is clear | FMS tests; no deadlock in W1.6 |
| W1.6 | | Full order-to-dispatch flow outside Isaac with physics vehicles | Every order dispatched, every transport accepted |
| W1.7 | 16–18 Dec | Dry run and live run in Isaac Sim; fix each fault and resume | Level 4 `"finished": true`, `"problems": []`; level 5 with five vehicles |
| W1.8 | 18 Dec | Measure the real-time factor; commission each vehicle's size, turning and speed | `"rtf"` recorded; measured speeds feed cuOpt travel times |
| W1.9 | 16 Dec | cuOpt server in WSL2 on the workstation, reachable from Windows | `/cuopt/health` answers; VRAM with Isaac and cuOpt both running recorded |
| W1.10 | 17 Dec | Route network to cuOpt waypoint graphs, one per vehicle type, weighted by travel time | cuOpt and the FMS route search agree on every port-to-port time |
| W1.11 | 18–19 Dec | cuOpt job planner in the FMS: pickup-delivery pairs, role matching, priority as time windows, each vehicle starting where and when it frees up; solved off the Kit thread, applied only if the queue is unchanged; greedy fallback | Planner tests on recorded cuOpt answers; live solve on the workstation |
| W1.12 | 20 Dec | Replay one order stream through cuOpt and the greedy scheduler | Empty travel and lateness compared |

## Week 2 (21–24 Dec): fleet-wide navigation under cuOpt plans and acceptance run

| # | Day | Task | Exit check |
|---|---|---|---|
| W2.1 | 21 Dec | Fixed, validated forklift paths in the route revision; forklift cuOpt graph built from them | Forklifts drive the lanes; curvature ≤ 0.5 m⁻¹ |
| W2.2 | 21 Dec | Every Nav2 stack sees the other vehicles (no lidar in Isaac 6.0.1) | An AMR stack sees a parked AGV |
| W2.3 | 22 Dec | cuOpt replanning: busy, slow or closed lanes cost more and the queue is re-solved | A closed lane changes the plan within one solve |
| W2.4 | 22 Dec | Fleet-wide deadlock detection and recovery; entry only with exit space; release only after full clearance | A forced circular wait is resolved or held with a reason; no grant without exit space |
| W2.5 | 23 Dec | Precise docking (XY ≤ 0.03 m, yaw ≤ 2°) | Dock measured per vehicle and port |
| W2.6 | 23 Dec | Retail, bulk, replenishment and trolley journeys live, dispatched by cuOpt | Each journey confirmed; ledger reconciles |
| W2.7 | 24 Dec | 60-minute five-vehicle run under cuOpt with performance measurements | ≥ 100 legs, zero violations; RTF, VRAM, FMS p95, cuOpt solve p95 and fallback count recorded |
| W2.8 | 24 Dec | cuOpt fleet-sizing study: orders per hour against vehicles needed, on measured travel times | Fleet size and utilisation per order rate |
| W2.9 | 24 Dec | Acceptance evidence for sign-off | Pass, partial or fail for every scope row |

## After 24 Dec

| # | Task |
|---|---|
| L.1 | Charging planned by cuOpt as breaks at the chargers, with the charger handshake |
| L.2 | Restart recovery with grants and loads intact |
| L.3 | Continuing a carried load after a stop |
| L.4 | Fault runs: blocked route, docking failure, lost feedback |
| L.5 | Cancellation and returns with vehicles |
| L.6 | Lidar (RTX Lidar, Isaac Sim 6.1) and Unbox transfer (Phase 2) |
| L.7 | VDA 5050 interface (Isaac ROS Mission Client and Mission Dispatch) for real fleets |
| L.8 | nvblox obstacle maps from depth cameras (Isaac ROS, Linux) |
| L.9 | Mega Omniverse blueprint to scale the twin to larger fleets |

## NVIDIA stack

| Tool | Use | When |
|---|---|---|
| Isaac Sim 6.0.1 (PhysX, ROS 2 bridge, USD) | The twin | In use |
| cuOpt (self-hosted server) | Job planning, replanning, fleet sizing | W1.9–W2.8 |
| Isaac Sim headless mode | Real-time factor for long runs | W1.8 |
| RTX Lidar (Isaac Sim 6.1) | Obstacle sensing once the 6.0.1 crash is fixed | L.6 |
| Isaac ROS Mission Client / Mission Dispatch | VDA 5050 standard fleet interface; Jazzy, Ubuntu 24.04 or Jetson | L.7 |
| Isaac ROS nvblox | GPU obstacle maps from depth cameras; Linux only | L.8 |
| Mega Omniverse blueprint | Large-fleet twins with a VDA 5050 fleet manager; preview | L.9 |
| Not needed in Phase 1 | cuVSLAM (simulation gives exact poses), cuMotion (arms), Isaac Lab, Replicator, Cosmos (no learned perception) | |

## Risks

| Risk | Mitigation |
|---|---|
| Week 1 now carries the cuOpt layer next to the live Isaac runs | Planner code built on the Mac against recorded answers while the workstation runs W1.7 |
| No NVIDIA GPU on the development Mac | Real solves only on the workstation; tests use recorded cuOpt answers |
| cuOpt runs only on Linux or WSL2, beside Isaac on one GPU | VRAM measured in W1.9; cuOpt's GPU memory capped if needed |
| A solve takes seconds; FMS decisions must stay under 100 ms | Solve off the Kit thread; apply only if the queue is unchanged; greedy fallback |
| cuOpt plans ignore traffic between vehicles | Traffic rules keep authority; delays trigger a re-solve (W2.3) |
| Week 2 has four days of unbuilt work | Fix live faults first; a shorter W2.7 run is reported as partial |
| Real-time factor ~0.2 | Headless mode (W1.8); timers on simulation time |
| ROS discovery stalls | Staggered launch; restart Zenoh before a run |
| Physics tested outside Isaac | Nothing accepted on off-Isaac evidence |

## Definition of done

Every W1 and W2 exit check has evidence from the workstation, or is reported as partial in W2.9. L rows stay open, never passed.
