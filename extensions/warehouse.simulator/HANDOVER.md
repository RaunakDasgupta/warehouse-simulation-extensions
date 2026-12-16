# Warehouse simulator: handover and acceptance status

Status date 2026-12-08. **Phase 1 is not accepted.** The software slices are built and tested, Gate 0 passes on one workstation,
and the acceptance pack runs, but the five-vehicle live commissioning and the accountable owner's sign-off are still outstanding.
Nothing below is a sign-off.

## Running the system

1. PostgreSQL (the local no-admin server does not start by itself): `~\pgsql\bin\pg_ctl.exe -D ~\pgdata -l ~\pg.log start`.
2. Storefront API: `C:\warehouse-simulation-extensions\storefront\backend` (see its README), on **port 8001** (`fastapi run --port 8001`; port 8000 is taken by `momsmartclnt` on this PC and answers with an HTTPS redirect). Set `WAREHOUSE_MISSION_TOKEN`; the thin order API (`/simulation/orders` and friends) is closed without it.
   One database, the store's: set `WAREHOUSE_LEDGER_URL` where Isaac starts to the backend's `DATABASE_URL`; the warehouse ledger keeps its tables in the schema `warehouse` there (`docs/WINDOWS_TEST.md` level 5).
3. ROS: from `C:\IsaacSim-ros_workspaces\jazzy_ws`, `pixi run zenoh` (router) and `pixi run sim` (Isaac Sim with the ROS 2 bridge).
4. Enable the extensions in this folder: Simulator, WMS, FMS, Stations, Vehicles. Open `Final_Assembly.usd`.
5. Simulator window (the only window; WMS, FMS and Vehicles are its tabs): Discover & validate, Initialize run, then Start. Initialize Run commissions the
   fleet in simulation when no flag was set by hand; for real commissioning a vehicle is approved (`warehouse:dispatchReady`) after verification.

