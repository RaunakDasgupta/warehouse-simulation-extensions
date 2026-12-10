import importlib.util
import math
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location(
    "routing_test", Path(__file__).parents[1] / "forklift_nav2" / "routing.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RoutingTests(unittest.TestCase):
    def test_time_not_distance_is_the_primary_route_cost(self):
        straight = [(i / 10, 0, 0) for i in range(101)]
        curved = [(2 * math.sin(i / 100), 2 * (1 - math.cos(i / 100)), i / 100)
                  for i in range(401)]
        direct, detour = module.path_cost(curved), module.path_cost(straight)
        self.assertLess(direct[2], detour[2])
        self.assertGreater(direct[0], detour[0])

    def test_route_options_use_exact_staging_and_an_optional_flow_aligned_h2(self):
        goal = {"transit": [[4, 0, math.pi], [5, 0, math.pi]], "via": [2, 1, 0]}
        options = module.route_options((0, 0, 0), goal)
        self.assertEqual(len(options), 4)
        self.assertEqual(options[0]["poses"], [[4, 0, math.pi]])
        self.assertEqual(options[1]["poses"][-1], goal["transit"][0])
        self.assertAlmostEqual(options[1]["poses"][0][2], math.atan2(-1, 2))
        self.assertEqual(options[-1]["candidate"], 1)
        self.assertGreater(options[1]["lower_bound"], options[0]["lower_bound"])

    def test_long_searches_include_a_flow_aligned_midpoint_without_replacing_h2(self):
        start = [-20, -109, math.pi]
        targets = [[-14, -69, math.pi], [-14, -65, math.pi]]
        options = module.route_options(start, {"transit": targets, "via": [-6, -100, 0]})
        for candidate, target in enumerate(targets):
            alternatives = {option["route"]: option for option in options
                            if option["candidate"] == candidate}
            self.assertEqual(set(alternatives), {"direct", "midpoint", "h2"})
            split = alternatives["midpoint"]
            self.assertEqual(split["poses"][-1], target)
            self.assertEqual(split["poses"][0][:2],
                             [(start[i] + target[i]) / 2 for i in range(2)])
            self.assertAlmostEqual(split["poses"][0][2], math.atan2(40 + candidate * 4, 6))
            self.assertAlmostEqual(split["lower_bound"], alternatives["direct"]["lower_bound"])
            self.assertLess(split["lower_bound"], alternatives["h2"]["lower_bound"])

    def test_short_searches_do_not_add_a_midpoint_heading_constraint(self):
        options = module.route_options([0, 0, 0], {"transit": [[20, 0, math.pi]], "via": None})
        self.assertEqual([option["route"] for option in options], ["direct"])

    def test_invalid_or_empty_paths_cannot_win_route_selection(self):
        for path in ([], [(0, 0, 0)], [(0, 0, 0), (float("nan"), 1, 0)],
                     [(0, 0, 0), (0, 0, 1)],
                     [(0, 0, 0), (0, 0, 0)]):
            with self.subTest(path=path), self.assertRaises(ValueError):
                module.path_cost(path)
