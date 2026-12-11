# Project plan: from built slices to a working five-vehicle fleet

Plan date: 2026-12-11. Delivery target: 2026-12-24 (timeline deck). Nothing in this plan is implemented yet.
Inputs: `END_TO_END_FLOW.md` (steps E0–E15), `ROUTING_DESIGN.md` (designs A and B), the 2026-12-10 code audit.

## Goal

One retail order, one bulk pallet, one replenishment and one trolley run complete **live**, end to end, with all five vehicles,
AGVs on fixed optimized paths and AMRs on dynamic routes, then the S11 qualification run.

## Ordering principle

Fix what blocks every journey first (handoffs), then make it run where we can test it (platform), then routing, then the live
qualification. Each phase ends with an observable exit check; nothing starts on top of an unproven step (deck slide 90).

## Phase 0: unblock the handoff chain (1 day) — E10, E11

| # | Task | Files | Exit check |
|---|---|---|---|
| 0.1 | Confirm placement after the worker's `arrived`/`done`/`idle` burst: add `Movement.placed`, look at all jobs in "At destination", "Finishing", "Delivered to approach" | `fleet_operations.py`, `extension.py` `_handoffs`, `_placed` | New test feeds the real event order in one poll and sees one placement call |
| 0.2 | Mark the source released only after the departure call succeeds; retry on failure | `extension.py` `_release`, `_poll_slot` | Test: refused departure → retried after cooldown, vehicle not released |
| 0.3 | Retry failed mission-status updates | `extension.py` `_mission_progress` | Test: failed PATCH → sent again next tick |
| 0.4 | Guard manual handoff buttons while a ledger call is in flight | `extension.py` `_confirm` | Test: second call refused with a message |
| 0.5 | ~~Delete unused `fleet_worker.run`; decide on `charge_orders`~~ Done: run deleted, charge_orders kept for 4.6 | `fleet_worker.py`, `fleet_scheduler.py` | All suites green |

## Phase 0b: storefront simulation API (blocker, size unknown) — E0, E5–E13

The extensions call ~20 `/simulation/*` endpoints (runs + epoch, slots, loads, transports, returns, missions, route
revisions, reconciliation). The GitHub `storefront-backend` (last push 2026-11-19) has none of them, and `storefront-frontend`
has no warehouse pages. HANDOVER reports 31/31 API race cases passed, so a newer copy likely exists on the workstation.

