"""A stand-in FMS owner for the Simulator window harness: the real page layout, the real scene, the real occupancy map and the authored route
draft. Vehicle positions and the queue are SAMPLE values (no run is active)."""
import sys
from pathlib import Path
from types import SimpleNamespace

from pxr import Usd

ROOT = Path(__file__).resolve().parents[2]
SIM = ROOT.parent / "warehouse.simulator"
for folder in (ROOT, SIM / "warehouse_simulator", ROOT.parent / "warehouse.vehicles", ROOT.parent / "warehouse.stations", ROOT.parent / "warehouse.wms"):
    sys.path.insert(0, str(folder))

from warehouse_fms import route_network as rn, route_network_usd as usd, window  # noqa: E402
from warehouse_fms.fleet_scene import RouteMap  # noqa: E402
from warehouse_fms.route_preflight import ROUTES, VEHICLE_ROLES  # noqa: E402


def owner(stage):
    network = rn.Network.from_dict(rn.Network.from_dict(usd.read_usda(SIM / "config" / "fleet_routes.usda")).to_dict())
    route_map = RouteMap(stage.GetPrimAtPath("/World/Fleet").GetAttribute("warehouse:map").Get().resolvedPath)
    poses = {"AGV_01": (-13.0, -75.0), "AGV_02": (-13.0, -83.0), "AMR_01": (-60.0, -130.0), "AMR_02": (-30.0, -200.0), "AMR_03": (-76.0, -262.0)}
    ext = SimpleNamespace(stage=stage, routes=sorted(ROUTES), vehicle_ids=list(VEHICLE_ROLES), selected=None)
    for name in ("_act", "_select", "_activate_draft", "_discover", "_select_rig", "_check", "_dispatch", "_release", "_placed", "_clear"):
        setattr(ext, name, lambda *a, **k: None)
    ext.ops = SimpleNamespace(replan=lambda *a: None, cancel=lambda *a: None)

    def build_page():
        window.build_page(ext)
        image = route_map.render(poses, (), (), [("Source", (-45.0, -129.0)), ("Destination", (-75.9, -262.4))], network)
        ext.provider.set_bytes_data(list(image.tobytes()), list(image.size))
        ext.revision_pill.set("Revision 1 active", True)
        ext.revision_label.text = f"Route revision 1 active  |  {len(network.nodes)} nodes, {len(network.edges)} lanes, {len(network.zones())} controlled areas  |  validated: yes"
        for vehicle, role in VEHICLE_ROLES.items():
            ext.rows[vehicle].text = f"{role}  |  Not commissioned"
        ext.journey.text = "AUTOSTORE_OUT  ->  PACKING_IN  |  Docking not approved"
        ext.queue_label.text = "Queue: empty"
        ext.held_label.text = "Held resources: none"
        ext.status.text = "Fleet discovered. Check the selected route for docking or dispatch blockers."
        ext.movements_box.rebuild()

    ext.build_page = build_page
    return ext
