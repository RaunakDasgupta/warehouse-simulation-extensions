"""Endpoints built from the Version 8 site register (warehouse.simulator/config/site_v8.json)."""
import json
from pathlib import Path

from .endpoint import Endpoint

# shortcut: Stations reads the Simulator's file by path, since warehouse.simulator depends on it (no import back); RB.10 inverts the
# dependencies and this becomes warehouse_simulator.contracts.site
FILE = Path(__file__).resolve().parents[3] / "warehouse.simulator" / "config" / "site_v8.json"


def read_register(path=FILE):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def endpoints_from_register(data, timings=None):
    """One endpoint per handoff interface; capacity from the register, else one physical slot (arch slide 116).
    `timings` maps an interface ID to (release_interval, process_seconds), both optional."""
    timings = timings or {}
    endpoints = {}
    for i in data["interfaces"]:
        roles = set(i["roles"])
        release, process = timings.get(i["id"], (None, None))
        endpoints[i["id"]] = Endpoint(i["id"], i.get("capacity") or 1, releases=bool(roles & {"source_release", "pickup"}),
                                      accepts="delivery" in roles, release_interval=release, process_seconds=process)
    return endpoints


def steady_interval(per_hour, sources):
    """Seconds between releases at each of `sources` endpoints for an hourly demand (V8 slide 16), the 'derived' basis of slide 27."""
    return 3600.0 * sources / per_hour
