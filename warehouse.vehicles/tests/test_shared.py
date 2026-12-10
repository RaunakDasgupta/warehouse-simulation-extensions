import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
from types import ModuleType
import sys


root = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("shared_test", root / "forklift_nav2" / "shared.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SharedTests(unittest.TestCase):
    def test_kit_helpers_keep_the_vehicle_package_parent(self):
        package = ModuleType("test_vehicle")
        package.__path__ = [str(module.SOURCE.parent)]
        with patch.dict(sys.modules, {"test_vehicle": package}), patch.object(module, "__package__", "test_vehicle"):
            helper = module.load("physics")
            self.assertEqual(helper.__package__, "test_vehicle.commissioned")

    def test_helpers_load_from_inside_this_extension_without_a_sibling(self):
        self.assertEqual(module.SOURCE, root / "forklift_nav2" / "commissioned")
        for name in ("physics", "occupancy", "physical_motion", "steering_navigation"):
            with self.subTest(module=name):
                helper = module.load(name)
                self.assertEqual(Path(helper.__file__).parent, module.SOURCE)

