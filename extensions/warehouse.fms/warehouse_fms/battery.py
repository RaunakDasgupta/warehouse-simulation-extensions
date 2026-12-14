"""Battery model: discharge from driven distance and elapsed time, charge while parked on a charge dock.

The rates are illustrative until they are measured per vehicle (see `Rates`); the model only keeps the percentage the scheduler
already uses for eligibility and charge orders consistent with what the simulation did. No omni imports.
"""
import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Rates:
    idle_per_hour: float = 2.0  # percent lost per hour just being switched on
    per_km: float = 6.0  # percent lost per kilometre driven
    loaded_extra: float = 0.5  # extra fraction of the driving cost while carrying a load
    charge_per_hour: float = 120.0  # percent gained per hour on a dock
    dock_radius: float = 0.5  # metres from the dock point that count as connected
    parked_mps: float = 0.05  # slower than this on a dock counts as parked and connected
    max_step_m: float = 5.0  # a larger jump between samples is a teleport/reset, not driving


class BatteryBank:
    def __init__(self, rates: Rates = Rates()):
        self.rates = rates
        self.level: dict[str, float] = {}
        self._last: dict[str, tuple] = {}

    def seed(self, vehicle: str, percent) -> None:
        """Start tracking from the authored level; a vehicle already tracked keeps its own level."""
        if vehicle not in self.level and isinstance(percent, (int, float)) and math.isfinite(percent):
            self.level[vehicle] = min(100.0, max(0.0, float(percent)))

    def on_dock(self, xy, docks) -> bool:
        return any(math.dist(xy, dock) <= self.rates.dock_radius for dock in docks)

    def advance(self, vehicle: str, xy, dt: float, docks=(), loaded: bool = False) -> float | None:
        """Account for `dt` simulation seconds at `xy`. Returns the new percentage, or None if the vehicle is not seeded."""
        if vehicle not in self.level or not math.isfinite(dt) or dt < 0:
            return self.level.get(vehicle)
        previous = self._last.get(vehicle)
        self._last[vehicle] = tuple(xy)
        moved = math.dist(previous, xy) if previous is not None else 0.0
        if moved > self.rates.max_step_m:
            moved = 0.0
        rates, level = self.rates, self.level[vehicle]
        if self.on_dock(xy, docks) and (dt == 0 or moved / dt < rates.parked_mps):
            level += rates.charge_per_hour * dt / 3600
        else:
            level -= rates.idle_per_hour * dt / 3600
            level -= rates.per_km * (1 + (rates.loaded_extra if loaded else 0)) * moved / 1000
        self.level[vehicle] = min(100.0, max(0.0, level))
        return self.level[vehicle]

    def charging(self, vehicle: str, xy, docks=()) -> bool:
        return vehicle in self.level and self.on_dock(xy, docks) and self.level[vehicle] < 100.0
