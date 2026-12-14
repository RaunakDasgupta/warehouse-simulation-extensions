# Warehouse simulation extensions

Six Isaac Sim 6.0.1 extensions for a 5-vehicle warehouse: `warehouse.simulator` (start here), `warehouse.wms`, `warehouse.fms`,
`warehouse.vehicles`, `warehouse.stations` and `warehouse.ui`.

## Install in Isaac Sim

1. Copy this folder into Isaac Sim's `exts` folder (for example `C:\isaacsim\exts`) and name the copy **`warehouse_simulation`**.
   The name matters: Isaac Sim uses it as the extension's ID and ignores a folder with two or more hyphens, such as
   `warehouse-simulation-extensions`.
2. Add the 767 MB scene if it is not there (a GitHub download does not include it): copy `warehouse.vehicles\scenes\Final_Assembly.usd`
   from `exts.zip` to the same place in this folder.
3. Start Isaac Sim, open **Window > Extensions** and search for `warehouse` (look under THIRD PARTY if the list is empty). Turn on
   **Warehouse Simulation (all six extensions)**. This is needed once: the six are then listed, also after a restart.
4. Turn on **Warehouse Simulator**. It starts the other five and opens the scene.

Keep one copy only. Two copies have the same extension IDs, and Isaac Sim then picks one of them.

To leave the folder somewhere else, under any name, do one of these in place of steps 1 and 3:
- **Window > Extensions**, settings (gear), **+**, and enter the full path of this folder;
- start with `--ext-folder <this folder> --enable warehouse.simulator`.

Driving the vehicles also needs ROS 2 Jazzy with Nav2, the storefront API and its token: [docs/WINDOWS_TEST.md](docs/WINDOWS_TEST.md).

## Layout

`extension.toml` and `warehouse_pack/` make this folder an extension that lists the six. Each `warehouse.*` folder is a normal
extension with its own `config/extension.toml`. Keep the six next to each other: they read each other's files.
