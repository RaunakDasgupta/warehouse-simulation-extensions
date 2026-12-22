"""Battery model on simulation time (architecture slide 31; V8 slide 17): empty, loaded and idle use, handling energy, and charging only
while Stations confirms the connection. Slide 17 gives the runtime over the 20-80 % window and the recharge time; driving half empty and
half loaded uses exactly that window in that runtime. The split between empty, loaded, idle and handling is an assumption. No omni imports.
"""
import math
from dataclasses import dataclass

LOADED_FACTOR = 1.5  # a loaded drive uses this much of the empty one


@dataclass(frozen=True)
class Rates:
    empty_per_hour: float = 8.0  # percent per hour while driving empty
    loaded_per_hour: float = 12.0
    idle_per_hour: float = 2.0  # standing still, switched on
    charge_per_hour: float = 40.0
    handling: float = 0.1  # percent per pickup or placement
    speed: float = 1.2  # m/s, to turn metres into driving time (Rates.from_baseline: the loaded speed)
    parked_mps: float = 0.05  # slower than this is standing still
    max_step_m: float = 5.0  # a larger jump between samples is a teleport/reset, not driving

    @classmethod
    def from_baseline(cls, values, robot_class, scale=1.0):
        """`scale` speeds the battery up for tests and demonstrations: 1 is real."""
        window = values["charging.release_soc"] - values["charging.mission_min_soc"]
        empty = 2 * window / (1 + LOADED_FACTOR) / values[f"charging.{robot_class}.runtime_hours"]
        return cls(empty * scale, empty * LOADED_FACTOR * scale, cls.idle_per_hour * scale,
                   window / values["charging.recharge_minutes_20_80"] * 60 * scale, cls.handling * scale,
                   values[f"motion.{robot_class}.speed_loaded"])


class BatteryBank:
    def __init__(self, rates: dict | None = None):
        self.rates = rates or {}  # vehicle -> Rates
        self.level: dict[str, float] = {}
        self._last: dict[str, tuple] = {}  # vehicle -> (position, loaded)

    def _rates(self, vehicle):
        return self.rates.get(vehicle, Rates())

    def seed(self, vehicle: str, percent) -> None:
        """Start tracking from the authored level; a vehicle already tracked keeps its own level."""
        if vehicle not in self.level and isinstance(percent, (int, float)) and math.isfinite(percent):
            self.level[vehicle] = min(100.0, max(0.0, float(percent)))

    def restart(self):
        """The timeline went back to zero: the next run starts from the authored levels."""
        self.level.clear()
        self._last.clear()

    def advance(self, vehicle: str, xy, dt: float, loaded: bool = False, charging: bool = False) -> float | None:
        """Account for `dt` simulation seconds at `xy`. Returns the new percentage, or None if the vehicle is not seeded."""
        if vehicle not in self.level or not math.isfinite(dt) or dt < 0:
            return self.level.get(vehicle)
        rates, (previous, was_loaded) = self._rates(vehicle), self._last.get(vehicle, (xy, loaded))
        self._last[vehicle] = (tuple(xy), loaded)
        moved = math.dist(previous, xy)
        driving = dt > 0 and moved <= rates.max_step_m and moved / dt >= rates.parked_mps
        level, hours = self.level[vehicle], dt / 3600
        if charging:
            level += rates.charge_per_hour * hours
        elif driving:
            level -= (rates.loaded_per_hour if loaded else rates.empty_per_hour) * hours
        else:
            level -= rates.idle_per_hour * hours
        if loaded != was_loaded:
            level -= rates.handling
        self.level[vehicle] = min(100.0, max(0.0, level))
        return self.level[vehicle]

    def need(self, vehicle: str, empty_m: float, loaded_m: float) -> float:
        """Percent for a job: the empty drives (to the pickup, and later to a charger), the loaded one, one pickup and one placement."""
        rates = self._rates(vehicle)
        return (rates.empty_per_hour * empty_m + rates.loaded_per_hour * loaded_m) / rates.speed / 3600 + 2 * rates.handling
