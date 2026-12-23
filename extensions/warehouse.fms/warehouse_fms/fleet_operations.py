"""Operator transport requests. Only a granted, checked path may reach FollowPath."""

from dataclasses import dataclass, field as dataclass_field
import math
from queue import Empty
import time

from . import stretches
from .fleet_traffic import CREEP_MARGIN, TRACKING_MARGIN, DirectionConflict, FleetTraffic, corridor, leaves, started_in

# The worker refuses a grant whose path starts further than this from the robot (fleet_worker XY_TOLERANCE), and that refusal
# interlocks the fleet. A waiting vehicle that slid further (parked Carters slide, dry runs 11, 12 and after WS.5) is planned again.
GRANT_START_TOLERANCE = 0.25
TRIM_METRES = 3.0  # how far a vehicle drives between cutting its grant down to what lies ahead


@dataclass
class Movement:
    vehicle: str
    load: str
    plan: dict
    radius: float
    worker: object
    index: int = 0
    state: str = "Planning"
    detail: str = ""
    points: list | None = None
    routes: list = dataclass_field(default_factory=list)  # the lanes of every leg, when a route revision gives them
    proposal: tuple | None = None  # the cells and junctions it asks for and does not have: the whole path, or its next stretch
    granted: list | None = None  # the path the current grant was given for; a path planned again on the way replaces `points` first
    passed: int = 0  # how far along `granted` the vehicle has come (an index, never back)
    seen_at: tuple | None = None  # where the vehicle was at the last poll
    trimmed_at: tuple | None = None  # where the grant was last cut down to what lies ahead
    released: bool = False
    placed: bool = False  # the ledger accepted the placement at the destination
    retry_at: float = 0
    attempts: int = 0
    since: float = 0  # when this leg was asked for: the longest wait is served first
    command: dict | None = None  # the vehicle command's last lifecycle report (id, kind, state, reason, final), pallet AGVs
    transfer: object = None  # transfers.JobTransfer, the slide 14 handshake; None for a movement without a load
    stretch: object = None  # stretches.Stretch: the path in slices, while the vehicle gets it stretch by stretch
    yields: set = dataclass_field(default_factory=set)  # vehicles it lets through first, because its next stretch would lead into a deadlock
    until: int = 0  # slices of it granted so far
    offers: int = 0  # paths the worker has offered for this job; an extension names the one it is for
    blocked_by: str | None = None  # what the vehicle stands still for on its granted path (its obstacle watch)
    rerouting: bool = False  # called off to go on over other lanes (RB.9): no fault, and its grant stays until the new path has one
    waits_for: set = dataclass_field(default_factory=set)  # the reasons to wait recorded since its last grant to start
    trail: list = dataclass_field(default_factory=list)  # the worker's last "drive ..." lines: which piece, how far, replans left


def _off_path(xy, points):
    """Distance from a point to a polyline (the granted path); inf without one."""
    def to_segment(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((xy[0] - a[0]) * dx + (xy[1] - a[1]) * dy) / (dx * dx + dy * dy or 1.0)))
        return math.dist(xy, (a[0] + t * dx, a[1] + t * dy))
    return min((to_segment(a, b) for a, b in zip(points or [], (points or [])[1:] or points or [])), default=math.inf)


