# Warehouse simulation extensions

The `extensions` folder loads in Isaac Sim 6.0.1 as one extension. It starts the six inside it (`warehouse.simulator`, `warehouse.wms`,
`warehouse.fms`, `warehouse.vehicles`, `warehouse.stations`, `warehouse.ui`) and opens one window, **Warehouse Simulator**, with a tab
for each part of the job.

## Install in Isaac Sim

1. Copy the **`extensions`** folder into Isaac Sim's `exts` folder, so you get for example `C:\isaacsim\exts\extensions`.
2. The 767 MB scene `warehouse.vehicles\scenes\Final_Assembly.usd` is in Git LFS: a `git clone` with Git LFS installed (Git for Windows
   includes it) brings it; a ZIP download from GitHub brings only a small pointer file. Its referenced `CommonAssets` folder is not in
   the repo: keep it from `exts.zip`.
3. Start Isaac Sim, open **Window > Extensions** and search for `warehouse` (look under THIRD PARTY if the list is empty). Turn on
   **Warehouse Extensions (loads all six)**. Tick AUTOLOAD to have it start with Isaac Sim. Turning it off stops all six.

Keep one copy only. Two copies have the same extension IDs, and Isaac Sim then picks one of them. If you rename the folder, use at most
one hyphen: Isaac Sim uses the name as the extension's ID and refuses more.

To run it without copying, start Isaac Sim with `--ext-folder <this repo>\extensions --enable warehouse.simulator`.

Driving the vehicles also needs ROS 2 Jazzy with Nav2, the storefront API and its token: [docs/WINDOWS_TEST.md](docs/WINDOWS_TEST.md).

## Layout

| Folder | What it is |
|---|---|
| `extensions/` | The Isaac Sim extensions (this is the folder Isaac Sim loads) |
| `storefront/backend/` | The shop's API (FastAPI, PostgreSQL): orders, cancellations, returns, and the thin order API the warehouse reads |
| `storefront/frontend/` | The shop's web pages (React, Vite) |
| `docs/` | Plan, status, design, Windows test guide |

The shop joined this repo with its history on 2026-12-16; each `storefront/*` folder has its own README and settings.

`extensions/extension.toml` and `extensions/warehouse_pack/` make the folder one extension. Each `extensions/warehouse.*` is a normal
extension with its own `config/extension.toml`. Keep the six next to each other: they read each other's files.
