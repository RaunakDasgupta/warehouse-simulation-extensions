# cuOpt: what we know (2026-12-15)

Branch `cuopt` only. `main` keeps the Nav2-only plan. This branch's plan (`PROJECT_PLAN.md`) uses cuOpt for job planning; Nav2 still
drives and the FMS traffic rules still decide who may move.

## What cuOpt does and does not do
- Does: which vehicle takes which job and in what order (pickup-delivery, capacities, time windows, vehicle types, breaks), on a
  cost or travel-time table or a waypoint graph. Also LP/MILP.
- Does not: paths that fit a vehicle, path following, obstacle avoidance, docking, conflicts between vehicles or deadlock. So it
  cannot replace Nav2 or the traffic rules.
- Today's scheduler (`fleet_scheduler.plan_assignments`) is greedy: priority order, nearest idle vehicle by straight-line distance.

## Where it can run
The workstation cannot use WSL (owner, 2026-12-15), so level 3c in `WINDOWS_TEST.md` (cuOpt in WSL2) cannot be run as written.

| Route | Possible | Notes |
|---|---|---|
| Native Windows (pip, conda, pixi) | No | Every cuOpt 26.10.1 package is Linux only (manylinux wheels; conda `nvidia` channel linux-64/aarch64) |
| Build for Windows from source | No | Unsupported |
| Docker Desktop | No | GPU in containers only with the WSL2 backend |
| Linux VM on the workstation | No | GPU partitioning to Linux guests: data-centre cards only; whole-GPU passthrough takes the GPU from Isaac |
| Dual-boot Linux, Isaac on Linux too | Not before 24 Dec | Reverses the Windows 11 decision; Gate 0 and ROS setup redone |
| Separate Linux PC with an NVIDIA GPU (Volta or newer) | Yes | Same server and `tools/cuopt/check.py --url http://<pc>:5000` |
| Cloud GPU (e.g. NVIDIA Brev) | Yes | Hourly cost, internet delay, data leaves the site; owner signs in |
| NVIDIA hosted API | Live, access unconfirmed | See below |
| CPU stand-in on Windows: Google OR-Tools | Yes (not cuOpt) | Native Windows wheels; same problem types; tens of jobs solve in well under a second |

pixi (in a Linux environment) resolves with channels `rapidsai`, `conda-forge`, `nvidia` in that order (`nvidia` first fails on
`nccl`): cuOpt 26.10.01, CUDA 12, 269 packages, about 2.8 GB.

## NVIDIA hosted API
- Submit: `POST https://optimize.api.nvidia.com/v1/nvidia/cuopt`; poll: `GET https://optimize.api.nvidia.com/v1/status/{NVCF-REQID}`
  while it answers 202. Bearer API key from the cuOpt page on build.nvidia.com ("Get API Key").
- Body wraps the self-hosted format: `{"action": "cuOpt_OptimizedRouting", "data": {cost_matrix_data, fleet_data, task_data,
  solver_config}}`. Over about 200 KB needs an asset upload.
- 2026-12-15: an empty request without a key got `401 Unauthorized` in 0.16 s, so the service is up.
- Unknown until a key is tried: whether a free developer key may call it (the spec cites the NVIDIA AI Enterprise licence; no price,
  trial or credits stated), rate limits, response time. The spec is labelled cuOpt 24.03, older than the 26.10 server.
- Keep data anonymous: send port-to-port travel-time tables and job index pairs, not names, contents or the map.
- Live use needs the greedy scheduler as fallback: an outage or slow answer must never stop dispatch.

## Sources
- https://docs.nvidia.com/cuopt/user-guide/latest/routing-features.html
- https://docs.nvidia.com/cuopt/user-guide/latest/system-requirements.html
- https://docs.api.nvidia.com/nim/reference/nvidia-cuopt
- https://docs.api.nvidia.com/nim/reference/nvidia-cuopt-statuspolling
- https://docs.docker.com/desktop/features/gpu/
- cuOpt v26.10.01 source (`python/cuopt_server/cuopt_server/cuopt_service.py`, `webserver.py`)
