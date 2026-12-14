"""Small deterministic phase clock, independent of Isaac Sim."""

import math


class Sequence:
    def __init__(self, phases):
        self.phases = list(phases)
        if not self.phases or any(not math.isfinite(t) or t < 0 for _, t in self.phases):
            raise ValueError("Phase durations must be finite and non-negative")
        self.total = sum(duration for _, duration in self.phases)
        self.elapsed = 0.0

    def advance(self, delta):
        if not math.isfinite(delta) or delta < 0:
            raise ValueError("Update time must be finite and non-negative")
        self.elapsed = min(self.total, self.elapsed + delta)
        if self.elapsed >= self.total:
            return "complete", 1.0
        remaining = self.elapsed
        for name, duration in self.phases:
            if duration > 0 and remaining < duration:
                return name, remaining / duration
            remaining -= duration
        return "complete", 1.0

    @property
    def progress(self):
        return self.elapsed / self.total if self.total else 1.0
