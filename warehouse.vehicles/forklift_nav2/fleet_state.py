"""Per-robot state lines for the Vehicles window. Reads only what is authored or measured; anything else says 'not reported'."""

import math

from .fleet_roster import ROOT

NOT_REPORTED = "not reported"


def _number(value, unit, digits=2):
    return f"{value:.{digits}f} {unit}" if isinstance(value, (int, float)) and math.isfinite(value) else NOT_REPORTED


def details(stage, row, live, pose=None):
    """Lines for one roster row. `live`: the IDs with scoped controls; `pose`: (x, y) measured from the chassis, or None."""
    record = stage.GetPrimAtPath(f"{ROOT}/{row.name}")

    def attribute(name):
        value = record.GetAttribute(f"warehouse:{name}").Get() if record else None
        return value

    radius = attribute("loadedRadius")
    owner = "scoped controls (Vehicles window)" if row.name in live else "none (no command subscriber)"
    return [
        f"Pose: {_number(pose[0], 'm', 1) + ', ' + _number(pose[1], 'm', 1) if pose else NOT_REPORTED}  |  Controller: {owner}",
        f"Battery (authored start): {_number(attribute('batteryPercent'), '%', 0)}  |  "
        f"Loaded radius: {_number(radius, 'm') if isinstance(radius, (int, float)) and radius > 0 else 'not measured'}",
        f"Approved for dispatch: {'yes' if row.ready else 'no'}  |  Commissioned: {'yes' if row.name in live else 'no'}",
    ]
