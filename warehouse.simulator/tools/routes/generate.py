"""Generate a first-draft route network from the fleet scene and its occupancy map.

    python tools\\routes\\generate.py                # report only
    python tools\\routes\\generate.py --write        # also write config\\fleet_routes.usda

The draft still has to be validated, saved as a revision and activated; this tool changes nothing else.
"""
import argparse
import importlib.util
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FMS = ROOT.parent / "warehouse.fms" / "warehouse_fms"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, FMS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="write config/fleet_routes.usda")
    parser.add_argument("--factor", type=int, default=5, help="map pixels per planning cell")
    args = parser.parse_args()
    rn = load("route_network", "route_network.py")
    gen = load("route_generator", "route_generator.py")
    scene = load("route_scene", "route_scene.py")
    usd = load("route_network_usd", "route_network_usd.py")
    from pxr import Usd

    stage = Usd.Stage.OpenMasked(str(ROOT / "Final_Assembly.usd"), Usd.StagePopulationMask(["/World/Fleet"]), Usd.Stage.LoadNone)
    stage.ExpandPopulationMask()
    asset = stage.GetPrimAtPath("/World/Fleet").GetAttribute("warehouse:map").Get()
    started = time.time()
    grid = gen.Grid.from_map(asset.resolvedPath, args.factor)
    spec = scene.scene_spec(stage, clearance=gen.Clearance(grid))
    result = gen.generate(grid, spec.ports, spec.docks, spec.journeys, spec.radii, gen.Params(), scene.port_headings(stage))
    network = rn.Network.from_dict(result.network)
    print(f"map {asset.resolvedPath}\ngrid {grid.rows}x{grid.cols} cells of {grid.res} m, built in {time.time() - started:.0f} s")
    kinds = {}
    for node in network.nodes.values():
        kinds[node.kind] = kinds.get(node.kind, 0) + 1
    print(f"{len(network.nodes)} nodes {kinds}, {len(network.edges)} lanes, {len(network.resources)} junction resources")
    print(f"network hash {network.hash()}")
    print("unrouted:", result.unrouted or "none")
    print(f"{len(result.issues)} validation issue(s)")
    for issue in result.issues[:40]:
        print(f"  [{issue.code}] {issue.subject}: {issue.message}")
    if args.write:
        target = ROOT / "config" / "fleet_routes.usda"
        usd.write_usda(result.network, target, doc="Draft route network generated from the occupancy map and docking poses. "
                       "Validate, save as a revision and activate before the fleet uses it.")
        print("wrote", target)
    return 1 if result.issues or result.unrouted else 0


if __name__ == "__main__":
    raise SystemExit(main())
