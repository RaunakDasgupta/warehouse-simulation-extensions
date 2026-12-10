import math
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ext = SimpleNamespace(IExt=object)
with patch.dict(sys.modules, {"omni": SimpleNamespace(ext=ext), "omni.ext": ext, "carb": SimpleNamespace()}):
    from warehouse_fms import yield_spot


def open_field(x, y, radius):
    return True


def test_spot_is_clear_of_the_blocked_path_and_other_vehicles():
    path = [(float(x), 0.0) for x in range(-30, 31)]  # a long corridor along the x axis through the parked vehicle
    x, y, heading = yield_spot.aside_spot((0.0, 0.0), 1.0, [(path, 1.5)], [((0.0, -5.0), 1.0)], open_field)
    assert min(math.dist((x, y), p) for p in path) >= 1.0 + 1.5 + 1.1
    assert math.dist((x, y), (0.0, -5.0)) >= 3.0
    assert y > 0  # the only side that is clear of both the path and the other vehicle
    assert math.dist((x, y), (0.0, 0.0)) == pytest.approx(math.hypot(x, y)) and 0 <= heading < math.tau


def test_spot_respects_the_map_and_gives_up_when_nothing_fits():
    only_east = lambda x, y, radius: x > 3.0
    x, y, _ = yield_spot.aside_spot((0.0, 0.0), 1.0, [], [], only_east)
    assert x > 3.0
    assert yield_spot.aside_spot((0.0, 0.0), 1.0, [], [], lambda x, y, radius: False) is None


def test_free_space_reads_the_occupancy_map(tmp_path):
    import numpy as np
    from PIL import Image

    pixels = np.full((100, 100), 254, dtype=np.uint8)
    pixels[40:60, 60:62] = 0  # a wall 1 m east of the origin cell column, 0.05 m cells
    pixels[0:10, 0:10] = 205  # unknown counts as blocked
    Image.fromarray(pixels).save(tmp_path / "m.png")
    (tmp_path / "m.yaml").write_text("image: m.png\nresolution: 0.05\norigin: [0.0, 0.0, 0.0]\nnegate: 0\n", encoding="utf-8")
    space = yield_spot.FreeSpace(tmp_path / "m.yaml")
    assert space(1.0, 2.5, 0.3)  # row 50 of 100 is y = 2.5 m; x = 1.0 m is column 20
    assert not space(3.0, 2.5, 0.3)  # touches the wall at column 60 (x = 3.0 m)
    assert not space(0.2, 4.8, 0.3)  # unknown corner
    assert not space(-1.0, 2.5, 0.3)  # outside the map
