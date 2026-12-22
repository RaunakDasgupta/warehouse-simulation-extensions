# Routing design: fixed optimized paths for AGVs, dynamic routing for AMRs

Status: proposal, 2026-12-10. Not implemented. Read with `END_TO_END_FLOW.md` (steps E2, E7, E8, E9).

## 1. What the deck asks for

| Topic | Requirement | Slide |
|---|---|---|
| Forklift AGVs | "Validated guided routes. Respect loaded turning, reverse and clearance limits." A feasible, curvature-continuous path with a speed profile, tracked by pure pursuit on the real articulation pose. Nav2 is not required for AGVs. | 34, 40, 58 |
| AMRs | Nav2 inside the FMS-granted corridor; local obstacle avoidance respects traffic and one-way rules. Suggested: Smac Lattice planner + Regulated Pure Pursuit, keepout filters, Collision Monitor as an extra stop layer. Lock Jazzy parameters. | 34, 57 |
| Route compiler | Occupancy map proposes free space; compile into a lane DiGraph with legal turn transitions and conflict resources; **Dijkstra cost = travel time + turn cost + congestion**; profile and map revision bound to every route. | 55 |
| Scheduler | Route intent is not permission. All required resources or none; next segment waits at a validated holding point; wait-for graph and cycle check; validated reroute or retreat, otherwise operator hold. | 56, 100 |
| Rules | TR-02 one-way, TR-05 lowest speed limit, TR-07 capacity one, TR-08 exit space, TR-15 AMR replanning stays in permitted space, TR-16 AGVs wait or use approved alternatives, TR-22 reversing only where validated. | 107, 108 |

So the split the user asked for matches the frozen design: **AGVs never improvise**; **AMRs may reroute, but only over permitted lanes, and only avoid obstacles locally inside their grant.**

## 2. What exists today

- `extensions/warehouse.fms/warehouse_fms/route_network.py`: lane graph (nodes: port, dock, junction, holding, via; edges with roles,
  one-way flag, capacity-one resource), validation, and `route()` = Dijkstra by **length only**. `_smooth_nodes` cuts sharp
  corners by **angle** (pallet ≤ 70°), not by turning radius.
- `route_generator.py`: draft from the occupancy map (A* on a distance-transform grid, simplification, holding points).
- `fleet_console.plan_routes` → `plan_legs`: two legs (vehicle→source, source→destination). With an active revision the worker
  sends the polyline to Nav2 `FollowPath` (`fleet_worker.authored`); without one Nav2 plans freely (`planner_id="GridBased"`).
- Nav2 per vehicle (`extensions/warehouse.vehicles/config/fleet_nav2_launch.py`): AMRs only: planner `GridBased` = Smac 2D,
  controller MPPI DiffDrive (`config/nav2.yaml`). Pallet AGVs drive guided legs without Nav2 since 2026-12-22 (RB.4). Local costmap has only an
  inflation layer plus, on AMRs since 2026-12-22, an obstacle layer on `scan` (ray casts from Kit; the lidar itself is off); map → odom is a static transform (ground-truth pose, no AMCL).
- `fleet_traffic.py`: capacity-one grants on the actual path corridor (0.5 m cells, radius + 0.6 m tracking margin).

## 3. Nav2 findings that matter (checked 2026-12-10)

