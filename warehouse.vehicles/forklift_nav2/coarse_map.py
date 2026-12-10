"""A coarser copy of the Nav2 map for the fleet stacks.

The warehouse map is 3087 x 4579 cells at 0.05 m. Five Nav2 stacks each holding a global and a local costmap of that size are too slow to
answer parameter and action calls, so the stacks plan on 0.15 m cells instead. A coarse cell is occupied if any source pixel was, unknown
if most of its pixels were, and free otherwise, so the coarse map is never more permissive than the original about obstacles.
The copy goes to the temp folder: writing inside an extension folder makes Kit reload the extension.
"""

from pathlib import Path
import tempfile

FACTOR = 3
OCCUPIED_BELOW, FREE_FROM = 100, 250  # grey levels of a trinary map image (the source map uses occupied_thresh 0.65, free_thresh 0.196)
OCCUPIED_VALUE, UNKNOWN_VALUE, FREE_VALUE = 0, 205, 254


def coarse_map(yaml_path, factor=FACTOR, folder=None):
    """Return the path of a `factor`-times coarser copy of the map (made in the temp folder, reused while the source is unchanged)."""
    import numpy as np
    import yaml
    from PIL import Image

    source = Path(yaml_path)
    meta = yaml.safe_load(source.read_text(encoding="utf-8"))
    image_path = source.parent / meta["image"]
    target = Path(folder or Path(tempfile.gettempdir()) / "warehouse_fleet_maps")
    target.mkdir(parents=True, exist_ok=True)
    stem = f"{source.parent.name}_x{factor}"
    out_yaml, out_png = target / f"{stem}.yaml", target / f"{stem}.png"
    newest = max(source.stat().st_mtime, image_path.stat().st_mtime)
    if out_yaml.is_file() and out_png.is_file() and min(out_yaml.stat().st_mtime, out_png.stat().st_mtime) >= newest:
        return str(out_yaml)
    pixels = np.array(Image.open(image_path).convert("L"))
    if meta.get("negate"):
        pixels = 255 - pixels
    rows, cols = (-(-size // factor) * factor for size in pixels.shape)
    padded = np.full((rows, cols), UNKNOWN_VALUE, dtype=np.uint8)
    padded[:pixels.shape[0], :pixels.shape[1]] = pixels
    blocks = padded.reshape(rows // factor, factor, cols // factor, factor).transpose(0, 2, 1, 3).reshape(rows // factor, cols // factor, -1)
    occupied = (blocks < OCCUPIED_BELOW).any(axis=2)
    unknown = ~occupied & ((blocks < FREE_FROM).mean(axis=2) >= 0.5)
    coarse = np.where(occupied, OCCUPIED_VALUE, np.where(unknown, UNKNOWN_VALUE, FREE_VALUE)).astype(np.uint8)
    # the image's top row is the map's highest y, so the padding added at the bottom would shift the origin
    pad_rows = rows - pixels.shape[0]
    origin = list(meta["origin"])
    origin[1] -= pad_rows * float(meta["resolution"])
    Image.fromarray(coarse).save(out_png)
    out_yaml.write_text(yaml.safe_dump({**meta, "image": out_png.name, "resolution": float(meta["resolution"]) * factor,
                                        "origin": origin, "negate": 0}), encoding="utf-8")
    return str(out_yaml)
