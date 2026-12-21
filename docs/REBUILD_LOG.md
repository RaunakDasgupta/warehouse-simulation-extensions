# Rebuild log: what each step changed

One entry per step of `REBUILD_PLAN.md` (owner, 2026-12-21): the key changes, what was there before and what is there now. The scene
check numbers come from `python extensions/warehouse.simulator/warehouse_simulator/contracts/scene_check.py
extensions/warehouse.simulator/Final_Assembly.usd extensions/warehouse.simulator/config/fleet_routes.usda` (read-only, about 1 s).

## RB.1 Contracts and registers (2026-12-21)
| Area | Before | Now |
|---|---|---|
| Deck asset contracts (arch 111–119) | Written only in the deck; no code knew the property names | `warehouse_simulator/contracts/schema.py`: every authored `warehouse:` property of the common, robot, load, station, access-point, route and environment contracts, with USD type, required / conditional rule and allowed tokens |
| Version 8 site | Only in the slides; the code knew scene coordinates only | `config/site_v8.json` read by `contracts/site.py`: the frame and the scene's transform (−90°, offset −94.6, −48.2), 23 zones, docks D1–D5, the three vehicle types (load class, batch, control, network, charger and holding zone, candidate count), 23 handoff interfaces from slide 26 with load class, roles and capacity, holding H1 / H2, 3 + 3 + 1 charging positions |
| Link between the slides and today's scene | None | Each interface names the scene ports that play it today; six ports with no Version 8 counterpart are listed with the reason (`legacyPorts`) |
| Checking the scene | Discover & Validate checked the project's own names only | `contracts/validator.py` (pure) + `usd_view.py` (pxr) + `scene_check.py` (runner): missing or mistyped properties, disallowed tokens, dangling relationships, register bindings, distance of each bound port and charger from its Version 8 anchor |
| Environment contract | `/World` had no layout identity | `fleet_missions.usda`: `warehouse:layoutId`, `layoutRevision`, `mapProfileId` (the current map's folder name). No geometry touched |
| Tests | — | `tests/test_contracts.py`, 19 tests (local, gitignored). Simulator suite 208 passed, 1 skipped (was 189); FMS 136 passed, 23 skipped (unchanged) |

Scene check now: **737 errors, 19 gaps, 15 notes**. The errors are deck property names no prim carries yet (access points, stations,
robots, load templates, route nodes, edges and zones); the AMR robot errors also reflect that the Nova Carter payload is not on the Mac.
The gaps are the interfaces the scene does not have yet (D1–D5, inbound buffer slots, processing faces, palletizer, three of four pick
faces, packing, the Unbox sorter, the Z16 chargers). Notes worth knowing for RB.4–RB.6:
- ASRS_OUT / ASRS_OUT_2 sit at the scene ASRS's east end, 25.6 / 29.7 m from the slide 26 anchor on its south face.
- AUTOSTORE_OUT faces the replenishment side, 16.7 m from the first pick face.
- Packing (Z09) and the Unbox sorter (Z11) have no geometry in the scene; today's "packing" ports use the decanting tables (Z06).
- The iw.hub (trolley) charger model stands 60.5 m from Z17, near Z16; the forklift charger is 11.4 m from the Z15 approach.
- INBOUND_OUT (3.7 m), TROLLEY_STAGING (6.8 m) and OUTBOUND_PALLET (8.1 m) are close to their anchors.

Not done in RB.1: the validator is not yet shown in the Simulator's Discover & Validate (it is a script and a library); ports, robots
and routes are migrated to the deck names in the robot steps that use them (RB.4–RB.6).
