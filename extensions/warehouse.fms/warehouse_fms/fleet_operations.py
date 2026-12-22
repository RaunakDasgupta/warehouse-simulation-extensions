"""Operator transport requests. Only a granted, checked path may reach FollowPath."""

from dataclasses import dataclass, field as dataclass_field
import math
from queue import Empty
import time

from .authored_route import direction_pieces
from .fleet_traffic import TRACKING_MARGIN, DirectionConflict, FleetTraffic, corridor, leaves, started_in

# The worker refuses a grant whose path starts further than this from the robot (fleet_worker XY_TOLERANCE), and that refusal
# interlocks the fleet. A waiting vehicle that slid further (parked Carters slide, dry runs 11, 12 and after WS.5) is planned again.
GRANT_START_TOLERANCE = 0.25
TRIM_METRES = 3.0  # how far a vehicle drives between cutting its grant down to what lies ahead
TRIM_WINDOW = 400  # path points searched ahead of the last position for the vehicle's progress (Nav2 paths: about 5 cm apart)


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
    proposal: tuple | None = None
    granted: list | None = None  # the path the current grant was given for; a path planned again on the way replaces `points` first
    passed: int = 0  # how far along `granted` the vehicle has come (an index, never back)
    trimmed_at: tuple | None = None  # where the grant was last cut down to what lies ahead
    released: bool = False
    placed: bool = False  # the ledger accepted the placement at the destination
    retry_at: float = 0
    attempts: int = 0
    since: float = 0  # when this leg was asked for: the longest wait is served first
    command: dict | None = None  # the vehicle command's last lifecycle report (id, kind, state, reason, final), pallet AGVs
    transfer: object = None  # transfers.JobTransfer, the slide 14 handshake; None for a movement without a load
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

    def start(self, vehicle, load, plan, field, routes=None, test_motion=False):
        if any(j.state == "Interlocked" for j in self.jobs.values()):
            raise ValueError("Fleet interlocked: verify stopped robots and clear the fault first")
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
            worker.send("plan", goals=plan["goals"], radius=radius, **extra)
        except (OSError, RuntimeError, ValueError):
            self.workers.pop(vehicle, None)
            worker.close()
            raise
        job = self.jobs[vehicle] = Movement(vehicle, load, plan, radius, worker, since=self.clock())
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
        j.points = j.proposal = None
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

    def tell(self, j, text, level=None):
        if self.report is not None:
            try:
                self.report(f"FMS {j.vehicle}", text, level)
            except Exception:
                pass  # the log view must never break dispatch

    def clear(self, vehicle):
        j = self.jobs.get(vehicle)
        if not j or j.worker or j.state != "Interlocked":
            raise ValueError("Wait for the worker to exit before clearing an inspected fault")
        self.traffic.release(vehicle)
        j.state, j.detail = "Cleared", "Operator verified Nav2 idle and physical standstill"

    def _event(self, j, e, field, zones):
        kind = e["event"]
        if kind == "command":  # a report for the operator; the job's own state follows path / arrived / done / failed
            j.command = {k: v for k, v in e.items() if k != "event"}
            return
        if kind in ("blocked", "clear"):  # the vehicle's own obstacle watch (TR-16); its grant and its job stay as they are
            if j.state == "Moving":
                j.detail = self._following(j)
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
            if j.vehicle in self.traffic.grants:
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
            j.points, j.state = points, "Waiting"
            try:
                j.proposal = self.traffic.proposal(points, j.radius, zones)
            except DirectionConflict as error:
                j.proposal, j.detail = None, str(error)
            j.retry_at = self.clock() + 10 * min(6, j.attempts+1)
        elif kind == "arrived" and e.get("index") == j.index and j.state == "Moving":
            if not field or math.dist(field[j.vehicle][0], j.plan["goals"][j.index]["position"][:2]) > 0.35:
                raise ValueError("Nav2 arrival disagrees with the live PhysX chassis position")
            self.traffic.release(j.vehicle)
            j.index += 1
            j.attempts, j.since = 0, self.clock()
            j.points = j.proposal = None
            more = j.index < len(j.plan["goals"])  # a one-goal job (a vehicle stepping aside) ends at its only goal
            j.state = "Planning" if more else "At destination"
            j.detail = "Confirm source handoff before departure" if more else "Navigation only"
        elif kind == "done" and j.state == "At destination":
            j.state = "Finishing"
        else:
            raise ValueError(f"Unexpected worker event {kind!r} in {j.state}")

    @staticmethod
    def _following(j):
        return "Following granted path to " + ("source" if j.index == 0 else "destination")

    def _trim(self, j, field, zones):
        """Give back the corridor the vehicle has already driven: every TRIM_METRES its grant is cut down to the cells of the granted path
        still ahead plus its own body, and the zones those touch. A grant only shrinks. A whole trip used to stay reserved until arrival
        (Mac fleet runs 2026-12-17: 604 vehicle-seconds of 584 s spent waiting for another vehicle's corridor)."""
        xy = field[j.vehicle][0]
        if j.trimmed_at is not None and math.dist(xy, j.trimmed_at) < TRIM_METRES:
            return
        # forward only, and not past the next cusp: a path that comes back alongside itself has closer points after it (e2e-23)
        cusp = j.passed + direction_pieces(j.granted[j.passed:])[0][1]
        window = j.granted[j.passed:min(j.passed + TRIM_WINDOW, cusp + 1)]
        j.passed += min(range(len(window)), key=lambda i: math.dist(window[i], xy))
        j.trimmed_at = xy
        try:
            ahead, touched = self.traffic.proposal(j.granted[j.passed:], j.radius, zones)
        except (DirectionConflict, ValueError):
            return  # keep the grant as it is
        granted, held = self.traffic.grants[j.vehicle]
        body = corridor([xy], j.radius)
        here = {z.name for z in zones if z.intersects(xy, xy, j.radius)}
        self.traffic.grants[j.vehicle] = granted & (ahead | body), {z for z in held if z in touched or z in here}

    def _in_the_way(self, j, field, zones):
        cells, touched = j.proposal
        return self.traffic.standing_on(j.vehicle, cells, field, [z for z in zones if z.name in touched], j.points)

    def _turns(self, field, zones):
        """The order in which jobs get their path: first those already on their way, then the longest wait. A vehicle standing in another
        one's way goes just before it. So a job only ever waits for one earlier in this order, and they cannot wait for each other."""
        active, order = {j.vehicle: j for j in self.active}, {}

        def add(j, asked=()):
            if j.vehicle in order or j.vehicle in asked:
                return
            if j.state == "Waiting" and j.proposal and field and j.vehicle in field:
                for other in self._in_the_way(j, field, zones):
                    if other in active:
                        add(active[other], (*asked, j.vehicle))
            order[j.vehicle] = j

        for j in sorted(active.values(), key=lambda job: (job.vehicle not in self.traffic.grants, job.since)):
            add(j)
        return list(order.values())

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
                    self._trim(j, field, zones)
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
                elif j.state == "Waiting" and not any(k.state == "Interlocked" for k in self.jobs.values()):
                    if j.proposal is not None:
                        first = next((k for k in ahead if self.traffic.conflict(k.proposal, j.proposal)), None)
                        j.detail = (f"Waiting for {first.vehicle}, which has waited longer" if first
                                    else self.traffic.reserve(j.vehicle, j.points, field, zones, j.proposal))
                    if j.proposal is not None and not j.detail:
                        j.worker.send("grant")
                        j.granted, j.passed, j.trimmed_at = j.points, 0, tuple(j.points[0])  # first trim after TRIM_METRES
                        j.state = "Moving"
                        j.detail = self._following(j)
                    elif j.attempts < 3 and self.clock() >= j.retry_at:
                        self.replan(j.vehicle)
                    # a parked vehicle without a job may never move: a job blocked by one holds up nobody else
                    if j.state == "Waiting" and j.proposal and all(
                            any(k.vehicle == other for k in self.active) for other in self._in_the_way(j, field, zones)):
                        ahead.append(j)
            except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
                self.interlock(j, str(exc))
        if any(j.state == "Interlocked" for j in self.jobs.values()):
            for other in self.active:
                if other.state not in ("Interlocked", "Stopped", "Finishing"):
                    self.interlock(other, "Stopped for fleet traffic interlock")
