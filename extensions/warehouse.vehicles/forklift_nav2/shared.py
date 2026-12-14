"""Load bundled commissioning helpers without enabling another extension."""

import importlib
from pathlib import Path
import sys
import types

SOURCE = Path(__file__).resolve().parent / "commissioned"
PACKAGE = "_forklift_nav2_commissioned"


def load(name):
    if not SOURCE.is_dir():
        raise RuntimeError("Bundled commissioning helpers are missing; restore forklift_nav2\\commissioned")
    if __package__:
        return importlib.import_module(f".commissioned.{name}", __package__)
    if PACKAGE not in sys.modules:
        package = types.ModuleType(PACKAGE)
        package.__path__ = [str(SOURCE)]
        sys.modules[PACKAGE] = package
    return importlib.import_module(f"{PACKAGE}.{name}")
