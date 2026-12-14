# Status (update at the end of every step)

Last update: 2026-12-14. Phase 0 and 0b done on macOS. Next: **run `docs/WINDOWS_TEST.md` levels 1, 3 and 4 on the workstation**, then Phase 1.

## Works today (evidence: HANDOVER, tests on macOS 2026-12-10)
| Extension | Functional |
|---|---|
| simulator | Window with 8 tabs (Overview, WMS, FMS, Fleet, Logs, Setup, Loads and stations, Vehicles), scene load, Discover & Validate, commissioning, route author/validate/save, load spawn, run control |
| wms | Storefront HTTP client for all `/simulation/*` calls, WMS tab, order/fulfillment view |
| fms | Queue, priority/aging scheduler, destination reservation, capacity-one traffic grants, corridor interlocks, step-aside, persistent ROS workers, battery model |
| vehicles | Scoped controls, command gate, one Nav2 stack per vehicle (Smac Hybrid + RPP), map export, docking config |
| stations | Slot and transfer workflow rules |
| ui | Theme, widgets, tab hub |
Live: Gate 0 passed on the Windows workstation (API, ROS bridge, AGV_01 wheel motion). 31/31 API race cases.

## Broken or missing
| # | Item | Phase |
|---|---|---|
| 1–4 | ~~Handoff bugs~~ fixed 2026-12-11 (tests in `test_console_queue.py`); 0.5 done | 0 |
| 5 | ~~Storefront API~~ built; acceptance pack 31/31 ×9 runs and Gate 0 storefront probe PASS on PostgreSQL 16 (macOS). Not yet run on the Windows Postgres | 0b |
| 6 | AMR Nav2 stacks stall on startup | 1 |
| 7 | AGV fixed path table (reverse + MPPI Ackermann) | 2 |
| 8 | AMR dynamic routing (congestion, reroute, deadlock, MPPI DiffDrive) | 3 |
| 9 | No journey has run end to end live; docking accuracy unmeasured | 4 |
| 10 | Lidar disabled (Isaac 6.0.1 crash); FMS state not durable; no 60-min run | 5 |

