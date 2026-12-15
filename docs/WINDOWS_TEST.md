# Testing Phase 0 on the Windows workstation

Five levels (1, 3, 3c, 4, 5), cheapest first. Stop at the first one that fails and send its output (each writes a folder under `C:\evidence`).
Level 1 needs no Isaac Sim and takes about a minute. Levels 3–5 are the live checks. The extensions' own unit tests (formerly level 2)
are not in this repo; they run on the development machine before each push.

| Level | What it proves | Needs | Time |
|---|---|---|---|
| 1 | Storefront API: unit tests + 31 concurrent race cases + 100 ledger legs on your Postgres | Postgres | 1 min |
| 3 | Gate 0: API on Postgres, ROS bridge, wheel motion | Isaac closed, Zenoh | 2 min |
| 3c | cuOpt server in WSL2: reachable from Windows, solves, GPU memory beside Isaac | WSL2, Isaac open | 15 min once, then 1 min |
| 4 | Dry run: an order goes from checkout to dispatch with Nav2 vehicles, no operator | Isaac, Zenoh, Postgres | 20–25 min |
| 5 | Manual: you place an order in the shop and watch it in Isaac | everything | as long as you like |

All commands are PowerShell. Paths below are the defaults every tool uses; if yours differ, see "Other paths" at the end.

## 0. One-time setup

Expected layout:

```
C:\storefront\backend                  storefront-backend repo (its venv in C:\storefront\backend\venv)
C:\storefront\frontend                 storefront-frontend repo
C:\warehouse-simulation-extensions     this repo (its `extensions` folder is the Kit extension folder)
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
   `C:\warehouse-simulation-extensions\extensions\warehouse.vehicles\scenes\Final_Assembly.usd`.
   Cloned before 2026-12-14? The six moved into `extensions`, but git leaves the scene behind: move it from
   `C:\warehouse-simulation-extensions\warehouse.vehicles\scenes\` to that folder.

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

5. Frontend packages (Node 22.18 or newer; Gate 0 and the shop pages both need them):

   ```powershell
   cd C:\storefront\frontend
   npm.cmd ci
   ```

6. pixi on PATH (`pixi --version`). If missing: `winget install prefix-dev.pixi`, then open a new PowerShell.

## Level 1: storefront API (no Isaac)

```powershell
cd C:\storefront\backend
venv\Scripts\python.exe -m pytest -q
cd C:\warehouse-simulation-extensions\extensions\warehouse.simulator
C:\storefront\backend\venv\Scripts\python.exe -B tools\acceptance\run_pack.py --output C:\evidence\pack-01
```

Pass:
- pytest ends with `passed` and no `failed` (2 tests are skipped by design).
- The pack prints exactly `cases 31/31 passed; legs 100; failed: []`.
- `C:\evidence\pack-01\acceptance.md`: "20 cancellation/race/retry cases" is **measured at API level**, checkout p95 and FMS decision p95
  are **measured (met)**. The other rows say "not run" / "not met" until the live levels: that is expected.

Run the pack two more times (`pack-02`, `pack-03`): races must pass every time, not just once.

## Level 3: Gate 0 (Isaac closed)

Terminal A (leave it running for levels 3–5):

```powershell
cd C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run zenoh
```

Terminal B:

```powershell
cd C:\warehouse-simulation-extensions\extensions\warehouse.simulator
mkdir C:\evidence -Force
python -B tools\gate0\baseline.py --capture C:\evidence\baseline-01.json
python -B tools\gate0\run.py --baseline C:\evidence\baseline-01.json --output C:\evidence\gate0-01
```

Pass: `C:\evidence\gate0-01\summary.json` has `"technicalResult": "passed"` and all four checks `passed`.
The first command must print `Captured … input hashes` before you run the second. If it stops with
`No such file … node_modules\.package-lock.json`, do section 0 step 5.
If `storefront` fails, open `gate0-storefront.json` (`blocked_stage`, `error_type`). If `bridgeAndWheel` fails, open `gate0-wheel.json`.

### Level 3b: Nav2 stacks without Isaac (2 min, plan W1.2)

Isaac closed, Zenoh running. Starts the five fleet stacks exactly as Start does and times them:

```powershell
cd C:\warehouse-simulation-extensions\extensions\warehouse.simulator\tools\dryrun
pixi run --as-is --manifest-path C:\IsaacSim-ros_workspaces\jazzy_ws\pixi.toml python -u probe_stacks.py
```

Pass: every costmap says `ready 0.0s, answered 0.0s` and every `last_step` is `Activating planner_server` (it then waits for Isaac).
That is what macOS gives. `no answer` means that stack is stuck; `last_step` says where. If they are fine here but stall during the
dry run, the stall is load from Isaac; if they stall here too ("Waiting for service map_server/get_state"), it is ROS discovery:
the stacks cannot see their own nodes. Check that `pixi run zenoh` is up and that the stacks get `RMW_IMPLEMENTATION=rmw_zenoh_cpp`.

### Level 3c: cuOpt server in WSL2 (plan W1.9)

On hold: the workstation cannot use WSL. Other ways to reach cuOpt are in `CUOPT_NOTES.md`; `check.py --url` works against any
cuOpt server you can reach.

cuOpt plans the fleet's jobs (`PROJECT_PLAN.md`). It runs only on Linux, so it lives in WSL2 next to Isaac on the same GPU.
One-time install, about 15 minutes. It downloads cuOpt 26.10 (Apache 2.0) from PyPI, about 1–2 GB with its CUDA libraries.

1. WSL2 with Ubuntu 24.04 (skip if `wsl -l -v` already lists it), in an administrator PowerShell, then restart if asked:

   ```powershell
   wsl --install -d Ubuntu-24.04
   wsl --update
   ```

2. Check the GPU from inside WSL. Do not install a Linux NVIDIA driver in WSL; the Windows driver provides it.

   ```powershell
   wsl -d Ubuntu-24.04 nvidia-smi
   ```

   It must list your GPU. Note "CUDA Version" in the top right: 13.x means use the `cu13` lines below, 12.x the `cu12` lines.

3. Install the server in a Python environment inside WSL (`wsl -d Ubuntu-24.04` opens a shell there):

   ```bash
   sudo apt update && sudo apt install -y python3-venv
   python3 -m venv ~/cuopt
   ~/cuopt/bin/pip install --upgrade pip
   ~/cuopt/bin/pip install "cuopt-server-cu13==26.10.*"
   ```

   For CUDA 12 replace the last line with `~/cuopt/bin/pip install "cuopt-server-cu12==26.10.*" "nvidia-cuda-runtime-cu12==12.9.*"`.

4. Start it (every session; leave this window open):

   ```bash
   ~/cuopt/bin/python -m cuopt_server.cuopt_service --ip 127.0.0.1 --port 5000
   ```

5. With Isaac open on the warehouse scene (so the memory figure covers both), run the check from Windows PowerShell:

   ```powershell
   cd C:\warehouse-simulation-extensions\extensions\warehouse.simulator\tools\cuopt
   C:\storefront\backend\venv\Scripts\python.exe -B check.py --out C:\evidence\cuopt-01
   ```

Pass (`C:\evidence\cuopt-01\cuopt-check.json`): `"problems": []` and `"solve"` has `"status": 0`. Send the file: `round_trip_s` is
the solve time and `gpu_memory` is the GPU memory used with Isaac and cuOpt both running. If the health call fails, check the WSL window
says the server is listening; if it is and Windows still cannot reach it, restart it with `--ip 0.0.0.0` (WSL2 keeps it off your
network). If the install or start fails, send the last 20 lines of the WSL window.

### Before trusting a forklift leg in Isaac

Measure the Isaac forklift's tightest turn and its braking. The Nav2 settings assume it can turn at 1.75 m or tighter (planner radius
2.0 m) and brake at 1 m/s2. If it turns wider, raise the planner's turning radius; if it brakes slower, raise
`approach_velocity_scaling_dist` in `fleet_nav2_launch.py`. The AMR stacks need the MPPI controller: if a stack log says
`nav2_mppi_controller` is missing, run `pixi add ros-jazzy-nav2-mppi-controller` in `C:\IsaacSim-ros_workspaces\jazzy_ws`.

## Level 4: dry run, checkout to dispatch with vehicles (about 20–25 min)

Isaac closed, Zenoh still running in terminal A. Terminal B:

```powershell
cd C:\warehouse-simulation-extensions\extensions\warehouse.simulator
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
Nav2 stacks stalling on startup (plan W1.2; check level 3b again); the summary shows which stacks were not `running`.

