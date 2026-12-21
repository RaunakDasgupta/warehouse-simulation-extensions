"""Validate a composed scene read-only:  python scene_check.py ROOT.usd [EXTRA_LAYER ...] [--site site_v8.json]

Extra layers (e.g. the route draft) are stacked in the in-memory session layer, so no file on disk changes.
"""
import argparse
import sys
from pathlib import Path

DEFAULT_SITE = Path(__file__).resolve().parents[2] / "config" / "site_v8.json"


def main(argv):
    from pxr import Usd

    from .site import load_site
    from .usd_view import UsdStageView
    from .validator import summary, validate

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root")
    parser.add_argument("layers", nargs="*")
    parser.add_argument("--site", default=str(DEFAULT_SITE))
    args = parser.parse_args(argv)
    stage = Usd.Stage.Open(args.root)
    for layer in args.layers:
        stage.GetSessionLayer().subLayerPaths.append(str(Path(layer).resolve()))
    issues = validate(UsdStageView(stage), load_site(args.site))
    print(summary(issues))
    return 1 if any(i.level == "error" for i in issues) else 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from contracts.scene_check import main as run

    sys.exit(run(sys.argv[1:]))
