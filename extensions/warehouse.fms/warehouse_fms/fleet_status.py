"""One line per vehicle for the operator's fleet table (wireframe S00): what it is doing and which controlled area it stands in.
Pure Python, so pytest covers it."""
from __future__ import annotations

YIELD, TEST, HOME, CHARGE = "YIELD_", "ROUTETEST_", "HOME_", "CHARGE_"
CHARGER = {"reserved": "Reserved a charger", "connecting": "Connecting to its charger", "charging": "Charging",
           "disconnecting": "Disconnecting from its charger"}


def zone_at(xy, zones) -> str | None:
    """The first capacity-one area whose bounds hold this point."""
    if xy is None:
        return None
    x, y = xy
    return next((z["name"] for z in zones if z["bounds"][0] <= x <= z["bounds"][2] and z["bounds"][1] <= y <= z["bounds"][3]), None)


def vehicle_state(job, xy, zones, charger: str | None = None, low: bool = False, out: bool = False,
                  navigation: str = "") -> str:
    """`job` is the vehicle's open movement (None when it has none); `xy` its chassis position (None when it is not in the scene);
    `charger` the state of the charger it uses; `low`: it needs a charge; `navigation`: the state of its Nav2 stack."""
    if xy is None:
        return "Not in the scene"
    zone = zone_at(xy, zones)
    where = f" · {zone}" if zone else ""
    if out:
        return "Out of service" + where
    if job is None and navigation.startswith("failed"):
        return "Navigation" + (" " + navigation).rstrip()
    if job is None and navigation == "starting":
        return "Starting its navigation"
    if job is None:
        return CHARGER.get(charger) or ("Waiting for a charger" if low else "Available")
    if str(job.load).startswith(YIELD):
        return "Stepping aside"
    if str(job.load).startswith(HOME):
        return "Returning to its holding position" + where
    if str(job.load).startswith(CHARGE):
        return "Driving to its charger" + where
    if str(job.load).startswith(TEST):
        return "Route test" + where
    if job.state == "Waiting":
        return job.detail or "Waiting"
    if job.state in ("Interlocked", "Stopped"):
        return "Stopped" + where + (f" · {job.detail}" if job.detail else "")
    if job.state == "Canceling":
        return "Giving its job back"
    return ("Delivering" if job.index >= 1 else "Moving") + where
