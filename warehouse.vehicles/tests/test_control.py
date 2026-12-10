import importlib.util
from pathlib import Path
import unittest
import sys
import types

package = types.ModuleType("nav2_test")
package.__path__ = [str(Path(__file__).parents[1] / "forklift_nav2")]
sys.modules[package.__name__] = package

spec = importlib.util.spec_from_file_location(
    "nav2_test.control", Path(__file__).parents[1] / "forklift_nav2" / "control.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.gate = module.CommandGate()

    def test_disarmed_and_timeout_commands_are_zero_and_require_fresh_input(self):
        self.gate.receive((0.4, 0, 0), (0, 0, 0.1), 1)
        self.assertEqual(self.gate.twist(1), (0, 0))
        self.gate.arm(True)
        self.assertEqual(self.gate.twist(1), (0, 0))
        self.gate.receive((0.4, 0, 0), (0, 0, 0.1), 2)
        self.assertEqual(self.gate.twist(2.4), (0.4, 0.1))
        with self.assertRaisesRegex(ValueError, "timeout"):
            self.gate.twist(2.6)
        self.gate.arm(False)
        self.gate.arm(True)
        self.assertEqual(self.gate.twist(3), (0, 0))

    def test_a_longer_timeout_tolerates_a_slow_simulation(self):
        gate = module.CommandGate(timeout=2.0)
        gate.arm(True)
        gate.receive((0.4, 0, 0), (0, 0, 0.1), 2)
        self.assertEqual(gate.twist(3.9), (0.4, 0.1))
        with self.assertRaisesRegex(ValueError, "timeout"):
            gate.twist(4.1)

    def test_invalid_twists_disarm_before_any_further_drive(self):
        for linear, angular in (
            ((float("nan"), 0, 0), (0, 0, 0)),
            ((0.4, 1, 0), (0, 0, 0)),
            ((0, 0, 0), (0, 0, 1)),
            ((2.26, 0, 0), (0, 0, 0)),
            ((-2.26, 0, 0), (0, 0, 0)),
            ((0.1, 0, 0), (0, 0, 5)),
            ((0.02, 0, 0), (0, 0, 0.1)),
            ((0, 0, 0), (0, 0, 0.03)),
        ):
            with self.subTest(linear=linear, angular=angular):
                self.gate.arm(True)
                with self.assertRaises(ValueError):
                    self.gate.receive(linear, angular, 1)
                self.assertFalse(self.gate.armed)
                self.assertEqual(self.gate.twist(1), (0, 0))

    def test_accepts_faster_forward_and_reverse_commands(self):
        for velocity in (2.25, -2.25):
            with self.subTest(velocity=velocity):
                self.gate.arm(True)
                self.gate.receive((velocity, 0, 0), (0, 0, 0), 1)
                self.assertEqual(self.gate.twist(1), (velocity, 0))
                _, wheel = module.wheel_command(*self.gate.twist(1))
                self.assertAlmostEqual(wheel * module.REAR_RADIUS, velocity)

    def test_reverse_and_turns_keep_rear_steering_geometry(self):
        import math
        for velocity in (0.5, -0.5):
            steering, wheel = module.wheel_command(velocity, velocity * 0.5)
            self.assertLess(steering, 0)
            self.assertAlmostEqual(wheel * module.REAR_RADIUS * math.cos(steering), velocity)
            self.assertAlmostEqual(-velocity * math.tan(steering) / module.WHEELBASE, velocity * 0.5)

    def test_cusp_filter_residual_is_zeroed_before_kinematic_validation(self):
        self.gate.arm(True)
        self.gate.receive((-0.007213733159, 0, 0), (0, 0, -0.013766922057), 1)
        self.assertTrue(self.gate.armed)
        self.assertEqual(self.gate.twist(1), (0, 0))
        self.gate.receive((-0.4, 0, 0), (0, 0, -0.2), 2)
        self.assertEqual(self.gate.twist(2), (-0.4, -0.2))
        self.gate.receive((0.04, 0, 0), (0, 0, 0.01), 3)
        self.assertEqual(self.gate.twist(3), (0.04, 0.01))

    def test_expired_stop_remains_stopped_while_next_goal_is_planned(self):
        self.gate.arm(True)
        self.gate.receive((0, 0, 0), (0, 0, 0), 1)
        self.assertEqual(self.gate.twist(5), (0, 0))
        self.assertTrue(self.gate.armed)
        self.gate.receive((0.4, 0, 0), (0, 0, 0.1), 6)
        self.assertEqual(self.gate.twist(6), (0.4, 0.1))


if __name__ == "__main__":
    unittest.main()
