"""Where a parked, idle vehicle can step aside so another vehicle's granted path is clear."""

import math
from pathlib import Path

RINGS = (4.0, 6.0, 8.0, 11.0, 15.0, 20.0)  # metres from the vehicle's current position, nearest first
BEARINGS = 24
FREE_ABOVE = 205  # a trinary map pixel brighter than this is free (the free_thresh 0.196 of a negate=0 map); everything else is obstacle or unknown


def aside_spot(origin, radius, avoid, others, free, margin=0.6, gap=0.5):
    """The nearest place for a vehicle of `radius` at `origin` to wait: free in the map, clear of every path in `avoid` ([(points, radius)]) and
    of the other parked vehicles ([(xy, radius)]). Among the candidates on the nearest ring that has any, the one farthest from the paths wins.
    Returns (x, y, heading) with the heading pointing away from `origin`, or None."""
    for ring in RINGS:
        best = None
        for k in range(BEARINGS):
            heading = math.tau * k / BEARINGS
            x, y = origin[0] + ring * math.cos(heading), origin[1] + ring * math.sin(heading)
            if not free(x, y, radius + margin):
                continue
            if any(math.dist((x, y), other) < radius + size + 1.0 for other, size in others):
                continue
            clearance = min((min(math.dist((x, y), p) - radius - size for p in points) for points, size in avoid if points), default=math.inf)
            if clearance < margin + gap:
                continue
            if best is None or clearance > best[0]:
                best = (clearance, x, y, heading)
        if best is not None:
            return best[1], best[2], best[3]
    return None


class FreeSpace:
    """Free-space lookups on the Nav2 occupancy map: `free(x, y, radius)` is True when the whole disk is on known-free cells."""

    def __init__(self, yaml_path):
        import numpy as np
        import yaml
        from PIL import Image

        meta = yaml.safe_load(Path(yaml_path).read_text(encoding="utf-8"))
        pixels = np.array(Image.open(Path(yaml_path).parent / meta["image"]).convert("L"))
        self._free = (255 - pixels if meta.get("negate") else pixels) > FREE_ABOVE
        self._res, self._origin = float(meta["resolution"]), meta["origin"]
        self._np, self._disks = np, {}

    def _disk(self, cells):
        if cells not in self._disks:
            axis = self._np.arange(-cells, cells + 1)
            self._disks[cells] = (axis[:, None] ** 2 + axis[None, :] ** 2) <= cells * cells
        return self._disks[cells]

    def __call__(self, x, y, radius):
        cells = max(1, int(math.ceil(radius / self._res)))
        height, width = self._free.shape
        col = int((x - self._origin[0]) / self._res)
        row = height - 1 - int((y - self._origin[1]) / self._res)
        if not (cells <= col < width - cells and cells <= row < height - cells):
            return False
        window = self._free[row - cells:row + cells + 1, col - cells:col + cells + 1]
        return bool(window[self._disk(cells)].all())