## Step log
| Date | Step | Result |
|---|---|---|
| 2026-12-10 | Audit | 4 must-fix bugs found (rows 1–4) |
| 2026-12-11 | Flow, routing design, plan, graph, repo | Pushed to private repo |
| 2026-12-11 | Decisions: Windows, Jazzy, reverse for all, MPPI | Recorded in ROUTING_DESIGN §6 |
| 2026-12-11 | 0b: storefront simulation API | All endpoints `client.py` calls, in storefront-backend; same DB as the shop (the Windows workstation's Postgres, `DATABASE_URL`); `/simulation` needs `WAREHOUSE_MISSION_TOKEN` (503 without). Backend tests pass on SQLite and embedded Postgres. Frontend: order commitment + Cancel order. `run_pack.py` finds the backend via `STOREFRONT_BACKEND` |
| 2026-12-11 | 0.1–0.4 handoff fixes | Placement found after the arrived/done/idle burst (`Movement.placed`); departure releases the vehicle only after the ledger accepts; failed mission PATCH retried after cooldown; second handoff refused while one is in flight; activation no longer replays the last handoff. FMS 89 pass / 25 skip |
| 2026-12-11 | ROS test env | `tools/ros-test` (pixi + RoboStack Jazzy): the 25 rclpy/nav2_msgs tests run and pass on macOS; fms 114 pass, vehicles 267 pass + 6 Windows-only fails |
| 2026-12-11 | 0.5 | `fleet_worker.run` deleted (its steps live in the test helper `one_job`); `charge_orders` kept: charging is in scope (workbook), wiring it is plan row 4.6 |
| 2026-12-11 | 0b exit check | API contract aligned with the extensions found by running the tools: missions start `pending` and carry `cartonId` plus the simulator's last report; loads end `at_shipping` / `cancelled` and carry `missionStatus`; claim is compare-and-set. Acceptance pack 31/31 cases + 100 legs, 9 runs; Gate 0 storefront probe PASS; all extension suites green. Windows steps: `docs/WINDOWS_TEST.md` |
| 2026-12-11 | Test speed | Fleet cruise speed is a setting (`/exts/warehouse.vehicles/cruiseSpeed`, default 1.5, dry run 2.0) passed to each Nav2 stack; Carter graph limit raised to match if lower. Final approach slows from 1.5 m out to ≥0.25 m/s (was 3.5 m, 0.05 m/s); AMRs no longer crawl at 0.15 m/s in corners. Not verified live. A 10 min dry run is not reachable by speed alone (legs 270–300 m at ~0.2× RTF): needs RTF work |
| 2026-12-11 | Test speed | Dry run `--render on/off/headless` (default off: viewport not drawn) and `"rtf"` in the summary. Gain not measured yet: needs the three-way comparison in `docs/WINDOWS_TEST.md` level 4 |
| 2026-12-11 | Verify | All local suites green: backend 53 (SQLite) / 54 (Postgres), acceptance pack 31/31 ×3, Gate 0 storefront probe PASS, simulator 164, wms 8, stations 4, ui 32, fms 114, vehicles 268 (+6 Windows-only), frontend 66 + typecheck. Every Nav2 rewrite targets an existing key |
| 2026-12-11 | 1.4 (part) | Fleet stacks no longer start `behavior_server` and `bt_navigator` (the FMS only calls compute_path_to_pose and follow_path). Measured on macOS with real Nav2 Jazzy + rmw_zenoh, no Isaac: 5 stacks ACTIVE ~6 s after each launch, same as before the change; a trimmed stack plans a 140 m path. "Waiting for service map_server/get_state" reproduced only when ROS discovery is broken, not by load. Next: `WINDOWS_TEST.md` level 3b on the workstation |
| 2026-12-11 | Logs tab | Simulator **Logs** tab: warnings/errors from Kit's log (warehouse sources + every error), every Nav2 stack line that is a ROS WARN/ERROR or a known problem, stack failures, FMS interlocks/stops/queue blocks. Repeats fold with a count; 9 hint rules (discovery stall, stale TF, gate timeout, progress, planner, costmap, storefront down/token). Tests: ui 38, fms 115, vehicles 270. Not rendered yet (screenshot harness is Windows-only); Kit log hook signature unverified on Isaac 6.0.1 — if it differs the tab shows one warning saying so |
| 2026-12-11 | Tab order | Overview, WMS, FMS, Fleet, Logs, Setup, Loads and stations, Vehicles; window opens on Overview. Diagnostics removed: its URL and last load action head the Logs tab, run and station read errors now arrive as log rows. Loads and Stations merged (same ledger). Vehicles kept separate: it is the per-robot approve/commission panel, closer to Fleet than to loads |
| 2026-12-12 | Isaac-free mission test | Local test: real Nav2 + real FMS worker + stand-in vehicles. First whole missions driven anywhere: RetailToPacking 72 m in 37 s, TrolleyToStaging 143 m in 72 s, both stopped ≤ 0.19 m from the port. Fixed: the worker now waits for the planner and controller to be ACTIVE (it sent goals to a still-starting stack, which Nav2 rejects). Open: forklifts cannot leave a pallet port (forward-only planning, needs reversing, plan 2.6); AMRs that reverse into a port arrive facing the wrong way and stall (RPP cannot rotate in place with reversing on; MPPI plan 3.6, or turn reversing off for AMRs until then) |
| 2026-12-12 | Reversing check | Forklifts with reversing on (same local test): BulkToOutbound passes (147 m, 0.19 m, 2.4°); both STINGRAY_IN missions fail to plan. AMRs: the planner's path is right (1 m reverse out, short shuffles, 95 m forward), but Regulated Pure Pursuit chooses direction from where the path is relative to the vehicle, so after the shuffles it drove the whole leg backwards and could not turn at the goal. |
| 2026-12-12 | Reversing | AMRs: MPPI DiffDrive (reverse + turn on the spot) and Smac 2D planner; all three AMR missions pass (0.10–0.23 m, ≤ 8.5°), cruise ~1.2 m/s (MPPI speed tuning open). Forklifts: reversing on (owner decision); fixed the global costmap resolution (0.05 vs the 0.15 m planning map made Smac plan with a 3x turning circle, so STINGRAY_IN was unreachable). BulkToOutbound passes; both STINGRAY_IN missions stop short of the reverse-in turn with RPP or MPPI Ackermann (`--drive mppi-ackermann`, opt-in). Isaac needs `nav2_mppi_controller` in the Jazzy workspace |
| 2026-12-12 | Local physics test | Vehicles with mass, wheel friction and the Isaac topic and frame layout, walls from the planning map (off Isaac, not in this repo). AMRs: all three missions pass, matching the stand-in. Forklift: rocks at the first forward/reverse cusp and stops (RPP and MPPI); the stand-in hid this because it tracks commands exactly. Next: forklift cusp handling (plan 2.6) |
| 2026-12-12 | Forklift reversing | All six missions pass in the local physics test (not Isaac) on one version of the code; the three forklift ones passed again on a repeat run (82-107 s, 0.06-0.16 m). FMS worker: drives one direction at a time; backs 3 m straight out of a port; finishes with a 4-8 m straight run-in, picking the length that avoids short shuffles; straight parts are drawn and checked by Nav2 (`is_path_valid`), not planned (Smac's 5 degree heading steps turned them into shuffles); replans at most 5 times per leg, never more than 3 m from the granted path, never for authored routes; stops a vehicle that circles (Nav2's progress check does not see it); reports arrival only at standstill. RPP for forklifts: steers at 1.0-3.0 m ahead by speed (it was really using 0.6 m, which made it weave), brakes over speed^2/0.8. **Open:** heading at STINGRAY_IN is 7-19.5 degrees off against a 20 degree limit, too loose for a fork pickup; replans are not re-reported to the FMS; Isaac forklift's turning radius and braking not measured; authored routes not driven with physics; nothing here has run in Isaac yet. Reference repo (OYASIMRAJA1316 SLAM/DWB) reviewed: forward-only 0.4 m/s DWB + AMCL, only its progress-check values carried over |
| 2026-12-14 | Repo public, Isaac Sim only | Owner decision: the repo is public and holds only what runs in Isaac Sim. Unit tests, `tools/` (test environments) and off-Isaac test worlds are local to the development Mac and gitignored, as is the graphify HTML page |