## Level 5: watch all five vehicles work (live, in the Isaac window)

Use one copy of the extensions only: if you copied the folder into `C:\isaacsim\exts`, delete that copy and start Isaac as below.

**0. Update.** Section 0 must be done once. Then, before every test, close Isaac and get the latest code:

```powershell
git -C C:\storefront\backend pull
git -C C:\warehouse-simulation-extensions pull
& "$HOME\pgsql\bin\pg_ctl.exe" -D "$HOME\pgdata" -l "$HOME\pg.log" start
Test-Path C:\warehouse-simulation-extensions\extensions\warehouse.vehicles\scenes\Final_Assembly.usd
```

The last line must print `True` (else copy the scene, section 0 step 2). Skip the third if Postgres is already running.

**1. Demo database** (once; keep using it). An empty database is filled on the first start with 8 retail orders for the carton AMRs, and 2 bulk
orders and 2 replenishments for the forklifts. A database that already has products or orders gets none of this.

```powershell
& "$HOME\pgsql\bin\psql.exe" -U postgres -h localhost -c "CREATE DATABASE storefront_live ENCODING 'UTF8' TEMPLATE template0;"
```

In `C:\storefront\backend\.env` end `DATABASE_URL` with `/storefront_live`. For more work later, add orders to
this same database (step 10).

**2. Terminal A, ROS router** (leave it running):

```powershell
cd C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run zenoh
```

**3. Terminal C, shop API** on port 8001 (8000 is taken on this PC). http://localhost:8001/docs must open.

```powershell
cd C:\storefront\backend
venv\Scripts\fastapi.exe run --port 8001
```

**4. Terminal B, Isaac Sim**, with the same token as the backend:

```powershell
$env:WAREHOUSE_MISSION_TOKEN = ((Get-Content C:\storefront\backend\.env | Select-String '^WAREHOUSE_MISSION_TOKEN=').Line -split '=', 2)[1].Trim()
cd C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run sim --ext-folder C:\warehouse-simulation-extensions\extensions --enable warehouse.simulator
```

The **Warehouse Simulator** window opens and loads the warehouse by itself. Wait until its tabs show.

**5. Route lanes** (once per database, before the run). **Setup** tab, Route network: **Load draft** → **Validate draft** (must pass) →
**Save as revision**. **FMS** tab: **Activate validated draft**. The AMRs then keep to the lanes; the forklifts plan their own way, because
the lanes have corners they cannot drive yet.

**6. Run.** At the top of the window: **Discover & Validate** ("Placement markers validated" may stay off) → **Initialize Run** → **Start**.
**Vehicles** tab, Nav2 stacks: all five must go from *starting* to *running*; allow a few minutes. The FMS then hands out the work by itself.

**7. Trolley AMR.** Nothing in the shop asks for a trolley yet, so AMR_03 waits until you do. Terminal D, after Start:

```powershell
$token = ((Get-Content C:\storefront\backend\.env | Select-String '^WAREHOUSE_MISSION_TOKEN=').Line -split '=', 2)[1].Trim()
Invoke-RestMethod -Method Post -Uri http://localhost:8001/api/v1/simulation/transports/trolley -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body '{"orderIds":["ORD_1007","ORD_1008"]}'
```