| # | Task | Exit check |
|---|---|---|
| 0b.1 | ~~Locate the workstation copy~~ not used: built anew (0b.2) | — |
| 0b.2 | If it does not exist: build the endpoints `warehouse_wms/client.py` calls, contract from `client.py` + `tools/acceptance` | `tools/acceptance` race pack 31/31 |
| 0b.3 | Frontend: order status view showing the warehouse step (the WMS tab's `fulfillment_steps`) | Customer sees "Packing", "Ready for dispatch" |

## Phase 1: run on the target platform (1 day) — E0, E4

| # | Task | Exit check |
|---|---|---|
| 1.1 | ~~Decide the live platform~~ Decided: Windows workstation + Jazzy (2026-12-11) | Done |
| 1.2 | ~~Linux port of `process.py`~~ Not needed (Windows) | — |
| 1.3 | Bring up Isaac Sim + ROS 2 Jazzy + Zenoh + storefront on the chosen host; rerun Gate 0 | Gate 0 `verified: true` on that host |
| 1.4 | AMR stack startup stall: try fewer Nav2 servers (planner + controller + map only) or one composed container per vehicle | All 5 stacks `running` within 60 s of Start |
| 1.5 | First live run of persistent FMS workers | Each worker reaches `ready` once; a job runs without new discovery |

## Phase 2: fixed optimized AGV paths (3 days) — ROUTING_DESIGN §4

| # | Task | Exit check |
|---|---|---|
| 2.1 | Search over (node, heading, gear) with time + turn + junction + gear-change cost (pure function in `route_network.py`) | Unit test: optimal on hand-built graphs; within 1 % of brute force |
| 2.2 | Radius-based fillets (R ≥ 2.0 m) and port approach straights; Smac Hybrid-A* fallback offline for tight corners | Curvature ≤ 0.5 m⁻¹ at every sample |
| 2.3 | Loaded rectangular footprint sweep against the distance transform; validation issue names the corner | Validation fails on a known-tight corner, passes on the real draft |
| 2.4 | Speed profile per sample | Profile respects edge limit, lateral accel, port ramp |
| 2.5 | Store `{mission, start} → path` table in the revision; FMS looks up, never free-plans AGVs | Revision hash changes with any geometry edit; missing entry blocks assignment with a reason |
| 2.6 | MPPI Ackermann for forklifts, reverse allowed on validated edges (ROUTING_DESIGN §6) | Live: AGV_01 runs BulkToOutbound with cross-track p95 ≤ 0.10 m |

## Phase 3: dynamic AMR routing (3 days) — ROUTING_DESIGN §5

| # | Task | Exit check |
|---|---|---|
| 3.1 | Congestion-aware edge cost from held/queued resources and measured hold times | Unit test: held junction raises cost by the expected wait |
| 3.2 | k-best routes (Yen, k = 3) and reroute at holding points after a wait threshold | Scripted test: reroute taken when cheaper, wait kept when cheaper |
| 3.3 | Route ETA for vehicle selection (replace straight-line distance) | Scheduler test picks lower-ETA vehicle |
| 3.4 | Wait-for graph cycle detection and resolution (reroute, retreat, or hold) | Forced circular wait resolved or held within one tick |
| 3.5 | Fleet-pose obstacle source per Nav2 stack (other robots' footprints as `PointCloud2`) + obstacle layer | AMR stack sees a parked AGV in its local costmap |
| 3.6 | Keepout mask from the route revision; MPPI DiffDrive for AMRs with reverse; trolley footprint polygon | AMR avoids a moving obstacle and stays inside its lane corridor |

## Phase 4: journeys live (3 days) — E6–E13

| # | Task | Exit check |
|---|---|---|
| 4.1 | Retail order live: both legs, packing, shipping receipt | Order "ready for dispatch"; same carton prim/ID throughout |
| 4.2 | Bulk: 2 pallets with both AGVs | Both staged at `OUTBOUND_PALLET` |
| 4.3 | Replenishment from INBOUND and from ASRS | Accepted at `STINGRAY_IN`; abort/accept exclusive |
| 4.4 | Trolley run | Placed at `TROLLEY_STAGING`, AMR departs |
| 4.5 | Docking to the S11 targets (XY ≤ 0.03 m, yaw ≤ 2°) with a final-approach controller (Nav2 docking server non-charging dock or graceful controller) | Dock measurements recorded per vehicle/port |
| 4.6 | Charging: call `fleet_scheduler.charge_orders` from the FMS tick, send low idle vehicles to a free dock, charger handshake in stations | Low-battery idle AMR docks, charges to `charge_to`, leaves |

## Phase 5: robustness and qualification (2 days + run time) — E14, E15

| # | Task | Exit check |
|---|---|---|
| 5.1 | Durable FMS queue and grants (persist through the storefront) | Restart resumes from RecoveryHold with grants intact |
| 5.2 | Lidar: retry with Isaac 6.1 / a different sensor config; or document as Phase 2 | Decision recorded |
| 5.3 | 60-minute five-vehicle run with the dry-run harness | ≥ 100 vehicle legs, zero invariant violations |
| 5.4 | RTF, VRAM, FMS decision p95 measurements | Recorded in HANDOVER |
| 5.5 | Owner sign-off pack | Owner named; evidence attached |

## Risks

| Risk | Effect | Mitigation |
|---|---|---|
| ROS discovery slow under load | Workers/stacks time out | Persistent workers (built); fewer Nav2 nodes; Zenoh router checks |
| Lidar crash in Isaac 6.0.1 | No obstacle sensing | Fleet-pose obstacle source (3.5); retest on 6.1 |
| Real-time factor ~0.2 | Long test runs; timeouts in wall time | Keep all timers on sim time; budget run time |
| Storefront `/simulation/*` API not in the GitHub storefront-backend | Nothing runs end to end | Find the workstation copy or build it (Phase 0b) |
| Estimated loaded radii | Routes may be infeasible or unsafe | Measure envelopes in commissioning; rectangular sweep (2.3) |
| 13 working days left | Not all phases fit | Phases 0, 1, 2, 4.1–4.2 are the minimum credible demo |

## Definition of done for this plan

All S01–S11 acceptance criteria that `END_TO_END_FLOW.md` marks 🔴 are either ✅ with evidence or explicitly deferred with an
owner's agreement.
