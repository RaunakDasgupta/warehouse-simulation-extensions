# Testing Phase 0 on the Windows workstation

Four levels (1, 3, 4, 5), cheapest first. Stop at the first one that fails and send its output (each writes a folder under `C:\evidence`).
Level 1 needs no Isaac Sim and takes about a minute. Levels 3–5 are the live checks. The extensions' own unit tests (formerly level 2)
are not in this repo; they run on the development machine before each push.

| Level | What it proves | Needs | Time |
|---|---|---|---|
| 1 | Storefront API: unit tests + 31 concurrent race cases + 100 ledger legs on your Postgres | Postgres | 1 min |
| 3 | Gate 0: API on Postgres, ROS bridge, wheel motion | Isaac closed, Zenoh | 2 min |
| 4 | Dry run: scenario orders go to dispatch with Nav2 vehicles, the extensions running the warehouse, no operator | Isaac, Zenoh, Postgres | 20–25 min |
| 5 | Manual: you place an order in the shop and watch it in Isaac | everything | as long as you like |

All commands are PowerShell. Paths below are the defaults every tool uses; if yours differ, see "Other paths" at the end.

## 0. One-time setup

Expected layout:

One repo holds everything (the shop's backend and frontend joined it on 2026-12-16):

```
C:\warehouse-simulation-extensions                       this repo
C:\warehouse-simulation-extensions\extensions            the Kit extension folder (the six warehouse extensions)
C:\warehouse-simulation-extensions\storefront\backend    the shop's API (its venv in storefront\backend\venv, its settings in .env)
C:\warehouse-simulation-extensions\storefront\frontend   the shop's web pages
C:\IsaacSim-ros_workspaces\jazzy_ws                      your Jazzy pixi workspace (tasks: sim, zenoh)
C:\isaacsim                                              Isaac Sim 6.0.1
```

1. Get the code:

   ```powershell
   git clone https://github.com/RaunakDasgupta/warehouse-simulation-extensions.git C:\warehouse-simulation-extensions
   ```

   Already cloned: `git -C C:\warehouse-simulation-extensions pull`.

   **Moving from the old three-repo layout** (`C:\storefront\backend` and `C:\storefront\frontend` as their own clones), once, after the
   pull: keep your settings, then make the backend's venv and the frontend's packages again in the new folders (steps 4 and 5; a venv
   cannot be moved):

   ```powershell
   copy C:\storefront\backend\.env C:\warehouse-simulation-extensions\storefront\backend\.env
   copy C:\storefront\frontend\.env.local C:\warehouse-simulation-extensions\storefront\frontend\.env.local
   ```

   Then `C:\storefront` is no longer used; delete it when everything below works.

2. The 767 MB scene is in Git LFS since 2026-12-17 (SHA-256 `acf07facbdd75e2d4456f9edf37ba3eb84d308f84bdc00527378d8635bd8dd3b`).
   Once, before the first pull after that date, move your copy from `exts.zip` aside, or git refuses to pull over it:

   ```powershell
   git lfs version
   Move-Item C:\warehouse-simulation-extensions\extensions\warehouse.vehicles\scenes\Final_Assembly.usd $HOME\Final_Assembly.zip-copy.usd
   git -C C:\warehouse-simulation-extensions pull
   (Get-FileHash C:\warehouse-simulation-extensions\extensions\warehouse.vehicles\scenes\Final_Assembly.usd).Hash
   ```

   The hash must match the one above (in capitals), and the file must be about 767 MB, not 1 KB (1 KB means Git LFS was missing:
   install it and run `git -C C:\warehouse-simulation-extensions lfs pull`). Keep the `CommonAssets` folder from `exts.zip` where it was;
   it is not in the repo. Delete `$HOME\Final_Assembly.zip-copy.usd` once a run works.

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
   cd C:\warehouse-simulation-extensions\storefront\backend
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

   The acceptance pack, Gate 0 and the dry run read `DATABASE_URL` from this file; the host must be `localhost` or `127.0.0.1` and the
   user must be allowed to create databases (they make and drop scratch ones each run; your `storefront` database is not touched).

5. Frontend packages (Node 22.18 or newer; Gate 0 and the shop pages both need them):

   ```powershell
   cd C:\warehouse-simulation-extensions\storefront\frontend
   npm.cmd ci
   ```

6. pixi on PATH (`pixi --version`). If missing: `winget install prefix-dev.pixi`, then open a new PowerShell.

## Level 1: storefront API and warehouse ledger (no Isaac)

The pack serves the real shop API over a scratch database and runs the extensions' warehouse ledger in the same database (its schema
`warehouse`), with the order sync between them as in Isaac. It races cancels against pickups and trolleys, receipts, returns and slot reservations.