| Feature | Fact | Fits |
|---|---|---|
| Distro | Project is pinned to **ROS 2 Jazzy** (pixi `jazzy_ws`, deck slide 57). Newer Nav2: **Kilted** (June 2025), **Lyrical** (Aug 2026). | Stay on Jazzy for Phase 1. |
| Route Server `nav2_route` | Route search over a predefined GeoJSON graph; `ComputeRoute` / `ComputeAndTrackRoute` return a sparse route plus a dense `nav_msgs/Path` (`path_density` 0.05 m) for the Controller Server. Edge scorers: `DistanceScorer`, `TimeScorer` (`abs_speed_limit`, `abs_time_taken`), `PenaltyScorer`, `SemanticScorer`, `CostmapScorer`, `StartPoseOrientationScorer`/`GoalOrientationScorer`, `DynamicEdgesScorer` (close or re-cost edges at runtime via `route_server/<name>/adjust_edges`, explicitly for "edges in use by other robots"). Operations: `AdjustSpeedLimit`, `CollisionMonitor` (marks blocked edges, reroutes), `TimeMarker`, `ReroutingService`, `TriggerEvent`. Official notes say **Kilted is the first release**; the Jazzy API site also documents it. | Same concepts as our lane graph. **Verify** `ros2 pkg list \| grep nav2_route` in the pixi env before depending on it. Our own graph stays the source of truth either way. |
| Smac Hybrid-A* | `motion_model_for_search` DUBIN / REEDS_SHEPP; `minimum_turning_radius` (default 0.4; also the smoother's curvature limit); `reverse_penalty` 2.0 (Reeds-Shepp only); `non_straight_penalty` 1.2; `cost_penalty` 2.0; `analytic_expansion_ratio` 3.5; `cache_obstacle_heuristic` (up to 40× faster replans on static maps). Tuning guide: use for Ackermann / car-like robots. | Forklift AGVs (offline lane smoothing and fallback). |
| Smac Lattice | Precomputed minimum control sets (`lattice_filepath`; generator script in the package); turning radius set in the control set; `allow_reverse_expansion`. Tuning guide: non-circular differential / omni / arbitrary robots. | AMRs carrying a trolley (non-circular footprint). |
| MPPI | `motion_model` DiffDrive / Omni / Ackermann; `batch_size` 1000, `time_steps` 56, `model_dt` 0.05; critics incl. `ObstaclesCritic` or `CostCritic`, `PathAlignCritic`, `PathFollowCritic`, `PreferForwardCritic`, `TwirlingCritic`. Docs: avoids dynamic obstacles "very fluidly"; lower obstacle weight lets PathAlign allow deviation. Tuning guide: "highly recommended" for any robot type. Kilted: ~45 % faster. | AMR controller (dynamic obstacles). |
| Regulated Pure Pursuit | `use_velocity_scaled_lookahead_dist`, `use_regulated_linear_velocity_scaling` (curvature), `use_cost_regulated_linear_velocity_scaling`, `regulated_linear_scaling_min_radius`, `allow_reversing` (exclusive with `use_rotate_to_heading`), `use_collision_detection`. Docs: follows paths better than any other pure-pursuit variant. | AGV fixed-path tracking (matches slide 40). |
| Docking server | Handles charging docks **and non-charging locations "such as the end of a conveyor belt or a pallet"**; `SimpleChargingDock` / `SimpleNonChargingDock`; staging pose (`staging_x_offset`); `dock_backwards`; `docking_threshold` 0.05. Kilted adds static-infrastructure docking. | Final approach to ports (dock targets 0.03 m / 2°). |
| Keepout + speed filters | Costmap filter masks keep robots out of zones and set per-zone speed limits. | Keep AMRs inside permitted lanes (TR-15); per-zone limits (TR-05). |
| Collision Monitor | Polygons with `stop`, `slowdown`, `limit`, `approach`; sources scan / pointcloud / range / polygon; stops if a source times out. | Extra stop layer once a sensor or fleet-pose source exists. |

Sources: docs.nav2.org/jazzy configuration guides for Smac Hybrid, Smac Lattice, MPPI, Regulated Pure Pursuit, Graceful
controller, Docking server, Collision Monitor, and the Tuning guide; api.nav2.org/nav2-jazzy `nav2_route` README;
Lyrical configuring_route_server; Discourse "Nav2 Kilted release" and "Nav2 Lyrical release key features".

## 4. Design A: fixed optimized paths for the forklift AGVs

Goal: every pallet mission drives a **pre-computed, validated, versioned** path. No online global planning. Blocked → wait at
a holding point (TR-16), never improvise.

1. **Lane graph for the pallet role.** Use the existing revision, filtered to edges whose `roles` include `pallet`. Add per-edge
   `speed_limit` (m/s) and a `direction` where aisles must be one-way for forklifts.
2. **Optimal lane sequence per mission, computed once per revision.** For every (start node, mission) pair (start = each port,
   charge dock and holding point an AGV can stop at), run Dijkstra on a **turn-expanded graph** (state = (node, incoming edge)),
   cost = `length / speed_limit` + `turn_cost(angle)` + `junction_penalty` + `gear_change_cost` (reverse allowed on validated edges, §6). This is the slide 55 cost
   without the congestion term, because fixed routes must not change with traffic.
3. **Geometry: curvature-feasible path.** Replace the angle-based corner cut with circular fillets of radius ≥ R_min (2.0 m
   pallet, from `TURNING_RADIUS`), plus straight approach segments of ≥ 1 vehicle length into each port so the final heading is
   reached before docking. Where a fillet does not fit, run Smac Hybrid-A* (DUBIN, `minimum_turning_radius` 2.0) between the
   two lane endpoints once, offline, and store its result as that corner's geometry.
4. **Clearance proof.** Sweep the loaded footprint (rectangle, not a disc) along the final geometry against the distance
   transform already built in `route_generator.Clearance`; fail validation with the exact corner if any sample has clearance below
   half the loaded width plus margin. This replaces today's disc-radius check (which forced 1.94 m estimates).
5. **Speed profile.** Per sample: v = min(edge limit, sqrt(a_lat_max · R), approach ramp to 0.2 m/s within 2 m of a port).
6. **Freeze and version.** Store the table `{mission, start_node} → {lane_ids, dense_poses, speeds, resources, hash}` inside the
   route revision. The FMS only looks up a path; a missing entry is an assignment-time error, not a fallback to free planning.
7. **Tracking.** Send the dense path to Nav2 `FollowPath` with Regulated Pure Pursuit (`allow_reversing` false,
   `use_rotate_to_heading` false because the forklift cannot spin, `use_regulated_linear_velocity_scaling` true,
   `regulated_linear_scaling_min_radius` ≈ 2.0, `use_velocity_scaled_lookahead_dist` true). This keeps today's worker protocol.
8. **Traffic.** Grants are requested per resource along the fixed path (junction, narrow lane) and include the exit space after
   the resource; the AGV stops at the holding point before an ungranted resource.

**Success criteria (AGV)**
- 100 % of pallet missions from every reachable start have a fixed path in the active revision; validation lists none missing.
- Every path: curvature ≤ 1/2.0 m⁻¹ everywhere; loaded swept clearance ≥ margin at every sample; ends at the port approach pose
  within 0.05 m and 2°.
- Path cost within 1 % of the turn-expanded Dijkstra optimum (unit test).
- Live: cross-track error p95 ≤ 0.10 m, heading error at port ≤ 2°, zero corridor breaches, zero replans.
- Same mission + start → byte-identical path hash across runs.

## 5. Design B: dynamic routing for the AMRs

Goal: AMRs choose the **fastest permitted route given current traffic**, re-route when blocked, and avoid moving obstacles
locally **without leaving their granted corridor** (TR-15).

Two layers:

**Layer 1: FMS graph routing (strategic, every assignment and every holding point).**
- Graph: lanes permitted for the role (`carton`, `trolley`), turn-expanded as in Design A.
- Cost per edge = `length / speed` + `turn_cost` + **congestion**: expected wait at each junction/lane resource =
  (vehicles holding it + vehicles queued for it) × mean hold time measured from past grants (the deck's `TimeMarker` idea),
  + a large penalty for edges inside another vehicle's active grant corridor, + ∞ for closed edges.
- Use the vehicle's current path to estimate ETA for assignment (deck slide 27 asks for lowest route ETA, today straight-line).
- **Reroute triggers:** waiting at a holding point longer than `REROUTE_AFTER` (e.g. 8 s, same as `YIELD_AFTER_SECONDS`);
  an edge reported blocked (worker failure on that edge, or step-aside impossible); an edge closed by the operator. Reroute only
  from a holding point or node, never mid-lane, and only to a route whose first resource can be granted now.
- **Alternatives:** keep the k = 3 best loopless routes (Yen) so a reroute is a lookup, not a search.
- **Deadlock:** build the wait-for graph from "vehicle → resource it waits for → holder"; on a cycle, the lowest-priority
  vehicle in the cycle reroutes or retreats to its last holding point; if neither is possible, operator hold (slides 56, 100).

**Layer 2: Nav2 local motion (tactical, inside the grant).**
- Global plan inside the corridor: send the dense lane path, as today, so the AMR follows the lane centerline by default.
- Controller: **MPPI** (`motion_model` DiffDrive; `PathAlignCritic` + `PathFollowCritic` keep it on the lane; `CostCritic` for
  obstacles) instead of RPP for AMRs, because it handles moving obstacles smoothly while staying close to the path.
- Keep the AMR inside permitted space: a **keepout filter mask** generated from the route revision (lanes buffered by their
  width are free, everything else keepout), plus the FMS corridor-breach interlock that already exists.
- Done differently on 2026-12-22 (`REBUILD_LOG.md`, "Obstacle detection"): one scan per vehicle holds the other vehicles and loose objects.
  First idea, not built: until the lidar works, publish every other vehicle's live footprint (from the FMS live field) as a
  `PointCloud2` per stack and add an obstacle layer that reads it. When the lidar works, add the scan as a second source.
- Trolley AMR: footprint polygon of the trolley (not `robot_radius`), Smac Lattice control set if a free-plan fallback is needed.
- Collision Monitor: built on 2026-12-22 with one `approach` circle of the loaded vehicle's size on `scan` (AMRs only). First idea: `slowdown` and
  `stop` polygons; a stop polygon would also hold a vehicle that drives away from what it stands beside.

**Success criteria (AMR)**
- Route choice: in a scripted congestion test (one junction held), the AMR takes the alternative when its ETA is lower, and
  waits when waiting is cheaper; decisions logged with both costs.
- Planning time p95 < 100 ms for Layer 1 on the 75-node graph (FMS decision target).
- Zero entries into ungranted resources; zero corridor breaches; zero keepout entries.
- Moving-obstacle test: an obstacle crossing the lane causes slowdown/stop and resume within the corridor, no interlock.
- Deadlock test: a forced circular wait is detected within one FMS tick and resolved by reroute/retreat or held with a reason.
- Throughput: with 3 AMRs on retail + trolley legs, mean leg time with dynamic routing ≤ fixed-shortest routing (A/B replay).

## 6. Decisions (confirmed by the owner 2026-12-11)

1. **Platform:** Windows 11 workstation, Isaac Sim 6.0.1. `process.py` stays Windows-only; no Linux port.
2. **ROS:** ROS 2 Jazzy via pixi + Zenoh. Use `nav2_route` only if present in the Jazzy env; the FMS route table does not depend on it.
3. **Reversing allowed for AGVs and AMRs.**
   - Route edges carry a `direction` (`forward`, `reverse`, `both`); a reverse segment must be validated like any other (TR-22).
   - AGV route search is over (node, heading, gear); a gear change costs `gear_change_cost` and only happens at a node.
   - Offline fallback planner: Smac Hybrid-A* `REEDS_SHEPP` (`reverse_penalty` 2.0, `change_penalty` 0.0 → tune), not `DUBIN`.
   - AMR global planner: Smac Lattice with `allow_reverse_expansion: true`.
4. **Controller: MPPI for every vehicle** (replaces Regulated Pure Pursuit). **Superseded for AGVs on 2026-12-21** (owner: go with the decks,
   architecture slide 51 and Version 8 slide 11): pallet AGVs use a guided route-graph controller with docking (project path tracking on the
   AGV graph, step RB.4 of `REBUILD_PLAN.md`); carton and trolley AMRs keep Nav2 inside their corridors. The forklift lines below are history.
   - Forklifts: `motion_model: Ackermann` (`min_turning_r` 2.0 loaded), `vx_min` = −`vx_max`·0.5 (reverse allowed, slower),
     high `PathAlignCritic` / `PathFollowCritic` weights so the fixed path is followed, `PreferForwardCritic` kept but light,
     `CostCritic` for obstacles.
   - AMRs: `motion_model: DiffDrive`, `vx_min` −0.3, `PreferForwardCritic` light, `CostCritic`, `ObstaclesCritic` off.
   - Tracking targets unchanged (cross-track p95 ≤ 0.10 m AGV); MPPI needs a tuning session in the live scene.
