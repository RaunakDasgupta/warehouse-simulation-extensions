"""Commissioning evidence: the docking acceptance gate, loaded envelopes from measured geometry, and the per-vehicle/load/port ledger.

A port's `warehouse:dockingValidated` flag may be set only when `docking_evidenced` says every required vehicle/load pair has a
passing live measurement there. Nothing here writes the scene: the flag stays an explicit, reviewed edit. No omni imports.
"""
import json
import math
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class DockingCriteria:
    """The workbook's acceptance targets (work item 10, AC3)."""

    xy_m: float = 0.03
    yaw_deg: float = 2.0
    speed_mps: float = 0.01
    yaw_rate_dps: float = 1.0
    dwell_s: float = 0.5


def _wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def residuals(pose, goal, velocity=0.0, yaw_rate=0.0) -> dict:
    """pose/goal: (x, y, yaw radians). Velocity in m/s, yaw rate in rad/s."""
    return {"xy_m": math.dist(pose[:2], goal[:2]), "yaw_deg": abs(math.degrees(_wrap(pose[2] - goal[2]))),
            "speed_mps": abs(velocity), "yaw_rate_dps": abs(math.degrees(yaw_rate))}


class DockingGate:
    """Feeds on timed samples of the measured pose. Passes only after every criterion has held for `dwell_s` without a break."""

    def __init__(self, goal, criteria: DockingCriteria = DockingCriteria()):
        if not all(math.isfinite(v) for v in goal):
            raise ValueError("The docking goal must be finite")
        self.goal, self.criteria = tuple(goal), criteria
        self.held_since: float | None = None
        self.last_time: float | None = None
        self.worst: dict = {}
        self.passed = False

    def _within(self, measured: dict) -> bool:
        c = self.criteria
        return (measured["xy_m"] <= c.xy_m and measured["yaw_deg"] <= c.yaw_deg
                and measured["speed_mps"] <= c.speed_mps and measured["yaw_rate_dps"] <= c.yaw_rate_dps)

    def feed(self, time: float, pose, velocity=0.0, yaw_rate=0.0) -> bool:
        """`time` is simulation time and must not go backwards. Returns True once the dwell is complete (and stays True)."""
        if not all(math.isfinite(v) for v in (time, *pose, velocity, yaw_rate)):
            raise ValueError("Docking samples must be finite")
        if self.last_time is not None and time < self.last_time:
            raise ValueError("Docking sample time went backwards")
        self.last_time = time
        if self.passed:
            return True
        measured = residuals(pose, self.goal, velocity, yaw_rate)
        if self._within(measured):
            self.held_since = time if self.held_since is None else self.held_since
            self.worst = {k: max(self.worst.get(k, 0.0), v) for k, v in measured.items()}
            self.passed = time - self.held_since >= self.criteria.dwell_s
        else:
            self.held_since, self.worst = None, {}  # one out-of-tolerance sample restarts the dwell
        return self.passed


def loaded_radius(vehicle_corners, load_corners, margin: float = 0.1) -> float:
    """Radius about the vehicle's turning centre (the origin) that covers the vehicle and its load, plus a margin.

    Corners are (x, y) in metres in the vehicle frame, taken from the measured bounding boxes of the real geometry.
    """
    points = [*vehicle_corners, *load_corners]
    if not points or not all(math.isfinite(v) for p in points for v in p):
        raise ValueError("Envelope corners must be finite numbers")
    return round(max(math.hypot(*p) for p in points) + margin, 3)


def box_corners(lower, upper):
    return [(x, y) for x in (lower[0], upper[0]) for y in (lower[1], upper[1])]


@dataclass
class Entry:
    vehicle: str
    load: str
    port: str
    measured: dict
    time_utc: str
    passed: bool = True


@dataclass
class Ledger:
    """JSON file of live docking measurements, one entry per vehicle/load/port (the latest replaces the earlier one)."""

    entries: dict = field(default_factory=dict)

    @staticmethod
    def key(vehicle, load, port):
        return f"{vehicle}|{load}|{port}"

    def record(self, entry: Entry) -> None:
        self.entries[self.key(entry.vehicle, entry.load, entry.port)] = entry

    def save(self, path) -> None:
        data = {k: vars(e) for k, e in sorted(self.entries.items())}
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path):
        ledger = cls()
        file = Path(path)
        if file.exists():
            for item in json.loads(file.read_text(encoding="utf-8")).values():
                ledger.record(Entry(**item))
        return ledger

    def docking_evidenced(self, port: str, required) -> tuple[bool, list]:
        """required: iterable of (vehicle, load). Returns (ok, the pairs that still lack a passing measurement)."""
        missing = [(v, ld) for v, ld in required if not (e := self.entries.get(self.key(v, ld, port))) or not e.passed]
        return not missing, missing
