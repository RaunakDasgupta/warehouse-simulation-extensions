# Testing Phase 0 on the Windows workstation

Five levels, cheapest first. Stop at the first one that fails and send its output (each writes a folder under `C:\evidence`).
Levels 1–2 need no Isaac Sim and take about 3 minutes; they are what proves Phase 0 and 0b. Levels 3–5 are the live checks.

| Level | What it proves | Needs | Time |
|---|---|---|---|
| 1 | Storefront API: unit tests + 31 concurrent race cases + 100 ledger legs on your Postgres | Postgres | 1 min |
| 2 | Extension logic incl. the four handoff fixes, with real ROS 2 Jazzy message types | pixi | 2 min (first time ~10) |
| 3 | Gate 0: API on Postgres, ROS bridge, wheel motion | Isaac closed, Zenoh | 2 min |
| 4 | Dry run: an order goes from checkout to dispatch with Nav2 vehicles, no operator | Isaac, Zenoh, Postgres | 20–25 min |
| 5 | Manual: you place an order in the shop and watch it in Isaac | everything | as long as you like |

All commands are PowerShell. Paths below are the defaults every tool uses; if yours differ, see "Other paths" at the end.

## 0. One-time setup

Expected layout:

```
C:\storefront\backend                  storefront-backend repo (its venv in C:\storefront\backend\venv)
C:\storefront\frontend                 storefront-frontend repo
C:\warehouse-simulation-extensions     this repo (the Kit extension folder)
C:\IsaacSim-ros_workspaces\jazzy_ws    your Jazzy pixi workspace (tasks: sim, zenoh)
C:\isaacsim                            Isaac Sim 6.0.1
```

1. Get the code. If `C:\storefront\backend` already exists (the old workstation copy), rename it first: `Rename-Item C:\storefront\backend backend.old`
   (same for `frontend`).

   ```powershell
   git clone https://github.com/RaunakDasgupta/storefront-backend.git C:\storefront\backend
   git clone https://github.com/RaunakDasgupta/storefront-frontend.git C:\storefront\frontend
   git clone https://github.com/RaunakDasgupta/warehouse-simulation-extensions.git C:\warehouse-simulation-extensions
   ```

   Already cloned: `git -C <folder> pull` in each of the three.

2. The 767 MB scene is not in git. From `exts.zip`, copy `warehouse.vehicles\scenes\Final_Assembly.usd` to
   `C:\warehouse-simulation-extensions\warehouse.vehicles\scenes\Final_Assembly.usd`.