**8. What you should see**

| Vehicle | Work |
|---|---|
| AGV_01, AGV_02 | Pallets from ASRS to outbound, then from ASRS and inbound to Stingray |
| AMR_01, AMR_02 | Cartons from AutoStore to packing, then from packing to shipping |
| AMR_03 | The trolley from sorting to staging |

A vehicle waiting for another to clear its path is normal. A carton or pallet at shipping disappears 10 simulated seconds after its
receipt: the truck took it, and its place is free for the next one. The scene runs at about 0.2× real time, so movement looks about
five times slower than life, and all ten orders take hours. In the Gazebo run
both forklifts and AMR_02 moved at once, AMR_03 after about 4 simulated minutes and AMR_01 after 7 (about 20 and 35 real minutes here).

**9. Place your own order** (optional). Terminal E, then http://localhost:5173; card 4242 4242 4242 4242, any future expiry and code:

```powershell
cd C:\storefront\frontend
"VITE_API_URL=http://localhost:8001/api/v1" | Out-File -Encoding ascii .env.local
npm run dev
```

**10. More orders in the same database.** The two lines of step 7, with this as the second one (numbers up to 20 each):

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8001/api/v1/simulation/demo/seed -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body '{"retail":2,"bulk":1,"replenishments":1}'
```

**11. If you stop halfway.** Finished orders stay finished. Start Isaac again, then **Discover & Validate**; if a run is still open press
**Reset**; then **Initialize Run** → **Start**. The vehicles begin at their parking places and the open orders continue. Only a load that was
*on* a vehicle (`in_transit` in the WMS tab) does not continue by itself yet. Tell the ledger it was put down at its destination,
which is `PACKING_IN` or `SHIPPING_IN` for a carton and `OUTBOUND_PALLET` for a pallet (the port the WMS tab shows reserved for it):

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8001/api/v1/simulation/slots/PACKING_IN/reconcile -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body '{"observed":"occupied","loadId":"CARTON_1001"}'
```

Pass:
- WMS tab: a load goes planned → placed → in_transit → at_shipping.
- My orders in the browser: Confirmed → Preparing → Packed → Ready for dispatch (refocus the tab).
- Simulator → **Logs** tab: no errors. Anything there carries the source (e.g. `AMR_02 Nav2`, `FMS AGV_01`) and, for known problems, a hint;
  send a screenshot of it with any failure report.
- http://localhost:8001/docs → `GET /simulation/reconciliation` (`Authorization: Bearer <token>`) returns `"ok": true`.

If it fails:

| You see | Do |
|---|---|
| A vehicle stays *starting* | Check terminal A is still running. It is restarted once after about 4 minutes, then marked failed |
| `nav2_mppi_controller` missing in a stack log | `pixi add ros-jazzy-nav2-mppi-controller` in `C:\IsaacSim-ros_workspaces\jazzy_ws`, then restart Isaac |
| `Interlocked` | Press **Stop**, check the vehicle stands still, tick the confirmation in the FMS tab, **Clear selected interlock** |
| `RecoveryHold` | **Reset**, then Initialize Run and Start again |
| 401 or 503 in the Logs tab | The token differs or is empty: redo step 4 in a new terminal |

## Other paths

| Different… | Do this |
|---|---|
| backend folder | `$env:STOREFRONT_BACKEND = "D:\path\backend"` before the pack and dry run; Gate 0 always uses `C:\storefront\backend\venv` |
| Jazzy workspace | `$env:FORKLIFT_NAV2_PIXI_WORKSPACE = "D:\path\jazzy_ws"` before the dry run |
| Postgres port | put it in `DATABASE_URL` in the backend `.env` |
| API port | `--/exts/warehouse.wms/apiUrl=http://localhost:PORT/api/v1` on the `pixi run sim` line |
