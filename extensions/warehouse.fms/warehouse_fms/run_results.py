"""What the current run has measured so far, on the simulation clock: distance, speed, acceleration and use per robot (V8 slide 16), and
deliveries with average and P95 time (V8 slides 139, 233). Kit-free; the FMS feeds it positions and jobs."""
import math
from collections import deque
from dataclasses import dataclass, field

WINDOW = 1.0  # seconds a speed is averaged over: the frames of a slow PC come unevenly
TOP_WINDOW = 3.0  # the same for a top speed, where every unevenness would stay as the highest value
GAIN_WINDOW = 2.0  # seconds a gain in speed is averaged over
JUMP = 5.0  # m/s: faster than any vehicle here, so it was put somewhere else
MOVING = 0.05  # m/s


@dataclass
class Robot:
    metres: float = 0.0
    busy: float = 0.0  # seconds with a job
    gain: float = 0.0  # the steepest gain in speed, m/s2
    top: dict = field(default_factory=lambda: {False: 0.0, True: 0.0})  # with a load? -> m/s
    seen: deque = field(default_factory=deque)  # (time, xy, loaded) of the last TOP_WINDOW
    speeds: deque = field(default_factory=deque)  # (time, m/s) of the last GAIN_WINDOW

    def move(self, now, xy, loaded):
        if self.seen:
            before, old, _ = self.seen[-1]
            if math.dist(old, xy) > JUMP * (now - before):
                self.seen.clear()
                self.speeds.clear()
            elif math.dist(old, xy) > MOVING * (now - before):
                self.metres += math.dist(old, xy)
        self.seen.append((now, xy, loaded))
        while len(self.seen) > 2 and now - self.seen[1][0] >= TOP_WINDOW:
            self.seen.popleft()
        start, there, _ = self.seen[0]
        if now - start >= TOP_WINDOW and all(with_load == loaded for _, _, with_load in self.seen):
            speed = math.dist(there, xy) / (now - start)
            self.top[loaded] = max(self.top[loaded], speed if speed > MOVING else 0.0)
        start, there, _ = next((s for s in reversed(self.seen) if now - s[0] >= WINDOW), self.seen[-1])
        if now == start:
            return
        speed = math.dist(there, xy) / (now - start)
        self.speeds.append((now, speed))
        while len(self.speeds) > 2 and now - self.speeds[1][0] >= GAIN_WINDOW:
            self.speeds.popleft()
        if now - self.speeds[0][0] >= GAIN_WINDOW:
            self.gain = max(self.gain, (speed - self.speeds[0][1]) / (now - self.speeds[0][0]))


class RunResults:
    def __init__(self):
        self.reset(None, 0.0)

    def reset(self, run, now):
        self.run, self.began, self.now = run, now, now
        self.vehicles, self.trips, self.under_way = {}, [], {}

    def observe(self, run, now, positions, loaded, jobs):
        """`positions`: vehicle -> xy; `loaded`: the vehicles that carry something; `jobs`: vehicle -> (load, set down and accepted?)."""
        if run != self.run or now < self.now:
            self.reset(run, now)
        passed, self.now = now - self.now, now
        for vehicle, xy in positions.items():
            robot = self.vehicles.setdefault(vehicle, Robot())
            robot.move(now, tuple(xy), vehicle in loaded)
            robot.busy += passed if vehicle in self.under_way else 0.0
        for vehicle in [v for v, (load, _) in self.under_way.items() if jobs.get(v, (None, False))[0] != load]:
            del self.under_way[vehicle]  # handed back or called off
        for vehicle, (load, placed) in jobs.items():
            if placed and vehicle in self.under_way:
                self.trips.append(now - self.under_way.pop(vehicle)[1])
            elif not placed and vehicle not in self.under_way:
                self.under_way[vehicle] = (load, now)

    def busy(self, vehicle):
        """The share of the run a vehicle had a job."""
        return self.vehicles[vehicle].busy / (self.now - self.began) if self.now > self.began else 0.0

    def deliveries(self):
        """(number, average seconds, P95 seconds, number per hour of simulation)."""
        if not self.trips:
            return 0, 0.0, 0.0, 0.0
        ordered = sorted(self.trips)
        return (len(ordered), sum(ordered) / len(ordered), ordered[math.ceil(0.95 * len(ordered)) - 1],
                len(ordered) * 3600 / (self.now - self.began) if self.now > self.began else 0.0)
