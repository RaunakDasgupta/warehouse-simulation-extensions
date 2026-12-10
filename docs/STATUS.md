# Status (update at the end of every step)

Last update: 2026-12-11. Next step: **Phase 0 — handoff bug fixes** (awaiting owner go-ahead).

## Works today (evidence: HANDOVER, tests on macOS 2026-12-10)
| Extension | Functional |
|---|---|
| simulator | Window with 9 tabs, scene load, Discover & Validate, commissioning, route author/validate/save, load spawn, run control |
| wms | Storefront HTTP client for all `/simulation/*` calls, WMS tab, order/fulfillment view |
| fms | Queue, priority/aging scheduler, destination reservation, capacity-one traffic grants, corridor interlocks, step-aside, persistent ROS workers, battery model |
| vehicles | Scoped controls, command gate, one Nav2 stack per vehicle (Smac Hybrid + RPP), map export, docking config |
| stations | Slot and transfer workflow rules |
| ui | Theme, widgets, tab hub |
Live: Gate 0 passed on the Windows workstation (API, ROS bridge, AGV_01 wheel motion). 31/31 API race cases.

## Broken or missing
| # | Item | Phase |
|---|---|---|
| 1 | Placement never posted (worker sends arrived/done/idle in one poll) | 0 |
| 2 | Departure marked released before the ledger accepts it | 0 |
| 3 | Mission status update not retried on failure | 0 |
| 4 | Manual handoff buttons overwrite an in-flight ledger call | 0 |
| 5 | Storefront `/simulation/*` API and warehouse pages are **not in the GitHub storefront repos** | 0b |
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
