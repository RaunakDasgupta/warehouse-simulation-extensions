# Deck compliance: technical reference, slides 92–124

The architecture deck (`docs/source/Warehouse_Simulator_Architecture_and_Runtime.pptx`, text in `architecture_deck_text.md`) is the
primary source of truth (owner, 2026-12-21). Slide 92 splits the technical reference into four sections; this report checks the code
against each. Future scope (slide 125, Phase 2 Unbox) is left out. Checked by reading the code and config layers on 2026-12-21; nothing
here was run in Isaac. Row-level status for slides 93–108 is in `ACCEPTANCE_MATRIX.md`.

## Verdict per section
| Section (slide 92) | Slides | Verdict | Why |
|---|---|---|---|
| Interfaces and behavior | 93–100 | Partly reflected | The behaviors mostly exist, but under the project's own contracts, not the deck's: no `schema_version` / `checkout_id` / `run_id` / `catalog_revision`, no Accepted / Reserved / Queued split, station state is one `state` plus `blocked` instead of four dimensions, no general deadlock detection, no alternate destination or removal from service |
| Operational rules | 101–110 | Partly reflected; parameters not reflected | Source points, reservations, cutoffs and replenishment abort exist. The editable-parameter catalogue (109–110) does not: every limit is a constant in code, there are no profiles, no effective value or source shown, nothing recorded per run revision |
| Asset contracts | 111–119 | Not reflected | None of the deck's 38 USD property names exist, except `roles`, which the route layer uses with another meaning. The scene uses its own schema: `portRole`, `placementXform`, `roles`, `a`/`b`, `xy`, `points`, `oneWay`, `bounds` |
| Acceptance | 120–124 | Not reflected as gates | Tests are automated and off-Isaac. No per-revision evidence record (Pass / Fail / N/A, owner, threshold, measured result), no validator report that blocks Initialize |

## 1 Interfaces and behavior (93–100)
Detail in `ACCEPTANCE_MATRIX.md`, sections "Storefront API and checkout" and "FMS interfaces, completion and stations". Main gaps:
- **Checkout contract (94):** fields `schema_version`, `checkout_id`, `run_id`, `catalog_revision` missing (the payment `ref` stands in for
  `checkout_id`); no separate Reserved state; `201` and `order_id` rules not checked.
- **Customer status (95):** no state revision returned with tracking; paused / recovering behavior not defined.
- **FMS messages (96):** no approved alternate destination; no "remove vehicle from service"; resume is the run control only.
- **Vehicle evidence (97):** navigate, dock, lift, transfer and depart are not separate confirmed actions with tolerances; no departure pose.
- **Station state (98):** readiness (Ready / Disabled / Faulted / Recovery hold) and operation phase (Idle … Unresolved, with elapsed time
  and blocking reason) are missing; only occupancy and reservation exist.
- **Station profiles (99):** packing has a timer but no blocked-output handling; charger connection is not confirmed before charging.
- **Scheduler policies (100):** claims versus allocations, exclusive passage and fairness exist; since RB.7 (2026-12-22) also stretch-by-stretch grants that cannot lead into a deadlock and a wait-for graph.

## 2 Operational rules (101–110)
| Slides | Topic | Verdict |
|---|---|---|
| 101 | Loads only at approved sources | Reflected (`allowsNewLoad`, source roles, retries reuse IDs) |
| 102 | Reservations and release | Mostly reflected; pickup and delivery docking areas are not separate FMS resources |
| 103 | Docking and transfer handshake | Partly: approach pose and placement marker are separate; dock pose per vehicle profile, mount pose, departure pose and docked confirmation are missing |
| 104–106 | Cancellation, returns, bulk abort | Partly: ledger cutoffs, returns, quarantine and replenishment abort exist; `CANCELLATION_CUTOFF_REACHED`, `RecoveryInProgress`, return slot roles and AGV redirect are missing |
| 107–108 | TR-01 to TR-24 | 16 reflected (TR-10 and TR-24 since RB.7), 7 partly, 1 missing (TR-04 closures); TR-01 does not block Initialize |
| 109–110 | Editable parameters | Not reflected. 17 parameter groups (scenario identity, vehicle compatibility, route availability and geometry, movement limits, shared-space capacity, separation, admission, dispatch, queue fairness, route selection, station access, docking, battery, faults, scenario events, results) have no profile store. Today they are constants such as `CELL`, `TRACKING_MARGIN`, `PACK_SECONDS`, `DISPATCH_SECONDS`, the 30% battery floor and three docking retries |

## 3 Asset contracts (111–119)
What the deck requires and what the scene carries today:

| Slide | Deck contract (all `warehouse:`) | Today |
|---|---|---|
| 111 Common | `schemaVersion`, `assetTypeId`, `assetRevision`, `profileId`, `instanceId` on asset roots and placements | none |
| 112 Robot | `robotClass`, `referenceFrame`, `loadMount`, `driveJoints`, `steeringJoints`, `handlingJoints`, `navigationSensors` | `role`, `robot`, `rosNamespace`, `loadedRadius`, `batteryPercent`, `dispatchReady`, `physicsRig` |
| 114 Load | `loadClass`, `placementFrame`, `attachmentFrame`, `skuId`, runtime `loadId` | `templateKind`, `sizeMeters`, `placeholderGeometry`; `loadId` at runtime |
| 116 Station / access point | station: `stationId`, `stationType`, `accessPoints`; point: `accessPointId`, `slotId`, `roles` (`source_release` / `pickup` / `delivery` / `charge`), `station`, `trafficZone`, `loadPose`, `approachPose`, `departurePose`, `dockPoses`; charger `connectionFrame` | one port Xform per point: `portRole`, `system`, `station`, `placementXform`, `allowsNewLoad`, `dockingValidated`, `placementValidated`; the approach pose is the port itself |
| 118 Route | root `routeRevision`; node `nodeId` + Xform pose; edge `edgeId`, `fromNode` / `toNode` relationships, `direction` token, `profileId`, `geometry` relationship to a curve, `resources` relationship to zones; zone `zoneId`, `profileId`; guides generated, non-colliding, out of maps | nodes carry `kind`, `xy`, `port`; edges carry strings `a` / `b`, `points` array, `oneWay`, `roles`; resources carry `bounds`; width, speed and compatibility are not in profiles |
| 119 Environment | `layoutId`, `layoutRevision`, `mapProfileId`; metres, Z-up | `warehouse:map` asset on `/World/Fleet`; no layout identity |
| 113, 115, 117 | Robot, load and station acceptance gates with measured thresholds | Discover & Validate checks bindings; no thresholds or evidence |

Path following (owner, 2026-12-21): the forklifts plan their own paths with Smac Hybrid and only the AMRs follow authored lanes. The deck
(TR-02, TR-15, 118) and the project rule "AGVs follow their fixed path table" require both to follow the route graph. The owner will supply
the exact paths as a diagram; they become the route graph in the 118 schema.

## 4 Acceptance (120–124)
- **FMS (120), Vehicles (121), Stations (122):** the behaviors listed in `ACCEPTANCE_MATRIX.md`; none has Isaac evidence yet.
- **Evidence gates (113, 117, 123):** no evidence record per asset revision (gate, threshold, measured result, test scene, versions, owner,
  Pass / Fail / N/A). Run logs exist (`dryrun` JSONL, ledger journey events) but are not tied to gates.
- **Milestones (124):** 1 environment and source release, 2 one retail journey, 3 ordering and bulk, 4 concurrent operation, 5 recovery
  and handover. Milestones 1–3 run off Isaac; none is demonstrated in Isaac yet (W1.7 dry run pending).

## Proposed rebuild (superseded 2026-12-21 by `REBUILD_PLAN.md`, which merges these steps into one plan)
| Step | Deck slides | What changes | Size |
|---|---|---|---|
| DC.1 Route graph and path following | 118, 101, TR-02, TR-15 | Route layer rewritten in the 118 schema from the owner's path diagram; every vehicle, forklifts included, follows the graph exactly (FMS sends the polyline, Nav2 only tracks it); guides generated from the graph | Large; waits for the diagram |
| DC.2 Asset contract and validator | 111, 112, 114, 116, 119, 117 gate 1, TR-01 | Config layers migrated to the deck's names (station, access point, robot, load, environment); one validator report; Initialize blocked on any failure | Large |
| DC.3 Profiles and editable parameters | 109, 110 | Profile store in the ledger (defaults, overrides per level, units and ranges); code reads every limit from it; Setup → Traffic profiles shows effective value and source; each run records its profile revision | Large |
| DC.4 Station state and completion contracts | 97, 98, 102, 103, 117, 122 | Four station dimensions; navigate / dock / transfer / depart as confirmed actions with profile tolerances; departure pose; charger connection | Medium |
| DC.5 Traffic policies | 100, TR-04, TR-05, TR-10, TR-24 | Done in RB.7: wait-for-graph deadlock detection, following distance, every grant, wait and release recorded. Open: closures; lowest applicable speed limit | Medium |
| DC.6 Checkout and order contract | 93–96, 104–106 | Contract fields, Reserved state, cutoff code, state revision, RecoveryInProgress, alternate destination, removal from service | Medium |
| DC.7 Evidence gates | 113, 117, 120–123 | Evidence record per gate and asset revision, filled by tests and runs, exported with each run | Medium |

The target date is 2026-12-24. DC.1–DC.3 alone are more than three days of work; the owner decides which steps come first.