3. Postgres running (no-admin server from HANDOVER; skip if you use the installer's service):

   ```powershell
   & "$HOME\pgsql\bin\pg_ctl.exe" -D "$HOME\pgdata" -l "$HOME\pg.log" start
   ```

   Create the shop database once, UTF8 (pgAdmin, or):

   ```powershell
   & "$HOME\pgsql\bin\psql.exe" -U postgres -h localhost -c "CREATE DATABASE storefront ENCODING 'UTF8' TEMPLATE template0;"
   ```

4. Backend venv (Python 3.11 or 3.12) and settings:

   ```powershell
   cd C:\storefront\backend
   py -3.12 -m venv venv
   venv\Scripts\python.exe -m pip install -r requirements-dev.txt
   copy .env.example .env
   notepad .env
   ```

   In `.env` set (keep the rest):

   ```
   DATABASE_URL=postgresql://postgres:YOUR_PG_PASSWORD@localhost:5432/storefront
   WAREHOUSE_MISSION_TOKEN=<output of: venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))">
   CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
   ```

   The acceptance pack and Gate 0 read `DATABASE_URL` from this file; the host must be `localhost` or `127.0.0.1` and the user must be
   allowed to create databases (they make and drop a scratch one each run; your `storefront` database is not touched).

5. pixi on PATH (`pixi --version`). If missing: `winget install prefix-dev.pixi`, then open a new PowerShell.

## Level 1: storefront API (no Isaac)

```powershell
cd C:\storefront\backend
venv\Scripts\python.exe -m pytest -q
cd C:\warehouse-simulation-extensions\warehouse.simulator
C:\storefront\backend\venv\Scripts\python.exe -B tools\acceptance\run_pack.py --output C:\evidence\pack-01
```

Pass:
- pytest ends with `passed` and no `failed` (2 tests are skipped by design).
- The pack prints exactly `cases 31/31 passed; legs 100; failed: []`.
- `C:\evidence\pack-01\acceptance.md`: "20 cancellation/race/retry cases" is **measured at API level**, checkout p95 and FMS decision p95
  are **measured (met)**. The other rows say "not run" / "not met" until the live levels: that is expected.

Run the pack two more times (`pack-02`, `pack-03`): races must pass every time, not just once.

## Level 2: extension tests with ROS 2 Jazzy (no Isaac)

```powershell
cd C:\warehouse-simulation-extensions\tools\ros-test
pixi run test
```

The first run downloads ROS 2 Jazzy from RoboStack into `tools\ros-test\.pixi` (separate from your Isaac workspace).

Pass: two pytest summaries, both without `failed`:
- `warehouse.fms`: `114 passed` (includes the Phase 0 tests in `test_console_queue.py` and the 25 rclpy/nav2_msgs tests).
- `warehouse.vehicles`: `273 passed` (on macOS 6 `test_process.py` tests fail because that code is Windows-only; on Windows they must pass).

If the lock does not resolve on Windows: `pixi install` and send the output.

## Level 3: Gate 0 (Isaac closed)

Terminal A (leave it running for levels 3–5):

```powershell
cd C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run zenoh
```

Terminal B:

```powershell
cd C:\warehouse-simulation-extensions\warehouse.simulator
python -B tools\gate0\baseline.py --capture C:\evidence\baseline-01.json
python -B tools\gate0\run.py --baseline C:\evidence\baseline-01.json --output C:\evidence\gate0-01
```

Pass: `C:\evidence\gate0-01\summary.json` has `"technicalResult": "passed"` and all four checks `passed`.
If `storefront` fails, open `gate0-storefront.json` (`blocked_stage`, `error_type`). If `bridgeAndWheel` fails, open `gate0-wheel.json`.

### Level 3b: Nav2 stacks without Isaac (2 min, plan 1.4)

Isaac closed, Zenoh running. Starts the five fleet stacks exactly as Start does and times them:

```powershell
cd C:\warehouse-simulation-extensions\warehouse.simulator\tools\dryrun
pixi run --as-is --manifest-path C:\IsaacSim-ros_workspaces\jazzy_ws\pixi.toml python -u probe_stacks.py
```

On macOS (Jazzy + rmw_zenoh, same launch) each stack is ACTIVE about 6 s after launch. If they are fast here but stall during the
dry run, the stall is load from Isaac; if they stall here too ("Waiting for service map_server/get_state"), it is ROS discovery:
the stacks cannot see their own nodes. Check that `pixi run zenoh` is up and that the stacks get `RMW_IMPLEMENTATION=rmw_zenoh_cpp`.

### Level 3c: whole missions without Isaac (3 min)

Isaac closed, Zenoh running. The real Nav2 stacks and the real FMS worker drive stand-in vehicles through whole missions: the worker
gets the same `plan` command the FMS sends (source port, then destination port), offers each path, is granted, follows it and reports
arrival. The stand-in world replaces Isaac (clock, odometry, TF; differential drive for AMRs, no turning on the spot for forklifts).

```powershell
cd C:\warehouse-simulation-extensions\warehouse.simulator\tools\dryrun
pixi run --as-is --manifest-path C:\IsaacSim-ros_workspaces\jazzy_ws\pixi.toml python -u leg_test.py
pixi run --as-is --manifest-path C:\IsaacSim-ros_workspaces\jazzy_ws\pixi.toml python -u leg_test.py --missions RetailToShipping
```

One JSON line per mission (events, planned metres, arrival error), then a summary. Logs and a 1 s position trace per vehicle:
`%TEMP%\warehouse_leg_test`. Expected: all six missions pass (the forklift ones were last
confirmed with physics, below, not with the stand-ins). `--agv-drive mppi-ackermann`
tries MPPI on the forklifts. The AMR stacks need the MPPI controller: if a stack log says `nav2_mppi_controller` is missing, run
`pixi add ros-jazzy-nav2-mppi-controller` in `C:\IsaacSim-ros_workspaces\jazzy_ws`. Not covered: physics, Isaac's real-time factor,
traffic grants between vehicles.

**With physics (Gazebo Harmonic).** Same test, but the vehicles are Gazebo bodies: a 40 kg differential-drive AMR and a 1500 kg
front-steered forklift, with acceleration limits, wheel friction and collisions against walls built from the same Nav2 map. Gazebo
publishes the topics Isaac does (`/<ns>/cmd_vel`, `/<ns>/odom`, `/<ns>/tf`, `/clock`), so Nav2 and the FMS worker run unchanged. Once:
`pixi add ros-jazzy-ros-gz-sim ros-jazzy-ros-gz-bridge` in the Jazzy workspace. Then add `--sim gazebo` to the command above. Expected
(macOS, 2026-12-12): all six missions pass, 76-133 s each, within 0.22 m; forklifts up to 19.5 degrees off heading at STINGRAY_IN (limit
20). The Gazebo forklift turns down to 1.75 m measured, against the planner's 2.0 m, and brakes at 1 m/s2: measure both on the Isaac
forklift. If it turns wider than about 1.75 m, raise the planner's turning radius; if it brakes slower, raise
`approach_velocity_scaling_dist` in `fleet_nav2_launch.py`. Each worker log has one `drive ...` line per piece driven.

On an Apple Silicon Mac, `tools/sim-test` holds the whole environment: `pixi run zenoh` in one terminal, then
`pixi run leg-test --sim gazebo --missions InboundToStingray`.

## Level 4: dry run, checkout to dispatch with vehicles (about 20–25 min)

Isaac closed, Zenoh still running in terminal A. Terminal B:

```powershell
cd C:\warehouse-simulation-extensions\warehouse.simulator
C:\storefront\backend\venv\Scripts\python.exe -B tools\dryrun\run.py --out C:\evidence\dry-01 --retail 1 --bulk 1 --replenish 1 --minutes 30
```

It makes a scratch database and API, starts Isaac through your pixi workspace, places 1 retail + 1 bulk order and 1 replenishment, and
lets the FMS run them with no operator. Vehicles cruise at 2.0 m/s here (`--speed`, the scene default is 1.5, the forklift
gate limit 2.25). Why it still takes ~20 min: a full retail journey is 272 m and a replenishment 303 m on the route graph, and the
scene runs at about 0.2× real time, so every simulated second costs ~5 real seconds. `--minutes 30` is only the give-up limit.

The dry run no longer draws the 3D viewport (`--render off`, the default; panels stay). To find what rendering really costs, run
the same dry run three ways and compare `"rtf"` (simulated seconds per real second) in each `dryrun-summary.json`:

```powershell
C:\storefront\backend\venv\Scripts\python.exe -B tools\dryrun\run.py --out C:\evidence\dry-on --render on
C:\storefront\backend\venv\Scripts\python.exe -B tools\dryrun\run.py --out C:\evidence\dry-off --render off
C:\storefront\backend\venv\Scripts\python.exe -B tools\dryrun\run.py --out C:\evidence\dry-headless --render headless
```

`headless` starts Isaac with no window at all. If it fails before `scene_ready` in `dryrun.jsonl`, the warehouse panels need a
window; send the log and use `off`. About 0.5 rtf or better brings the whole flow near 10 minutes.

Pass (`C:\evidence\dry-01\dryrun-summary.json`): `"finished": true` and `"problems": []`. Finished means every load reached
`at_shipping` and every transport left `requested`, which needs the Phase 0 fixes: placement posted after the vehicle's
arrived/done/idle burst, departure released only after the ledger accepts it.

If it does not finish, send `dryrun-summary.json`, the last 200 lines of `dryrun.jsonl` and of `isaac.log`. The known blocker here is
Phase 1.4 (AMR Nav2 stacks stalling on startup); the summary shows which stacks were not `running`.

## Level 5: manual end-to-end

Terminal C, the shop API on port 8001 (8000 is taken on this PC):

```powershell
cd C:\storefront\backend
venv\Scripts\fastapi.exe run --port 8001
```

Terminal D, the shop UI:

```powershell
cd C:\storefront\frontend
npm ci
"VITE_API_URL=http://localhost:8001/api/v1" | Out-File -Encoding ascii .env.local
npm run dev
```

Terminal B, Isaac with the same token as the backend `.env`:

```powershell
$env:WAREHOUSE_MISSION_TOKEN = "<the WAREHOUSE_MISSION_TOKEN from C:\storefront\backend\.env>"
cd C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run sim --ext-folder C:\warehouse-simulation-extensions --enable warehouse.simulator
```

In Isaac: open `Final_Assembly.usd` and save it, then in the Simulator window Discover & validate → Initialize run → Start.
In the browser (http://localhost:5173): add a retail item to the cart, pay with card 4242 4242 4242 4242, place the order.

Pass:
- WMS tab: the order appears; its load goes planned → placed → in_transit → at_shipping.
- My orders in the browser: Confirmed → Preparing (mission claimed) → Packed → Ready for dispatch, without a page reload (refocus the tab).
- Place a second order and press **Cancel order** before the run picks it up: it shows Cancelled and the stock goes back.
- Simulator → **Logs** tab: no errors. Anything there carries the source (e.g. `AMR_02 Nav2`, `FMS AGV_01`) and, for known problems, a hint;
  send a screenshot of it with any failure report.
- http://localhost:8001/docs → `GET /simulation/reconciliation` (Authorize with the token) returns `"ok": true`.

## Other paths

| Different… | Do this |
|---|---|
| backend folder | `$env:STOREFRONT_BACKEND = "D:\path\backend"` before the pack and dry run; Gate 0 always uses `C:\storefront\backend\venv` |
| Jazzy workspace | `$env:FORKLIFT_NAV2_PIXI_WORKSPACE = "D:\path\jazzy_ws"` before the dry run |
| Postgres port | put it in `DATABASE_URL` in the backend `.env` |
| API port | `--/exts/warehouse.wms/apiUrl=http://localhost:PORT/api/v1` on the `pixi run sim` line |