class FleetOperations:
    def __init__(self, spawn, clock=time.monotonic, report=None):
        self.spawn = spawn
        self.clock = clock
        self.report = report  # report(source, text, level=None): faults go to the Simulator's Logs tab
        self.traffic = FleetTraffic()
        self.jobs = {}
        self.workers = {}  # vehicle -> its long-lived worker (idle between jobs)
        self.onward = None  # (vehicle, places) -> the lanes from places[0] through the others and home, as tuples of points
        self.tours, self.tours_for, self.radii = {}, None, {}  # those lanes as Stretches, and the junctions they were made with
        self.needs = {}  # vehicle -> the vehicles it waits for, at this poll
        self.keep_clear = ()  # [(points, half width)]: the ports' approaches, where nobody waits for a grant (TR-13)
        self.record = None  # record(job, event, **detail): the decision history (TR-24)
        self.detection = False  # vehicles watch for obstacles (warehouse.vehicles obstacleDetection)
        self.sensing = set()  # the vehicles that get an obstacle scan now

    @property
    def active(self):
        return [j for j in self.jobs.values() if j.worker is not None]

    def warm(self, vehicle):
        """Start the vehicle's worker ahead of its first job so ROS discovery happens before anything is waiting on it."""
        if vehicle not in self.workers:
            self.workers[vehicle] = self.spawn(vehicle)
        return self.workers[vehicle]

    def close_worker(self, vehicle):
        """Stop an idle worker (its Nav2 stack went away). A worker with a job is left to the job's own handling."""
        worker = self.workers.get(vehicle)
        if worker is not None and not any(j.worker is worker for j in self.active):
            self.workers.pop(vehicle)
            worker.close()

    def close_all(self):
        for vehicle in list(self.workers):
            self.workers.pop(vehicle).close()

    def _drain_idle(self):
        """Events from workers that have no job: their ready/log lines are dropped, and a worker that died is forgotten."""
        busy = {id(j.worker) for j in self.active}
        for vehicle, worker in list(self.workers.items()):
            if id(worker) in busy:
                continue
            while True:
                try:
                    event = worker.events.get_nowait()
                except Empty:
                    break
                if event.get("event") == "exit":
                    self.workers.pop(vehicle, None)
                    worker.close()
                    break

    def start(self, vehicle, load, plan, field, routes=None, test_motion=False, max_speed=None, loaded=False):
        if vehicle in self.jobs and self.jobs[vehicle].state == "Interlocked":
            raise ValueError(f"{vehicle} is interlocked: verify that it stands still and clear the fault first")
        if vehicle not in field or not any(c["vehicle_id"] == vehicle and c["dispatch_ready"]
                                           and c["namespace"] == "/" + vehicle.lower() for c in plan["vehicles"]):
            raise ValueError(f"{vehicle} is not commissioned for this route")
        if not load.strip() or len(load.strip()) > 128:
            raise ValueError("Enter a load / transport ID (1-128 characters)")
        load = load.strip()
        if any(j.vehicle == vehicle or j.load == load for j in self.active):
            raise ValueError("Robot or load already has an active transport request")
        xy, radius = field[vehicle]
        corridor([xy], radius)
        self._drain_idle()
        worker = self.warm(vehicle)
        try:
            # With an active route revision the worker follows the authored lanes; without one Nav2 plans freely.
            extra = {"routes": [[list(p) for p in leg] for leg in routes]} if routes else {}
            if test_motion:
                extra["test_motion"] = True  # the guided AGV drives at the test speed (testMotion)
            if self.detection:
                extra["obstacles"] = True
            if loaded:
                extra["loaded"] = True  # it goes on with the load it carries: its only leg is the loaded one
            if max_speed:
                extra["max_speed"] = max_speed  # the route's own maximum on the loaded leg (R03)
            worker.send("plan", goals=plan["goals"], radius=radius, **extra)
        except (OSError, RuntimeError, ValueError):
            self.workers.pop(vehicle, None)
            worker.close()
            raise
        job = self.jobs[vehicle] = Movement(vehicle, load, plan, radius, worker, since=self.clock(), routes=extra.get("routes", []))
        self.note(job, "assigned", route=str(plan.get("route", "")).rsplit("/", 1)[-1])
        return job

    def release_source(self, vehicle):
        j = self.jobs.get(vehicle)
        if not j or j.index != 1 or j.state not in ("Planning", "Waiting") or j.released:
            raise ValueError("No source handoff is waiting on this robot")
        j.released = True

    def replan(self, vehicle):
        j = self.jobs.get(vehicle)
        if not j or j.state != "Waiting":
            raise ValueError("Replanning is available only before a path is granted")
        j.worker.send("replan")
        j.points = j.proposal = j.stretch = None
        j.state, j.detail = "Planning", "Requested a new path from the robot"
        j.attempts += 1

    def cancel(self, vehicle):
        j = self.jobs.get(vehicle)
        if not j or not j.worker or j.state in ("Canceling", "Interlocked"):
            raise ValueError("No cancellable movement")
        j.worker.send("cancel")
        j.state, j.detail = "Canceling", "Awaiting worker confirmation"

    def interlock(self, j, message):
        if j.state != "Interlocked" and j.worker:
            try:
                j.worker.send("cancel")
            except (OSError, RuntimeError) as exc:
                message += f"; cancel not confirmed: {exc}"
        j.state, j.detail = "Interlocked", message
        self.tell(j, message, "error")
        self.note(j, "interlocked", reason=message)

    def note(self, j, event, **detail):
        if self.record is not None:
            self.record(j, event, **detail)

    def tell(self, j, text, level=None):
        if self.report is not None:
            try:
                self.report(f"FMS {j.vehicle}", text, level)
            except Exception:
                pass  # the log view must never break dispatch

    def clear(self, vehicle):
        j = self.jobs.get(vehicle)
        if not j or j.worker or j.state not in ("Interlocked", "Stopped"):
            raise ValueError("Wait for the worker to exit before clearing an inspected fault")
        self.traffic.release(vehicle)
        self.note(j, "released", reason="operator cleared the interlock")
        j.state, j.detail = "Cleared", "Operator verified Nav2 idle and physical standstill"

    def _event(self, j, e, field, zones):
        kind = e["event"]
        if kind == "command":  # a report for the operator; the job's own state follows path / arrived / done / failed
            j.command = {k: v for k, v in e.items() if k != "event"}
            return
        if kind in ("blocked", "clear"):  # the vehicle's own obstacle watch (TR-16); its grant and its job stay as they are
            if j.state == "Moving":
                j.detail = self._following(j)
                j.blocked_by = e.get("by") if kind == "blocked" else None
                self.note(j, "stopped", by=j.blocked_by) if j.blocked_by else self.note(j, "resumed")
                if kind == "blocked":
                    j.detail = f"Stopped for {e.get('by')}; drives on when the way is clear"
                    self.tell(j, j.detail, "warning")
            return
        if kind in ("exit", "idle"):
            if kind == "exit":
                # The process itself ended (a long-lived worker only ends when told to, or when something went wrong).
                j.worker.close()
                if self.workers.get(j.vehicle) is j.worker:
                    self.workers.pop(j.vehicle)
            j.worker = None
            if j.state == "Finishing" and e.get("code") == 0:
                j.state = "Delivered to approach"
            elif j.state not in ("Stopped", "Interlocked", "Cancelled"):
                self.interlock(j, f"Unexpected ROS worker exit {e.get('code')}: {j.detail}")
            return
        if j.state == "Interlocked":
            return
        if kind == "failed":
            message = str(e.get("message", "Unknown ROS failure"))
            if j.vehicle in self.traffic.grants and not j.rerouting:
                self.interlock(j, message)
            elif j.state == "Canceling":  # asked for, before any grant: the vehicle never moved for this job, so not a fault
                j.state, j.detail = "Cancelled", message
            else:
                j.state, j.detail = "Stopped", message
                self.tell(j, message, "error")
        elif kind == "log":
            if str(e.get("message", "")).startswith("drive "):
                j.trail = [*j.trail, e["message"]][-6:]
            self.tell(j, str(e.get("message", "")))  # kept only if it is a ROS warning/error or a known problem
            return
        elif kind == "ready":
            return
        elif j.state == "Canceling":
            return
        elif kind == "path" and e.get("index") == j.index and j.state in ("Planning", "Moving"):
            points = e["points"]
            if math.dist(points[-1], j.plan["goals"][j.index]["position"][:2]) > 0.3:
                raise ValueError("Planner endpoint does not match the commissioned port")
            j.points, j.state, j.stretch, j.offers = points, "Waiting", None, j.offers + 1
            try:
                if self.detection:  # it stops at an ungranted boundary with the same means as for an obstacle
                    j.stretch, j.until = stretches.Stretch(points, j.radius, zones, self.keep_clear), 0
                    j.proposal = j.stretch.span(0, j.stretch.count)
                else:
                    j.proposal = self.traffic.proposal(points, j.radius, zones)
            except DirectionConflict as error:
                j.proposal, j.detail = None, str(error)
            j.retry_at = self.clock() + 10 * min(6, j.attempts+1)
        elif kind == "arrived" and e.get("index") == j.index and j.state == "Moving":
            if not field or math.dist(field[j.vehicle][0], j.plan["goals"][j.index]["position"][:2]) > 0.35:
                raise ValueError("Nav2 arrival disagrees with the live PhysX chassis position")
            self.traffic.release(j.vehicle)
            self.note(j, "released", reason="arrived", leg=j.index)
            j.index += 1
            j.attempts, j.since, j.blocked_by, j.waits_for = 0, self.clock(), None, set()
            j.points = j.proposal = j.stretch = None
            more = j.index < len(j.plan["goals"])  # a one-goal job (a vehicle stepping aside) ends at its only goal
            j.state = "Planning" if more else "At destination"
            j.detail = "Confirm source handoff before departure" if more else "Navigation only"
        elif kind == "done" and j.state == "At destination":
            j.state = "Finishing"
        else:
            raise ValueError(f"Unexpected worker event {kind!r} in {j.state}")

    @staticmethod
    def _following(j):
        return "Following granted path to " + ("source" if j.index == 0 and len(j.plan["goals"]) > 1 else "destination")

    @staticmethod
    def _progress(j, xy):
        """How far along its granted path the vehicle has come, on every poll: the nearest point ahead, no further ahead than it drove since
        the last poll and a little more. A path that comes back alongside itself has closer points before and after (e2e-23, soak 2026-12-22)."""
        reach = math.dist(xy, j.seen_at or xy) * 1.5 + 1.0
        j.seen_at, best, along = xy, (math.dist(j.granted[j.passed], xy), j.passed), 0.0
        for i in range(j.passed + 1, len(j.granted)):
            along += math.dist(j.granted[i - 1], j.granted[i])
            if along > reach:
                break
            best = min(best, (math.dist(j.granted[i], xy), i))
        j.passed = best[1]

    def _trim(self, j, field, zones):
        """Give back the corridor the vehicle has already driven: every TRIM_METRES its grant is cut down to the cells of the granted path
        still ahead plus its own body, and the zones those touch. A grant only shrinks. A whole trip used to stay reserved until arrival
        (Mac fleet runs 2026-12-17: 604 vehicle-seconds of 584 s spent waiting for another vehicle's corridor)."""
        xy = field[j.vehicle][0]
        if j.trimmed_at is not None and math.dist(xy, j.trimmed_at) < (stretches.STOP_SHORT if j.stretch else TRIM_METRES):
            return
        j.trimmed_at = xy
        try:
            ahead, touched = (j.stretch.span(j.stretch.slice_of(j.passed), j.until) if j.stretch
                              else self.traffic.proposal(j.granted[j.passed:], j.radius, zones))
        except (DirectionConflict, ValueError):
            return  # keep the grant as it is
        granted, held = self.traffic.grants[j.vehicle]
        body = corridor([xy], j.radius)
        here = {z.name for z in zones if z.intersects(xy, xy, j.radius)}
        self.traffic.grants[j.vehicle] = granted & (ahead | body), {z for z in held if z in touched or z in here}

    def _in_the_way(self, j, field, zones):
        cells, touched = j.proposal
        return self.traffic.standing_on(j.vehicle, cells, field, [z for z in zones if z.name in touched], j.points)

    def waits(self, field, zones):
        """{vehicle: the vehicles it cannot drive on without}: whoever stands in, or holds, the path it waits for, and what it stopped for
        on its way. That another one has waited longer is only an order, never a reason of its own."""
        found = {}
        for j in self.active:
            if j.vehicle not in field:
                continue
            others = set()
            if j.proposal and j.state in ("Waiting", "Moving"):
                others = set(self._in_the_way(j, field, zones)) | {
                    v for v, grant in self.traffic.grants.items() if v != j.vehicle and self.traffic.conflict(j.proposal, grant)}
            if j.state == "Moving" and j.blocked_by in field:
                others.add(j.blocked_by)
            if others:
                found[j.vehicle] = others
        return found

    def _turns(self, field, zones):
        """The order in which jobs get their path: first those already on their way, then the longest wait. A vehicle standing in another
        one's way goes just before it. So a job only ever waits for one earlier in this order, and they cannot wait for each other."""
        active, order = {j.vehicle: j for j in self.active}, {}
        waits = self.waits(field, zones) if field and self.detection else {}
        self.needs = {v: waits.get(v, set()) | j.yields for v, j in active.items()}

        def add(j, asked=()):
            if j.vehicle in order or j.vehicle in asked:
                return
            if j.state in ("Waiting", "Moving") and j.proposal and field and j.vehicle in field:
                for other in sorted(self.needs[j.vehicle] if j.stretch else self._in_the_way(j, field, zones)):
                    if other in active:
                        add(active[other], (*asked, j.vehicle))
            order[j.vehicle] = j

        # with whole-route grants the ones on their way come first; stretch by stretch everyone is on the way, so the longest wait does
        for j in sorted(active.values(), key=lambda job: (not self.detection and job.vehicle not in self.traffic.grants, job.since)):
            add(j)
        return list(order.values())

    @staticmethod
    def standing(j):
        """It cannot drive any further: no path granted yet, stopped for something in its way, or (nearly) at the end of its last stretch."""
        return j.state == "Waiting" or j.state == "Moving" and bool(
            j.blocked_by or j.stretch and j.stretch.ends[j.until - 1] - j.stretch.travelled[j.passed] < stretches.SLICE)

    def gives_back(self, j):
        """It is still on its way to a source and has no grant, so its job can go back to the dispatcher."""
        return j.state == "Waiting" and j.index == 0 and not j.released and j.vehicle not in self.traffic.grants

    def standstill(self, field, zones):
        """`waits` of the vehicles that cannot drive on, and whom they let through first: one of those may itself be what the others wait
        for (soak and run e2e_five, 2026-12-22). A circle of these is broken by a vehicle that gives its job back."""
        waits = self.waits(field, zones)
        return {j.vehicle: waits.get(j.vehicle, set()) | j.yields
                for j in self.active if j.vehicle in field and self.standing(j)}

    def _waits_for(self, vehicle, other):
        """Whether `vehicle` waits for `other`, directly or through others: then `other` does not queue behind it."""
        seen, todo = set(), [vehicle]
        while todo:
            for v in self.needs.get(todo.pop(), ()):
                if v == other:
                    return True
                if v not in seen:
                    seen.add(v)
                    todo.append(v)
        return False

    def _onward(self, vehicle, places, zones):
        """The lanes from places[0] through the others and home, as a tour's [(Stretch, 0)]; empty when nobody knows them."""
        if self.tours_for is not zones:
            self.tours, self.tours_for = {}, zones
        size, result = self.radii[vehicle], []
        for points in self.onward(vehicle, places) if self.onward else ():
            if (points, size) not in self.tours:
                try:
                    self.tours[points, size] = stretches.Stretch(points, size, zones)
                except DirectionConflict:
                    self.tours[points, size] = None
            if self.tours[points, size]:
                result.append((self.tours[points, size], 0))
        return tuple(result)

    def _standing(self, vehicle, field, zones, whole=False):
        """Where the vehicle waits once it has driven all it was granted, and what it still has to drive then (stretches.Standing). `whole`: with
        the job of one that is not on its way yet."""
        (xy, size), j = field[vehicle], next((k for k in self.active if k.vehicle == vehicle), None)
        goals = [tuple(goal["position"][:2]) for goal in j.plan["goals"][j.index:]] if j else []
        if j and j.stretch and j.until and j.state == "Moving":
            return j.stretch.standing(j.until, self._onward(vehicle, goals, zones))
        grant = self.traffic.grants.get(vehicle)
        if j and j.index == 0 and not grant and not whole:
            goals = []  # not on its way yet: it may still hand the job back, so it counts as going home
        tour = ((j.stretch, 0), *self._onward(vehicle, goals, zones)) if goals and j.stretch else self._onward(vehicle, [tuple(xy), *goals], zones)
        if grant:
            return stretches.Standing(tour, xy, *grant)
        return stretches.Standing(tour, xy, corridor([xy], size + CREEP_MARGIN), {z.name for z in zones if z.intersects(xy, xy, size)}, size)

    def way_home_past(self, vehicle, other, field, zones):
        """Whether the vehicle can drive home while the other one waits where its grant ends."""
        self.radii = {v: size for v, (_, size) in field.items()}
        return self.onward is not None and not self._standing(vehicle, field, zones).needs(self._standing(other, field, zones))

    def clear_of_all(self, vehicle, field, zones):
        """(x, y) -> whether the vehicle, parked there, is in nobody's way: not on what the others still have to drive of their jobs, nor on
        their way home."""
        self.radii = {v: size for v, (_, size) in field.items()}
        size = field[vehicle][1]
        others = [self._standing(j.vehicle, field, zones, whole=True) for j in self.active if j.vehicle != vehicle and j.vehicle in field]

        def clear(x, y):
            there = stretches.Standing((), (x, y), corridor([(x, y)], size + CREEP_MARGIN),
                                       {z.name for z in zones if z.intersects((x, y), (x, y), size)}, size)
            return not any(other.needs(there) for other in others)

        return clear

    def _next_stretch(self, j, field, zones, ahead):
        """Grant the vehicle as much of the next HORIZON as is free and leads into no deadlock. Returns why it did not get all of it."""
        path = j.stretch
        done = path.slice_of(j.passed) if j.state == "Moving" else 0
        reach = done + math.ceil(stretches.HORIZON / stretches.SLICE)
        gain = 1 if j.until == 0 else math.ceil(stretches.MIN_GAIN / stretches.SLICE)
        j.proposal = None
        if j.until >= min(reach, path.count):
            return ""
        want = next(h for h in path.holds if h >= min(max(reach, j.until + gain), path.count))
        waiting = [(k.vehicle, k.proposal) for k in ahead if not self._waits_for(k.vehicle, j.vehicle)]
        free, reason = path.blocked(j.until, want, j.vehicle, field, zones, self.traffic, waiting)
        j.yields = set()
        self.radii = {v: size for v, (_, size) in field.items()}
        places, already, known, onward = {}, None, {}, ()
        holds = [h for h in reversed(path.holds) if min(j.until + gain, path.count) <= h <= free]
        if holds and holds[0] == want:  # should no place to wait up to there do: the nearest one beyond the lane another still needs
            holds[1:1] = path.beyond(want)
        for hold in holds:
            if len(field) > 1:
                if already is None:
                    places = {v: self._standing(v, field, zones) for v in field
                              if self.onward or any(k.vehicle == v and k.stretch for k in self.active)}
                    onward = self._onward(j.vehicle, [tuple(goal["position"][:2]) for goal in j.plan["goals"][j.index:]], zones)
                    already = stretches.stuck(places, known)
                worse = stretches.stuck({**places, j.vehicle: path.standing(hold, onward)}, known, j.vehicle) - already
                if worse:
                    j.yields = (worse | already) - {j.vehicle}
                    reason = f"Waiting for {', '.join(sorted(j.yields))} to come through first"
                    continue
            if hold > free and path.blocked(j.until, hold, j.vehicle, field, zones, self.traffic, waiting)[0] < hold:
                continue
            cells, touched = path.span(j.until, hold)
            old, held = self.traffic.grants.get(j.vehicle, (set(), set())) if j.until else (set(), set())
            self.traffic.grants[j.vehicle] = old | cells, held | touched
            j.until, j.yields = hold, set()
            self.note(j, "granted", leg=j.index, junctions=sorted(touched), metres=round(path.ends[hold - 1], 1), of=round(path.length, 1))
            break
        if j.until < want:
            j.proposal = path.span(j.until, want)
            return reason or "Waiting for room behind the next junction"
        return ""

    def _drive_on(self, j, field, zones, ahead):
        """A vehicle on its way gets its next stretch while it still drives on the last one."""
        before = j.until
        reason = self._next_stretch(j, field, zones, ahead)
        if j.until > before:
            j.worker.send("extend", path=j.offers, short=j.stretch.short(j.until))
        if j.blocked_by is None:
            j.detail = self._following(j) + (f"; {reason[0].lower()}{reason[1:]}" if reason else "")
        if reason and self.standing(j) and reason not in j.waits_for:
            j.waits_for.add(reason)
            self.note(j, "waits", reason=reason, leg=j.index)
        if j.proposal and not j.yields and all(any(k.vehicle == other for k in self.active) for other in self._in_the_way(j, field, zones)):
            ahead.append(j)

    def poll(self, field, zones, unavailable="Fleet telemetry unavailable"):
        self._drain_idle()
        ahead = []  # jobs that still wait: nobody after them takes a junction or lane they need
        for j in self._turns(field, zones):
            try:
                # Interlock before consuming arrival or granting when live state is lost.
                if not field and j.state not in ("Interlocked", "Finishing", "Stopped"):
                    self.interlock(j, unavailable)
                for _ in range(64):
                    try:
                        event = j.worker.events.get_nowait()
                    except Empty:
                        break
                    self._event(j, event, field, zones)
                    if not j.worker:
                        break
                if not j.worker or not field:
                    continue
                if j.vehicle in self.traffic.grants and j.state == "Moving" and j.granted:
                    self._progress(j, field[j.vehicle][0])
                    self._trim(j, field, zones)
                    if j.stretch:
                        self._drive_on(j, field, zones, ahead)
                if j.vehicle in self.traffic.grants and j.state in ("Planning", "Waiting", "Moving"):
                    occupied = corridor([field[j.vehicle][0]], j.radius)
                    granted, held = self.traffic.grants[j.vehicle]
                    if not occupied.issubset(granted):
                        xy = field[j.vehicle][0]
                        self.interlock(j, f"Chassis left the granted corridor: {_off_path(xy, j.points):.2f} m from its path at "
                                          f"({xy[0]:.2f}, {xy[1]:.2f})")
                    # a vehicle that sees the other one stops for it by itself, and the rest of the fleet goes on (architecture slide 32)
                    for peer, (xy, size) in field.items() if j.vehicle not in self.sensing else ():
                        if peer != j.vehicle and not (j.granted and leaves(j.granted, j.radius + TRACKING_MARGIN, xy, size)) and (
                                not granted.isdisjoint(corridor([xy], size))
                                                  or any(z.name in held and z.intersects(xy, xy, size) and not started_in(z, j.granted, j.radius)
                                                         for z in zones)):
                            self.interlock(j, f"{peer} entered the reserved corridor or junction")
                            break
                if j.state == "Waiting" and j.index == 1 and not j.released:
                    j.detail = "Awaiting source handoff confirmation"
                elif (j.state == "Waiting" and j.points and j.vehicle not in self.traffic.grants
                      and math.dist(field[j.vehicle][0], j.points[0]) > GRANT_START_TOLERANCE):
                    # A parked Carter creeps with a zero drive command (dry runs 11, 12: ~1 m at AUTOSTORE_OUT). It holds no grant, so plan
                    # again from where it stands rather than interlock the fleet; one that creeps into a reserved corridor still interlocks.
                    self.replan(j.vehicle)
                elif j.state == "Waiting":
                    if j.stretch is not None:
                        j.until = 0
                        j.detail = self._next_stretch(j, field, zones, ahead)
                        if j.until:
                            j.granted, j.passed, j.seen_at, j.trimmed_at = j.points, 0, tuple(j.points[0]), tuple(j.points[0])
                            j.state, j.blocked_by, j.waits_for = "Moving", None, set()
                            j.detail = self._following(j)
                            j.worker.send("grant", short=j.stretch.short(j.until))
                            continue
                    elif j.proposal is not None:
                        first = next((k for k in ahead if self.traffic.conflict(k.proposal, j.proposal)), None)
                        j.detail = (f"Waiting for {first.vehicle}, which has waited longer" if first
                                    else self.traffic.reserve(j.vehicle, j.points, field, zones, j.proposal))
                    if j.stretch is None and j.proposal is not None and not j.detail:
                        j.worker.send("grant")
                        j.granted, j.passed, j.seen_at, j.trimmed_at = j.points, 0, tuple(j.points[0]), tuple(j.points[0])  # first trim after TRIM_METRES
                        j.state, j.blocked_by, j.waits_for = "Moving", None, set()
                        j.detail = self._following(j)
                        self.note(j, "granted", leg=j.index, junctions=sorted(j.proposal[1]))
                    elif j.attempts < 3 and self.clock() >= j.retry_at:
                        self.replan(j.vehicle)
                    if j.state == "Waiting" and j.detail.startswith("Waiting for") and j.detail not in j.waits_for:
                        j.waits_for.add(j.detail)
                        self.note(j, "waits", reason=j.detail, leg=j.index)
                    # a parked vehicle without a job may never move: a job blocked by one holds up nobody else
                    if j.state == "Waiting" and j.proposal and not j.yields and all(
                            any(k.vehicle == other for k in self.active) for other in self._in_the_way(j, field, zones)):
                        ahead.append(j)
            except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
                self.interlock(j, str(exc))
        # a vehicle at fault keeps its grant, and its body blocks the paths over it; the others go on (architecture slide 32)
