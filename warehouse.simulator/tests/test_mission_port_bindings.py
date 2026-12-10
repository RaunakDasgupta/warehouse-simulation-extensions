from pathlib import Path
import math

from PIL import Image
import pytest
from pxr import Sdf, Usd, UsdGeom
import yaml


ROOT = Path(__file__).resolve().parents[1]
LEGS = {
    "RetailToPacking": ("carton", "AUTOSTORE_OUT", "PACKING_IN"),
    "RetailToShipping": ("carton", "PACKING_OUT", "SHIPPING_IN"),
    "BulkToOutbound": ("pallet", "ASRS_OUT", "OUTBOUND_PALLET"),
    "InboundToStingray": ("pallet", "INBOUND_OUT", "STINGRAY_IN"),
    "AsrsToStingray": ("pallet", "ASRS_OUT", "STINGRAY_IN"),
    "TrolleyToStaging": ("trolley", "SORTING_OUT", "TROLLEY_STAGING"),
}


@pytest.fixture(scope="module")
def fleet():
    stage = Usd.Stage.OpenMasked(str(ROOT / "Final_Assembly.usd"), Usd.StagePopulationMask(
        ["/World/Fleet/Ports", "/World/Fleet/Missions"]), Usd.Stage.LoadNone)
    assert stage.GetPrimAtPath("/World/Fleet/Ports"), "Tagged scene must compose the mission ports"
    stage.ExpandPopulationMask()
    return stage


@pytest.mark.parametrize("name,leg", LEGS.items())
def test_real_journey_roles_and_access_points(fleet, name, leg):
    route = fleet.GetPrimAtPath("/World/Fleet/Missions/" + name)
    assert route.GetAttribute("warehouse:role").Get() == leg[0]
    for relation, port in zip(("warehouse:source", "warehouse:destination"), leg[1:]):
        assert route.GetRelationship(relation).GetTargets() == [Sdf.Path("/World/Fleet/Ports/" + port)]


def test_provisional_ports_resolve_to_station_geometry_and_free_map_cells(fleet):
    map_path = Path(fleet.GetPrimAtPath("/World/Fleet").GetAttribute("warehouse:map").Get().resolvedPath)
    metadata = yaml.safe_load(map_path.read_text())
    ox, oy, _ = metadata["origin"]
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    poses = UsdGeom.XformCache()
    with Image.open(map_path.with_name(metadata["image"])) as image:
        for port in fleet.GetPrimAtPath("/World/Fleet/Ports").GetChildren():
            assert port.GetAttribute("warehouse:allowsNewLoad").Get() == (
                port.GetName() in {"AUTOSTORE_OUT", "ASRS_OUT", "INBOUND_OUT", "SORTING_OUT"})
            assert port.GetAttribute("warehouse:dockingValidated").Get() is False
            station, = port.GetRelationship("warehouse:station").GetTargets()
            box = bounds.ComputeWorldBound(fleet.GetPrimAtPath(station)).ComputeAlignedRange()
            assert not box.IsEmpty(), station
            position = poses.GetLocalToWorldTransform(port).ExtractTranslation()
            nearest = [min(max(v, lo), hi) for v, lo, hi in zip(position, box.GetMin(), box.GetMax())]
            assert math.dist(position[:2], nearest[:2]) <= 3.5, port.GetName()
            col = math.floor((position[0] - ox) / metadata["resolution"])
            row = image.height - 1 - math.floor((position[1] - oy) / metadata["resolution"])
            assert image.getpixel((col, row)) == 255, port.GetName()
            role, = {leg[0] for leg in LEGS.values() if port.GetName() in leg[1:]}
            # Illustrative loaded envelopes plus the launcher's padding, not docking approval.
            radius = ({"carton": 0.65, "trolley": 1.25, "pallet": 1.79}[role] + 0.15) / metadata["resolution"]
            extent = math.ceil(radius)
            for dy in range(-extent, extent + 1):
                for dx in range(-extent, extent + 1):
                    if math.hypot(dx, dy) <= radius:
                        assert image.getpixel((col + dx, row + dy)) == 255, port.GetName()