```powershell
cd C:\warehouse-simulation-extensions\storefront\backend
venv\Scripts\python.exe -m pytest -q
cd C:\warehouse-simulation-extensions\extensions\warehouse.simulator
C:\warehouse-simulation-extensions\storefront\backend\venv\Scripts\python.exe -B tools\acceptance\run_pack.py --output C:\evidence\pack-01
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

### Before trusting a forklift leg in Isaac

Measure the Isaac forklift's tightest turn and its braking. The guided controller (`forklift_nav2/controllers/guided.py`) steers within
60 degrees and brakes at the slide's 0.3 m/s2 (test speeds: 1 m/s2). The AMR stacks need the MPPI controller: if a stack log says
`nav2_mppi_controller` is missing, run `pixi add ros-jazzy-nav2-mppi-controller` in `C:\IsaacSim-ros_workspaces\jazzy_ws`.

Since 2026-12-22 the AMR stacks also use Nav2's Collision Monitor, an extra stop layer. Install it once, in the same folder, with Isaac closed:

```powershell
pixi add ros-jazzy-nav2-collision-monitor
```

Without it the AMRs still drive and still stop for obstacles, and the stack log says "nav2_collision_monitor is not installed".

## Level 4: dry run, orders to dispatch with vehicles (about 50 min)

The extensions run the whole warehouse on their own: the warehouse ledger lives in a scratch PostgreSQL database, the orders come from a
scenario file, and no storefront runs. Nobody touches Isaac; the FMS does every job.

**Needs:** Isaac closed; the Zenoh router running in terminal A (level 3); PostgreSQL running, with the user and password from
`C:\warehouse-simulation-extensions\storefront\backend\.env` (`DATABASE_URL`); the PC plugged in; internet the first time (Isaac downloads the ledger's PostgreSQL
driver, `psycopg[binary]` 3.3.9, into its own Python once).

Terminal B:

```powershell
C:\warehouse-simulation-extensions\extensions\warehouse.simulator\tools\dryrun\dryrun.cmd
```

That one line pulls the newest `main`, runs the default scenario below and writes to a new `C:\evidence\dry-<date>-<time>`. Use it
rather than an older `run.py --retail 1 ...` line from the terminal history: those runs give two of the five vehicles no work.

The defaults are the shortest run that gives all five vehicles work and drives every kind of journey once: 2 retail orders (cartons
for AMR_01 and AMR_02, AutoStore → packing → shipping), 1 bulk order (a pallet, ASRS → outbound), 2 replenishments (ASRS → Stingray and
inbound → Stingray) and 1 trolley with the two retail orders (AMR_03: sorting → staging → truck dock, then an empty one back). Change them with `--retail`, `--bulk`,
`--replenish` and `--trolley`; `--probe` adds the Nav2 discovery probes (off: they start extra ROS processes while the stacks start).

**What it does**

1. Makes a scratch database on your PostgreSQL and points the extensions at it (`WAREHOUSE_LEDGER_URL`). It is dropped at the end.
2. Writes `scenario.json` in the evidence folder: `--retail` carton orders (`ORD_9001`...) and `--bulk` pallet orders (`ORD_9101`...), all at
   simulated second 0, and the bay stock they need (`R-1` in AutoStore, `B-1` in ASRS and Inbound).
3. Starts Isaac through your pixi workspace with the warehouse extensions, the order source set to `scenario`, and the dry-run driver,
   which presses **Start simulation** and then only watches.
4. Every 2 s the order sync reads the scenario into the ledger: each order gets its load (and a picking mission for a carton) and is
   accepted. The FMS then runs the journeys: it claims missions, has the loads created at their source ports, reserves destinations,
   plans and grants paths, and confirms pickups, placements and receipts in the ledger. A load leaves its source only after its order is
   committed, as it would be with the shop.
5. At Start the driver asks the ledger for the replenishments and the trolley, as an operator would with `ledger_cli.py`: they are the
   warehouse's own work, not the shop's, so the scenario file cannot ask for them.
6. Keeps Windows from sleeping until it ends (the screen may still turn off): a sleeping PC pauses Isaac.
7. If a vehicle waits and nothing in the fleet moves for 4 minutes, the run stops with the problem `Stalled` and the waits in the
   summary, instead of running on to the time limit.

The Python is the backend's only because it has `psycopg` and reads the database password from the backend's `.env`; the storefront app
itself is not started. AMRs cruise at 3.0 m/s (`--speed`) and forklifts at 2.5 m/s (`--forklift-speed`; their command gate allows 3.0); reversing stays at 0.5 m/s. It takes
about 50 minutes on the workstation (2026-12-17: one carton was still short of shipping at 45 min): the forklifts have three pallet moves between them, and the scene runs at about 0.3× real time. `--minutes 75` is only the give-up limit; a run that finishes stops at once.

**What it writes** in the evidence folder: `brief.txt` (the one screen to send), `dryrun.jsonl` (every ~5 s: poses, jobs, gates, stacks,
AMR drive and wheel spin; failures with their Nav2 and worker lines), `dryrun-summary.json`, `isaac.log`, `scenario.json`, `probe.jsonl`,
and `stopped.txt` or `power.txt` when the watchdog stopped Isaac or the PC was on battery.

**Pass** (`dryrun-summary.json`): `"finished": true` and `"problems": []`. Finished means every load reached `at_shipping` and every
transport left `requested`.

**Send `brief.txt` after every run, one photo per page.** It is laid out for photos: each page starts with `===== page n/N`, fits one screen and no line runs off the right. Page 1 opens with the VERDICT (pass or fail, the first problem, where every load ended and what each vehicle did); if that page says PASS, the photo of page 1 is enough. For an older run: `python tools\dryrun\brief.py C:\evidence\<folder>`.

**When a run left no brief, or to look again at the newest run** (PowerShell, any folder). The brief of the newest evidence folder:

```powershell
$d = (Get-ChildItem C:\evidence -Directory | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; C:\warehouse-simulation-extensions\storefront\backend\venv\Scripts\python.exe C:\warehouse-simulation-extensions\extensions\warehouse.simulator\tools\dryrun\brief.py $d
```

Isaac's own last 40 log lines from the newest run (when the brief says the driver never started, or `run.py: STARTUP`):

```powershell
$d = (Get-ChildItem C:\evidence -Directory | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; Get-Content "$d\isaac.log" -Tail 40
```

| In the brief or PowerShell | Meaning | Do |
|---|---|---|
| `POSTGRES: cannot reach PostgreSQL` | The database server is not running | Start it (the command is printed), run again |
| `psycopg` errors under ISAAC LOG | Isaac could not install the ledger's driver | Check the internet connection for the first start, run again |
| `order sync failed` under ISAAC LOG | The extensions cannot reach the ledger database | Check PostgreSQL is still running |
| `run.py: IDLE` / `STARTUP` / `TIMEOUT` | The watchdog stopped Isaac | Send the brief |
| `STARTUP: no heartbeat … still loading` | Isaac was still loading the scene when the start-up limit (900 s) ran out: a slower PC | Run again with more time: `dryrun.cmd --startup 1500` |
| `STARTUP: no heartbeat … silent` | Isaac stopped writing its log and the dry-run driver never started: it is stuck | Send a photo of Isaac's last 40 log lines (command above) |
| Many `[omni.rtx.materials] [UsdToMdl] … can not be found: 'C:/Users/radasgupta/Downloads/Collected_Final_Assembly_23_11/…'` | Textures the scene file points at on the PC it was assembled on | Nothing: those surfaces render without that texture |
| `PROBLEMS fleet Stalled` | Vehicles waited for each other and nothing moved for 4 minutes | Send the brief |
| `ON BATTERY` | Windows throttles the PC | Plug it in, run again |
| The WMS tab's Orders view shows a connection error | Expected: there is no shop to list in a scenario run | Nothing |

**Rendering.** The dry run does not draw the 3D viewport (`--render off`, the default; panels stay). To see what rendering costs, run it
three ways and compare `"rtf"` (simulated seconds per real second) in each `dryrun-summary.json`:

```powershell
C:\warehouse-simulation-extensions\storefront\backend\venv\Scripts\python.exe -B tools\dryrun\run.py --out C:\evidence\dry-on --render on
C:\warehouse-simulation-extensions\storefront\backend\venv\Scripts\python.exe -B tools\dryrun\run.py --out C:\evidence\dry-off --render off
C:\warehouse-simulation-extensions\storefront\backend\venv\Scripts\python.exe -B tools\dryrun\run.py --out C:\evidence\dry-headless --render headless
```

`headless` starts Isaac with no window at all. If it fails before `scene_ready` in `dryrun.jsonl`, the warehouse panels need a window;
use `off`.


## Level 5: watch all five vehicles work (live, in the Isaac window)

Use one copy of the extensions only: if you copied the folder into `C:\isaacsim\exts`, delete that copy and start Isaac as below.

**0. Update.** Section 0 must be done once. Then, before every test, close Isaac and get the latest code:

```powershell
git -C C:\warehouse-simulation-extensions pull
& "$HOME\pgsql\bin\pg_ctl.exe" -D "$HOME\pgdata" -l "$HOME\pg.log" start
Test-Path C:\warehouse-simulation-extensions\extensions\warehouse.vehicles\scenes\Final_Assembly.usd
```

The last line must print `True` (else see section 0 step 2). Skip the third if Postgres is already running.

**1. One database, the store's** (once; keep using it). `storefront_live` holds the shop: on its first start it fills itself with the
catalog, 8 retail orders for the carton AMRs and 2 bulk orders for the forklifts (a database that already has products or orders gets none
of this). The extensions keep the warehouse ledger (loads, missions, slots, transports, bay stock) in the same database, in their own schema
`warehouse`, made on the first run; it then takes its bays from the shop's stock locations and keeps its own from there. At each Start the
FMS asks it for 2 replenishment pallets for the forklifts.

```powershell
& "$HOME\pgsql\bin\psql.exe" -U postgres -h localhost -c "CREATE DATABASE storefront_live ENCODING 'UTF8' TEMPLATE template0;"
```

In `C:\warehouse-simulation-extensions\storefront\backend\.env` end `DATABASE_URL` with `/storefront_live`. Keep the database for later
runs; to start again from nothing, drop and create it.

**2. Terminal A, ROS router** (leave it running):

```powershell
cd C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run zenoh
```

Without it no robot hears anything and none moves. **Start simulation** checks for it and says so.

**3. Terminal C, shop API** on port 8001 (8000 is taken on this PC). http://localhost:8001/docs must open. Restart it after every pull: since
2026-12-30 it also places the demo orders that keep one AMR and one AGV at work without anybody shopping.

```powershell
cd C:\warehouse-simulation-extensions\storefront\backend
venv\Scripts\fastapi.exe run --port 8001
```

**4. Terminal B, Isaac Sim**, with the backend's token and database (both read from its `.env`):

```powershell
$env:WAREHOUSE_MISSION_TOKEN = ((Get-Content C:\warehouse-simulation-extensions\storefront\backend\.env | Select-String '^WAREHOUSE_MISSION_TOKEN=').Line -split '=', 2)[1].Trim()
$env:WAREHOUSE_LEDGER_URL = ((Get-Content C:\warehouse-simulation-extensions\storefront\backend\.env | Select-String '^DATABASE_URL=').Line -split '=', 2)[1].Trim()
cd C:\IsaacSim-ros_workspaces\jazzy_ws
pixi run sim --ext-folder C:\warehouse-simulation-extensions\extensions --enable warehouse.simulator --/app/extensions/fsWatcherEnabled=false
```

The **Warehouse Simulator** window opens and loads the warehouse by itself. Wait until its tabs show.

**5. Route lanes.** Nothing to do for a new database: **Start simulation** sets up the authored lanes itself. Two cases need the page
**Setup** → **Routes**:
- **After pulling new code that changes the lanes**: restart Isaac. The delivered lanes are the default from then on: the Overview says
  "older lanes, Start brings the new ones" until **Start simulation** has put them in use. Lanes you draw on top of them and save are kept.
  New on 2026-12-23: the AGVs drive the deck's blue lines. Pass: AGV_01 backs out of its place, then follows the blue line on the floor to
  J2 and along the ASRS; with its pallet back round J2, down the west side of pallet processing, to J1, along the south and up at J3.
  Photograph it from above.
- **To change where the AGVs drive:** **Edit AGV lanes**. Drag a point or bend; **Add bend** and **Draw lane** add to the lanes; a chosen lane
  can be made one-way or deleted, a chosen point placed by its x and y. Then **Use these lanes**.
  Check on the PC that the map follows the mouse exactly (it could not be tried outside Isaac): the point must stay under the pointer. If it does
  not, photograph it and use the x and y fields.

**6. Test each type of robot (new, 2026-12-23).** **Setup** → **Overview** → **Test** on *Pallet AGV*, then *Carton AMR*, then *Trolley AMR*.
The first press starts the simulation by itself with the orders on hold. One robot of that type drives its journey empty and goes back to
its place; the card shows what it waits for and how it ended. **Test again** takes the other robot of the type. Photograph the three cards.

**7. Run.** Press **Start orders** (after tests) or **Start simulation**. It sets up what is missing, one step after the other: lanes, run,
controls, Play, activation. The box at the top of **Overview** names the step, and the whole reason if one fails; correct that and press again.
**Vehicles** tab, Nav2 stacks: all five must go from *starting* to *running*; allow a few minutes. The FMS then hands out the work by itself.
A **fleet RViz** window opens with the stacks: the whole warehouse from above, turned like the deck's layout, with its named areas in colour,
every robot with its name and where it goes, the rest of its path as a dotted line in its own colour, and the three Carter front cameras on
the left. The line along its top says how many robots drive, or what holds them up (red: it needs you), and beside each robot stands what it does
or waits for. Photograph it next to the Isaac viewport. The mouse wheel zooms, a drag with the middle button moves the picture. If it does not open, the
**Run & results** logs show the reason under *Fleet RViz*; turn it off with `--/exts/warehouse.vehicles/fleetRviz=false` if the PC
struggles. Do not set goals in RViz: the FMS owns the fleet.

**The run in one photo.** **Run & results > Results of this run** fills while the run goes on: each robot's top speed and acceleration beside
slide 16's values, the metres it drove and the deliveries. Photograph it once every type of robot has driven empty and with a load. Amber means
more than a tenth off the slide. A speed below it can also mean that the robot had no room to reach it.

**7. Trolley AMR.** Nothing in the shop asks for a trolley, so AMR_03 waits until you do: **Orders & inventory > Transport requests > Send a trolley**.
It takes the open retail orders shown beside the button; an order whose carton was picked up already goes by itself, so place two or three
orders and press it early. The same in terminal D (the database is read from the backend's `.env`, as in step 4); the first three
lines are needed once per terminal, and steps 10 and 11 use them too:

```powershell
$env:WAREHOUSE_LEDGER_URL = ((Get-Content C:\warehouse-simulation-extensions\storefront\backend\.env | Select-String '^DATABASE_URL=').Line -split '=', 2)[1].Trim()
cd C:\warehouse-simulation-extensions\extensions\warehouse.wms\tools
$py = "C:\warehouse-simulation-extensions\storefront\backend\venv\Scripts\python.exe"
& $py -B ledger_cli.py trolley ORD_1007 ORD_1008
```

The trolley leaves only once the shop has committed both orders; if a customer cancelled one first, it is refused and AMR_03 keeps waiting. From staging it goes on to the truck dock by itself, and an
empty trolley comes back to sorting.

**8. What you should see**

| Vehicle | Work |
|---|---|
| AGV_01, AGV_02 | Pallets from ASRS to outbound, then from ASRS and inbound to Stingray |
| AMR_01, AMR_02 | Cartons from AutoStore to packing, then from packing to shipping |
| AMR_03 | The trolley from sorting to staging, then to the truck dock; an empty trolley back to sorting |

A vehicle waiting for another to clear its path is normal. A carton or pallet at shipping disappears 10 simulated seconds after its
receipt: the truck took it, and its place is free for the next one. The scene runs at about 0.2× real time, so movement looks about
five times slower than life, and all ten orders take hours. In the Gazebo run
both forklifts and AMR_02 moved at once, AMR_03 after about 4 simulated minutes and AMR_01 after 7 (about 20 and 35 real minutes here).

**9. Place your own order** (optional). Terminal E, then http://localhost:5173; card 4242 4242 4242 4242, any future expiry and code:

```powershell
cd C:\warehouse-simulation-extensions\storefront\frontend
"VITE_API_URL=http://localhost:8001/api/v1" | Out-File -Encoding ascii .env.local
npm run dev
```

**10. More work in the same databases.** Orders come from the shop: place them in its pages (step 9) and the warehouse picks them up within
a few seconds. More forklift work, in terminal D as set up in step 7:

```powershell
& $py -B ledger_cli.py replenish 1
```

**11. If you stop halfway.** Finished orders stay finished. Start Isaac again and press **Start simulation**: it closes the run that was left
open and starts a new one. The vehicles begin at their parking places and the open orders continue. Only a load that was
*on* a vehicle needs one press: **Setup > Overview** names it with a button **Put down there** (at its destination). The load is set down there
and goes on. Without the window, the same in terminal D: `& $py -B ledger_cli.py put-down PACKING_IN CARTON_1001`.

Pass:
- WMS tab: a load goes planned → placed → in_transit → at_shipping.
- My orders in the browser: Confirmed → Preparing → Packed → Ready for dispatch (refocus the tab).
- Simulator → **Logs** tab: no errors. Anything there carries the source (e.g. `AMR_02 Nav2`, `FMS AGV_01`) and, for known problems, a hint;
  send a screenshot of it with any failure report.
- Terminal D: `& $py -B ledger_cli.py check` prints `"ok": true`.

Obstacle check (new on 2026-12-22, not yet run in Isaac): while a vehicle drives, **Create > Mesh > Cube**, move it onto the lane about 8 m ahead of
the vehicle, on the floor and about 1 m high, then right-click it: **Add > Physics > Collider**. Pass: the vehicle stops about 1 m before it, its job says
"Stopped for Cube; drives on when the way is clear", no other vehicle stops, and it drives on after you delete the cube. An AMR may go round it after
10 s. Do not save the scene afterwards. If a vehicle stops with "no obstacle scan", or for something that belongs to the building, photograph the
job line and the Logs tab.

Disruption checks (new on 2026-12-22, not yet run in Isaac), all under **Run & results > Disruptions** while a pallet or carton is being driven:
- Choose `E116` (the west side of the loop round pallet processing) and **Close for maintenance**. Pass: it says *closing* until it is empty, then *closed: nobody inside*; a pallet assigned after that takes the
  way round (284 m instead of 151 m). **Checked: open again** ends it.
- Choose `J5` and **Pedestrian crossing**. Pass: vehicles wait before it, and it opens by itself 15 simulated seconds after it was clear.
- **Fleet** tab, stop a vehicle that carries a load. Pass: only that vehicle stops and the load stays on it; **Inspected: go on** and it finishes the trip.
- **Stations** tab, take `PACKING_IN` out of service. Pass: queued cartons wait with that reason until **Back in service**.

Charging check: start Isaac with `--/exts/warehouse.fms/batteryScale=30` as well. Pass: a vehicle below 30 % drives to a charger by itself, its level rises
only after *connecting*, and it leaves at 80 % (**Overview**, Battery column; **Setup > Traffic profiles > Chargers**).

If it fails:

| You see | Do |
|---|---|
| The run is running, but no robot moves | Read the box at the top of **Setup > Overview**: it names the reason and what to press. Photograph it, with the **Logs** tab |
| "The robots stand still" on the Overview | Isaac's own clock was paused or stopped, or Isaac was started again: press the green button there (**Resume** or **Start simulation**) |
| "no ROS messages reach it" or "The ROS router is not running" | Start terminal A (step 2), then **Stop** and **Start simulation** |
| A vehicle "has a free path but does not move" | The line says what reaches its wheels. *No speed command*: check terminal A, then **Stop** and **Start simulation**. Speeds, but no motion: it is Isaac's physics or drive: photograph the Overview and Logs |
| "waiting for the 3D models of … to load" | The robot models come from the internet: wait. If it stays, check the PC's internet connection |
| "Scene file … `git lfs pull`" | The scene is only a placeholder: run `git -C C:\warehouse-simulation-extensions lfs pull` |
| A vehicle stays *starting* | Check terminal A is still running. It is restarted once after about 4 minutes, then marked failed. One whose navigation stops while driving is restarted once as well |
| `nav2_mppi_controller` missing in a stack log | `pixi add ros-jazzy-nav2-mppi-controller` in `C:\IsaacSim-ros_workspaces\jazzy_ws`, then restart Isaac |
| `nav2_collision_monitor is not installed` in a stack log | `pixi add ros-jazzy-nav2-collision-monitor` in the same folder, then restart Isaac. Optional: the AMRs drive without this extra layer |
| `Stopped` or "stopped for safety" | Look at the vehicle: it stands still, its load is as shown. Then **Inspected: go on**, on the Overview. No **Stop** needed: the others keep working |
| `RecoveryHold` | **Stop**, then **Start simulation** |
| 401 or 503 in the Logs tab | The token differs or is empty: redo step 4 in a new terminal |
| "The warehouse ledger is not set up" | `WAREHOUSE_LEDGER_URL` was not set in terminal B: redo step 4 in a new terminal |
| `password authentication failed` | The password in `DATABASE_URL` of `storefront\backend\.env` is wrong (terminal B reads it from there) |

## Other paths

| Different… | Do this |
|---|---|
| backend folder | Only if the backend is not this repo's `storefront\backend`: `$env:STOREFRONT_BACKEND = "D:\path\backend"` before the pack, Gate 0 and the dry run |
| Jazzy workspace | `$env:FORKLIFT_NAV2_PIXI_WORKSPACE = "D:\path\jazzy_ws"` before the dry run |
| Postgres port | put it in `DATABASE_URL` in the backend `.env` |
| API port | `--/exts/warehouse.wms/apiUrl=http://localhost:PORT/api/v1` on the `pixi run sim` line |
