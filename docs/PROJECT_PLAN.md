# Project plan: two weeks to a working five-vehicle fleet (14–24 Dec 2026)

Plan date: 2026-12-15. Delivery target: 2026-12-24 (timeline deck). Same plan as `Phase1_Project_Plan.docx`; progress is kept in
`STATUS.md`, not here. Inputs: the timeline, scope-status and architecture decks (`docs/source/*_text.md`), the scope workbook,
`END_TO_END_FLOW.md`, `ROUTING_DESIGN.md`.

## Goal

All four journeys (retail, bulk, replenishment, trolley) run **live in Isaac Sim** with all five vehicles under one traffic authority,
forklifts on validated fixed paths and AMRs inside permitted lanes, followed by the 60-minute acceptance run on 24 Dec.

## Ordering principle

Fleet-wide end-to-end navigation first: the vehicles must move every journey without conflicts, starvation or deadlock before charging,
restart recovery, faults and returns. Each row ends with an observable exit check; nothing starts on top of an unproven step (deck slide 90).
Live faults are fixed one at a time: stop, fix, resume from there.

## Week 1 (14–20 Dec): fleet runtime, traffic policies and first live runs

| # | Task | Exit check |
|---|---|---|
| W1.1 | Gate 0 on the Windows workstation: storefront API, ROS 2 bridge, AGV_01 wheel control | Gate 0 `verified: true` on the workstation |
| W1.2 | One Nav2 stack per vehicle on one map, launched 6 s apart | `WINDOWS_TEST.md` level 3b: all five costmaps answer, `last_step` "Activating planner_server" |
| W1.3 | MPPI for every vehicle; reversing; 3 m straight back-out of a pallet port and a straight run-in (ROUTING_DESIGN §6) | Every mission type drives to its port without a cusp stall |
| W1.4 | Fleet traffic policy: whole-path grants with capacity-one junctions; longest wait first, no overtaking (TR-10, TR-12); no time limit on a grant wait (TR-21); a parked vehicle steps aside; a job waits until its pickup is clear; a free AMR path ends on its goal | FMS tests cover each rule; full flow (W1.5) without interlock or deadlock |
| W1.5 | Full order-to-dispatch flow outside Isaac with physics vehicles, resumable on one database | Every order dispatched, every transport accepted |
| W1.6 | `WINDOWS_TEST.md` level 4: dry run in Isaac Sim | `dryrun-summary.json`: `"finished": true`, `"problems": []` |
| W1.7 | `WINDOWS_TEST.md` level 5: all five vehicles live in the Isaac window | Each worker reaches `ready` once; every vehicle completes a job |
| W1.8 | Real-time factor with the viewport on, off and headless | `"rtf"` of each recorded; test setting chosen |
| W1.9 | Commission each vehicle: loaded radius, forklift turning radius and braking, AMR cruise speed (deck slide 113) | Measured values in the scene; Nav2 settings follow them |

## Week 2 (21–24 Dec): fleet-wide end-to-end navigation and acceptance run

| # | Day | Task | Exit check |
|---|---|---|---|
| W2.1 | 21 Dec | Forklift fixed path table: search over (node, heading, gear), fillets R ≥ 2.0 m, loaded footprint sweep, speed profile, table stored in the route revision (ROUTING_DESIGN §4) | Curvature ≤ 0.5 m⁻¹ everywhere; a missing entry blocks assignment with a reason; forklifts drive the lanes again |
| W2.2 | 21 Dec | Fleet-pose obstacle source in every Nav2 stack (the lidar crashes Isaac 6.0.1) | An AMR stack sees a parked AGV in its local costmap |
| W2.3 | 22 Dec | AMR routing inside permitted lanes: congestion-aware cost, reroute at holding points (ROUTING_DESIGN §5) | Scripted test: reroute taken when cheaper, wait kept when cheaper |
| W2.4 | 22 Dec | Wait-for graph: detect any circular wait; resolve by step-aside or retreat, else hold with a reason (slide 100) | A forced circular wait is resolved or held within one tick |
| W2.5 | 22 Dec | Entry only with exit space (TR-08); release only after the whole vehicle and load clear (TR-14, slide 102) | Tests: no grant without exit space; no release at approach |
| W2.6 | 23 Dec | Final docking approach to the S11 targets (XY ≤ 0.03 m, yaw ≤ 2°) | Dock measurements recorded per vehicle and port |
| W2.7 | 23 Dec | Retail, bulk, replenishment and trolley journeys live with five vehicles | Each reaches its confirmed outcome; ledger reconciles |
| W2.8 | 24 Dec | 60-minute five-vehicle run; RTF, VRAM headroom, FMS decision p95, docking accuracy | ≥ 100 legs, zero invariant violations; figures recorded in HANDOVER |
| W2.9 | 24 Dec | Acceptance evidence pack | Pass, partial or fail stated for every scope row |

## After 24 Dec (reported as partial in W2.9)

| # | Task |
|---|---|
| L.1 | Charging: low idle vehicles to a free dock, charger handshake (TR-20; `fleet_scheduler.charge_orders`) |
| L.2 | Durable FMS queue and grants; restart enters RecoveryHold with grants and loads intact (TR-23) |
| L.3 | Continue a load that was on a vehicle when its job or Isaac stopped |
| L.4 | Recover an AMR stopped more than 3 m from a lane node |
| L.5 | Fault runs with vehicles: blocked route, docking failure, lost feedback, full destination (slide 120) |
| L.6 | Cancellation and returns through Stingray and decanting, driven by vehicles |
| L.7 | Customer return screen; separate customer and operator login |
| L.8 | Lidar, once Isaac Sim 6.1 fixes the crash |
| L.9 | Unbox carton-to-trolley transfer (Phase 2, slide 125) |

## Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Week 2 has four working days, each with unbuilt work | A live fault this week pushes W2.8 past 24 Dec | Fix W1.6–W1.7 faults first; W2.8 may shrink to a shorter run, reported as partial |
| Real-time factor ~0.2 | One journey takes many real minutes; the 60-minute run costs hours | W1.8 picks the fastest setting; all timers on simulation time |
| ROS discovery slow or stalled | Stacks or workers hang | Staggered launch, Zenoh router restart before a run (level 3b) |
| Lidar crash in Isaac 6.0.1 | No obstacle sensing | Fleet-pose obstacle source (W2.2) |
| Estimated loaded radii | Paths infeasible or unsafe | Commissioning (W1.9); footprint sweep (W2.1) |
| Physics tests ran outside Isaac | Isaac may behave differently | Every live fault fixed and resumed; nothing accepted on off-Isaac evidence |

## Definition of done

Every W1 and W2 exit check has evidence from the workstation, or is reported as partial in the W2.9 pack with its reason. L rows are
named as open, never marked passed.
