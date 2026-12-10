import importlib.util
import math
from pathlib import Path
import unittest

import numpy as np


path = Path(__file__).parents[1] / "forklift_nav2" / "docking.py"
spec = importlib.util.spec_from_file_location("docking_test", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DockingTests(unittest.TestCase):
    def setUp(self):
        self.target = np.zeros((1000, 1000), dtype=bool)
        self.other = self.target.copy()
        self.target[:, 700:] = True
        self.guard = module.DockGuard((0, -5), 0.01, self.target, self.other)

    def test_goal_is_straight_and_centers_the_accepted_fork_gap(self):
        pose = module.dock_pose(
            {"bounds_min_m": [7, -1], "bounds_max_m": [10, 1]}, math.pi, 0.6)
        self.assertAlmostEqual(pose[0] - module.FORK_TIP - 10, module.DOCK_GAP)
        self.assertEqual(pose[1], -0.4)
        self.assertEqual(pose[2], math.pi)

    def test_target_clearance_is_smaller_than_other_obstacle_clearance(self):
        self.guard.check((5.57, 0, 0))
        with self.assertRaisesRegex(ValueError, "target"):
            self.guard.check((5.66, 0, 0))
        self.other[500, 699] = True
        guard = module.DockGuard((0, -5), 0.01, self.target, self.other)
        with self.assertRaisesRegex(ValueError, "other"):
            guard.check((5.57, 0, 0))

    def test_unknown_or_outside_local_grid_and_swept_obstacles_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            self.guard.check((1, 0, 0))
        self.other[500, 584] = True
        guard = module.DockGuard((0, -5), 0.01, self.target, self.other)
        with self.assertRaisesRegex(ValueError, "other"):
            guard.sweep((4.3, 0, 0), 0.12, 0)

    def test_faster_approach_is_bounded_and_checks_its_longer_braking_sweep(self):
        self.guard.sweep((4.3, 0, 0), 0.36, 0)
        with self.assertRaisesRegex(ValueError, "speed limit"):
            self.guard.sweep((4.3, 0, 0), 0.37, 0)
        self.other[500, 589] = True
        guard = module.DockGuard((0, -5), 0.01, self.target, self.other)
        guard.sweep((4.3, 0, 0), 0.12, 0)
        with self.assertRaisesRegex(ValueError, "other"):
            guard.sweep((4.3, 0, 0), 0.36, 0)

    def test_dock_acceptance_requires_gap_lateral_and_heading(self):
        goal = (5.57, 0, 0)
        self.assertTrue(module.dock_reached(goal, goal))
        for pose in ((5.61, 0, 0), (5.57, 0.04, 0), (5.57, 0, 0.06)):
            self.assertFalse(module.dock_reached(pose, goal))

    def test_reverse_corridor_checks_intermediate_poses(self):
        self.other[500, 350] = True
        guard = module.DockGuard((0, -5), 0.01, self.target, self.other)
        with self.assertRaisesRegex(ValueError, "other"):
            guard.corridor((5.57, 0, 0), 2)

    def test_precision_curve_corrects_measured_heading_without_an_extra_turn(self):
        start = (5.758275, -106.18042, 1.361)
        goal = (5.809794, -104.000821, math.pi / 2)
        path = module.approach_path(start, goal)
        for actual, expected in ((path[0], start), (path[-1], goal)):
            for value, reference in zip(actual, expected):
                self.assertAlmostEqual(value, reference)
        self.assertGreater(len(path), 200)
        self.assertTrue(all(b[1] > a[1] for a, b in zip(path, path[1:])))
        for pose in ((0, 0, 0), (5.8, -104.1, 0), (5.8, -106.1, 0)):
            with self.assertRaises(ValueError):
                module.approach_path(pose, goal)

    def test_precision_curve_rejects_a_goal_behind_the_forklift(self):
        with self.assertRaisesRegex(ValueError, "staging"):
            module.approach_path((1, 0, 0), (0, 0, 0))

    def test_charger_approach_backs_in_without_flipping_the_body_heading(self):
        goal = (-11.6, -66, math.pi)
        start = module.staging_pose(goal, reverse=True)
        self.assertAlmostEqual(start[0], goal[0] - 2)
        path = module.approach_path(start, goal, reverse=True)
        self.assertTrue(all(b[0] > a[0] for a, b in zip(path, path[1:])))
        self.assertTrue(all(abs(module.angle(p[2] - math.pi)) < 1e-6 for p in path))
        with self.assertRaisesRegex(ValueError, "staging"):
            module.approach_path(start, goal)
        self.assertEqual(module.approach_path(goal, goal, reverse=True), [])

    def test_rear_acceptance_checks_both_body_corners_not_the_forks(self):
        goal = (0, 0, 0)
        self.assertTrue(module.rear_dock_reached(goal, goal))
        for pose in ((0.04, 0, 0), (-0.04, 0, 0), (0, 0.026, 0), (0, 0, 0.041)):
            self.assertFalse(module.rear_dock_reached(pose, goal), pose)
        self.assertFalse(module.rear_dock_reached((0.015, 0, 0.025), goal))

    def test_reverse_charger_corridor_and_sweep_preserve_obstacle_checks(self):
        goal = (5.175, 0, math.pi)
        self.guard.corridor(goal, reverse=True)
        self.other[500, 300] = True
        guard = module.DockGuard((0, -5), 0.01, self.target, self.other)
        with self.assertRaisesRegex(ValueError, "other"):
            guard.corridor(goal, reverse=True)
        with self.assertRaisesRegex(ValueError, "target"):
            self.guard.sweep((5.25, 0, math.pi), -0.36, 0)