The full operating guide (who does what, the WMS and FMS usage, settings and troubleshooting) is in the
[Simulator README](README.md#running-the-fleet-wms-and-fms-operating-guide).

## Evidence tools (each writes to a new output folder; none touches the scene)

| What | Command (from this folder) | Notes |
|---|---|---|
| Input hashes | `python -B tools\gate0\baseline.py --capture FILE` / `--verify FILE` | 368 inputs, 19 version identifiers. |
| Gate 0 (hashes, PostgreSQL API, live wheel + odom/TF) | `python -B tools\gate0\run.py --baseline FILE --output NEWDIR` | Needs Isaac closed (6 GiB commit guard). About 100 s. |
| Wheel probe alone | `python -B tools\gate0\wheel_guard.py DIR\gate0-wheel.json` | Exit 0 and `verified: true` together. |
| Acceptance pack | `C:\warehouse-simulation-extensions\storefront\backend\venv\Scripts\python.exe -B tools\acceptance\run_pack.py --output NEWDIR --baseline FILE` | Disposable UTF-8 PostgreSQL, real loopback HTTP. About 20 s. |
| Loaded envelopes from geometry | `python -B tools\commissioning\envelopes.py` | Estimates only; see below. |
| Route draft | `python -B tools\routes\generate.py [--write]` | Regenerate when ports change. |
| UI screenshot (the one Simulator window, all eight tabs) | `python -B ..\warehouse.ui\tools\shoot.py tools\ui\sim_window.py OUT.png --enable omni.pip.compute` | Private Kit with a heartbeat watchdog (`--idle 25`, `--startup 60`). The harness uses sample WMS/FMS data. `shoot_live.py` (backend venv python, PostgreSQL running) shows the real WMS page against the real API. |

## Criterion status (workbook: work items 0-10; see `plan.md` for the full 74-item ledger)

| Criterion | Status | Evidence |
|---|---|---|
| Gate 0: bridge, real wheel motion and stop, API on PostgreSQL | Passed (technical) | Gate 0 run 04: joint 2.01 rad, 1.14 rad/s peak, stopped; chassis 0.325 m; `/agv_01/odom` and `/tf` agree. |
| 100 transport legs, zero invariant violations | **Not met** | 100 ledger-level legs through the slot API; no vehicle legs. |
| 20 cancellation/race/retry cases | Measured at API level | 31/31 passed with concurrent requests on PostgreSQL. Not run with live vehicles. |
| 60 minutes, all five vehicles | **Not run** | Needs commissioned vehicles. |
| RTF >= 0.9, VRAM headroom >= 15% | **Not run** | Needs the five-vehicle live scene. |
| Checkout p95 < 1 s | Measured: met | p95 about 19 ms on this workstation (loopback, local PostgreSQL). |
| FMS decision p95 < 100 ms from durable input | Measured: met, with a caveat | About 34 ms reading loads and slots then deciding. The FMS queue is in Kit memory, not durable. |
| Docking XY 0.03 m, yaw 2 deg, 0.01 m/s, 1 deg/s, 0.5 s dwell | **Not run** | `commissioning.py` holds the gate and ledger; no live measurement exists. |
| Owner sign-off | **Pending** | No accountable owner named. |

## What Start does now (built 2026-12-08; unit-tested; the live dry run below got part of the way)

1. First **Start** of an initialized run: if no vehicle flag was set by hand, the Simulator derives the commissioning flags from the scene
   (`sim_commissioning`: estimated loaded radii, ports docking-validated; session layer only, source tagged `simulation`). Flags set by
   hand in the Fleet tab (Mark ready, Validate docking) are respected. The Vehicles extension then installs the scoped controls on the
   stopped timeline, starts one namespaced Nav2 stack per vehicle (needs the pixi ROS workspace and the Zenoh router), and the timeline plays.
2. With **Run the journeys automatically** ticked (FMS tab, default on) and the run running, the FMS first places demo work if the run has
   none (once per run: 2 replenishment pallets in the ledger; orders come from the shop or a scenario file), then reads loads, slots and transports every
   2 s and: claims the retail mission and asks the Simulator to create the load at its source (AutoStore or ASRS), queues the journey leg,
   reserves the destination, drives the vehicle, confirms pickup and placement itself (vehicle at the port per the live chassis, and the
   ledger and scene object show the right load), carries the same object with the vehicle, emulates packing (6 s, ledger moves
   PACKING_IN to PACKING_OUT under the name `PACKING`), runs RetailToShipping, posts the shipping receipt, and for replenishment and trolley
   runs accepts the delivery. Pause or Stop holds all of it. The operator buttons still work as overrides.
3. **Live dry run (2026-12-08/09, 31 runs, `tools/dryrun/`): no order has completed.** What the runs did establish, in the real Isaac Sim with
   ROS 2 Jazzy, Nav2 and a scratch database, and what they fixed:
   - Start commissions all five vehicles (the Carter's own `differential_drive` graph was being read as "already controlled"), places the demo
     work, spawns the carton, pallet and replenishment pallet at their ports, and the FMS assigns jobs to AGV_01, AGV_02 and the AMRs.
   - Loaded radii now default to the scene's envelopes (pallet 1.94 m, carton 0.8 m, trolley 1.4 m); a 2.4 m forklift cannot reach any port.
   - Five Nav2 stacks on the 0.05 m map were too heavy, so they plan on a 0.15 m copy (`coarse_map.py`), launch one after another, and are
     reported running only when every server is lifecycle-ACTIVE. The planner is `GridBased` only; forklifts plan forward-only (Dubins).
   - The map -> odom transform: the simulator's dynamic `MapTF` stops refreshing a few seconds into a run, so tf2 rejects it ("Transform data
     too old") and Nav2's commands reach the forklift's gate about once per simulated second. Each stack now publishes it as a static
     transform and `lidar_guard.suspend_map_tf` switches the dynamic nodes off. With that, AGV stacks reach ACTIVE within about 10 s of Start.
   - The fleet command gate times out after 2 simulated seconds (the single-forklift default stays 0.5 s): the scene runs at about 0.2x real time.
   - The FMS can make an idle vehicle that blocks a waiting path step aside (`yield_spot.py`, one-goal jobs). It triggered live once; its
     worker then hit the discovery timeouts below, so a completed step-aside has not been seen.
4. **Where the live runs stop (open):** new ROS processes (the FMS worker for each job, `ros2` CLI, a probe) discover the Nav2 services and
   `/clock` very slowly or not at all while Isaac and the stacks run, even with a freshly restarted Zenoh router. Workers then time out
   waiting for costmap parameters, and the three AMR stacks stay on "Waiting for service map_server/get_state". **Persistent per-vehicle FMS
   workers are now built** (the original extension's long-lived sidecar pattern; `fleet_worker.serve`, started when a vehicle's stack is
   running; unit-tested including the ROS-side tests in the Jazzy Python) but have **not been run live yet**. Still untried: fewer Nav2 nodes
   per vehicle (the FMS uses only the planner and controller actions) and a composed Nav2 container per vehicle, which target the AMR stacks'
   own startup stall. Not verified live at all: docking at the 0.35 m tolerance, the AMR payload, packing,
   the shipping receipt, the bulk and replenishment legs, collisions (the harness only measures vehicle spacing and map obstacles, not
   PhysX contacts), and the lidar (still off).
5. Run the harness with `python -B tools\dryrun\run.py --out <folder> --minutes 60` (backend venv python; Isaac closed; Zenoh router and
   PostgreSQL running). Since WS.4 it uses the extensions' own ledger in a scratch database and a scenario file (`--source scenario`, the
   default); `--source storefront` is the old run. Output: `brief.txt` (one screen), `dryrun.jsonl` (a line every ~5 s: poses, jobs, gates,
   stack states; failure events carry the Nav2 stack and worker lines), `scenario.json`, `isaac.log`. `tools\dryrun\check_params.py` prints the Nav2 parameters the fleet launch really produces; `probe_stacks.py` starts the five
   stacks without Isaac. Loaded radii are estimates; docking is gated at Nav2's 0.35 m arrival tolerance, not the 0.03 m docking target.

## Known risks and open work

- **Commissioning is not done.** Every `dockingValidated`, `dispatchReady` and `loadedRadius` flag is still unset on purpose.
  Simulation commissioning writes estimates (pallet 1.94 m, carton 0.8 m, trolley 1.4 m, the scene's own envelopes; the older 2.32 m
  estimate cannot reach any port). The Nova Carter asset is remote, so AMR radii are unverified.
- **Lidar crashes Kit when the timeline plays.** The planar lidar (`FleetScan`, `IsaacRaycastSensor`) crashes this Isaac 6.0.1 build
  natively inside `isaacsim.sensors.experimental.physics` during the PhysX step: seen headless at Gate 0 and in a full interactive
  session when **Start** played the timeline (Kit crash report, 2026-12-08). The Simulator now switches the five sensors and the
  telemetry nodes that read them (`RayRead`, `Scan`, `MountTF`, `MountPose`) off in the session layer when it prepares the
  fleet scene; the scene file is untouched. Set `/exts/warehouse.simulator/enableLidar = true` to try the sensor again. The cause
  is not found: the same sensor does not crash in a minimal scene (ground, wall, rigid body, explicit PhysX stepping), so it needs
  the real vehicle or scene. **Consequence: no lidar scan or obstacle response until this is solved.** Not yet confirmed that Start
  now survives in your Isaac session.
- **Restart recovery** is built (run epoch, RecoveryHold, scene-effect ledger) but only unit and API tested; the ambiguous-pickup
  restart has not been demonstrated in the scene. FMS grants are not durable.
- **FMS and simulator do not drive** replenishment, trolley, discard or return flows yet; the WMS window and the customer site do
  the cancel and return decisions. The FMS does not post the shipping receipt.
- **Charger connection** is not commissioned; battery is a model with illustrative rates.
- **UI** is functional, not visual-match. No per-screen screenshots exist, so no UI ledger item can be reclassified.
- The `SORTING_OUT` port pose (trolley journey start) is a draft and unvalidated.

## Sign-off (to be completed by the accountable owner)

| Item | Value |
|---|---|
| Accountable owner | _unassigned_ |
| Hardware | Dell Precision 7780, i7-13850HX, RTX 5000 Ada Laptop 16 GB, Windows 11 Enterprise |
| Baseline SHA-256 | `7de21a7c0390a5efa65981be28bc044f23e6ea75ca845d7b8f3aa0571e6dc278` (gate0-baseline-03) |
| Gate 0 evidence | `gate0-run-04\summary.json` |
| Acceptance pack evidence | `acceptance-04\acceptance.json` |
| Signature / date | _pending_ |
