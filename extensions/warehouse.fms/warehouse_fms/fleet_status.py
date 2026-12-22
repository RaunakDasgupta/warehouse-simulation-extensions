"""One line per vehicle for the operator's fleet table (wireframe S00): what it is doing and which controlled area it stands in.
Pure Python, so pytest covers it."""
from __future__ import annotations

YIELD, TEST, HOME = "YIELD_", "ROUTETEST_", "HOME_"


def zone_at(xy, zones) -> str | None:
    """The first capacity-one area whose bounds hold this point."""
    if xy is None:
        return None
    x, y = xy
    return next((z["name"] for z in zones if z["bounds"][0] <= x <= z["bounds"][2] and z["bounds"][1] <= y <= z["bounds"][3]), None)


def vehicle_state(job, xy, zones, charging: bool = False) -> str:
    """`job` is the vehicle's open movement (None when it has none); `xy` its chassis position (None when it is not in the scene)."""
    if xy is None:
        return "Not in the scene"
    zone = zone_at(xy, zones)
    where = f" · {zone}" if zone else ""
    if job is None:
        return "Charging" if charging else "Available"
    if str(job.load).startswith(YIELD):
        return "Stepping aside"
    if str(job.load).startswith(HOME):
        return "Returning to its holding position" + where
    if str(job.load).startswith(TEST):
        return "Route test" + where
    if job.state == "Waiting":
        return job.detail or "Waiting"
    if job.state in ("Interlocked", "Stopped"):
        return "Stopped" + where + (f" · {job.detail}" if job.detail else "")
    if job.state == "Canceling":
        return "Giving its job back"
    return ("Delivering" if job.index >= 1 else "Moving") + where
