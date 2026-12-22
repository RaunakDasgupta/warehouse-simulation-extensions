"""Who gets which job: eligibility (including battery), priority with bounded aging, nearest vehicle, and charging orders.

Pure Python so the console, the Simulator and the tests share one set of rules.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Policy:
    aging_per_minute: float = 1.0  # priority points a waiting request gains per minute
    aging_cap: float = 10.0  # the most aging can add, so a request cannot outrank everything forever
    min_battery: float = 30.0  # percent needed to accept a job
    charge_below: float = 35.0  # idle vehicles below this are sent to charge
    charge_to: float = 90.0  # charging vehicles leave the dock at this level

    @classmethod
    def from_baseline(cls, values):
        """The running FMS's policy: slide 17's thresholds from the parameter baseline (the field defaults serve the tests)."""
        return cls(min_battery=values["charging.mission_min_soc"], charge_below=values["charging.request_soc"],
                   charge_to=values["charging.release_soc"])


@dataclass(frozen=True)
class Request:
    id: str
    route: str
    role: str
    priority: float
    created: float  # seconds; the arrival time that breaks ties first-in-first-out
    source: str
    destination: str
    load: str
    source_xy: tuple = (0.0, 0.0)


@dataclass(frozen=True)
class VehicleState:
    id: str
    role: str
    state: str  # idle, busy, charging or fault
    battery: float | None  # percent, None when nothing reports it
    xy: tuple
    approved: bool  # authored dispatch approval
    commissioned: bool  # drive controls commissioned


@dataclass(frozen=True)
class Assignment:
    request: Request
    vehicle: str


@dataclass(frozen=True)
class ChargeOrder:
    action: str  # charge or release
    vehicle: str
    dock: str


@dataclass
class Plan:
    assignments: list = field(default_factory=list)
    waiting: list = field(default_factory=list)
    notes: dict = field(default_factory=dict)  # request id -> why no vehicle took it


def effective_priority(request: Request, now: float, policy: Policy) -> float:
    waited_minutes = max(0.0, (now - request.created) / 60.0)
    return request.priority + min(policy.aging_cap, policy.aging_per_minute * waited_minutes)


def order_requests(requests, now: float, policy: Policy) -> list:
    """Highest effective priority first; equal priority keeps arrival order (earlier created, then queue position)."""
    indexed = list(enumerate(requests))
    indexed.sort(key=lambda pair: (-effective_priority(pair[1], now, policy), pair[1].created, pair[0]))
    return [request for _, request in indexed]


def ineligible_reason(vehicle: VehicleState, request: Request, policy: Policy) -> str | None:
    if vehicle.role != request.role:
        return f"{vehicle.id} is a {vehicle.role} vehicle, not {request.role}"
    if not vehicle.approved:
        return f"{vehicle.id} is not approved for dispatch"
    if not vehicle.commissioned:
        return f"{vehicle.id} controls are not commissioned"
    if vehicle.state == "busy":
        return f"{vehicle.id} is busy"
    if vehicle.state == "charging":
        return f"{vehicle.id} is charging"
    if vehicle.state == "fault":
        return f"{vehicle.id} has a fault"
    if vehicle.battery is None:
        return f"{vehicle.id} battery level is not reported"
    if vehicle.battery < policy.min_battery:
        return f"{vehicle.id} battery {vehicle.battery:g}% is below the {policy.min_battery:g}% minimum"
    return None


def plan_assignments(requests, vehicles, now: float, policy: Policy, distance, travel=None) -> Plan:
    """Serve requests in priority order; each takes the nearest eligible vehicle and a vehicle takes one job. `travel(vehicle, request)`,
    where given, is the drive to the source in metres, and raises ValueError when the vehicle has no permitted route."""
    travel = travel or (lambda vehicle, request: distance(vehicle.xy, request.source_xy))
    plan, taken = Plan(), set()
    for request in order_requests(requests, now, policy):
        candidates, reasons = [], []
        for vehicle in vehicles:
            if vehicle.id in taken:
                reasons.append(f"{vehicle.id} was assigned to a higher-priority request")
                continue
            reason = ineligible_reason(vehicle, request, policy)
            if reason is None:
                try:
                    candidates.append((travel(vehicle, request), vehicle.id))
                    continue
                except ValueError as error:
                    reason = f"{vehicle.id}: {error}"
            reasons.append(reason)
        if candidates:
            best = min(candidates, key=lambda c: c[0])[1]
            taken.add(best)
            plan.assignments.append(Assignment(request, best))
        else:
            plan.waiting.append(request)
            plan.notes[request.id] = "; ".join(reasons) or "no vehicles"
    return plan


def charge_orders(vehicles, docks, policy: Policy, distance) -> list:
    """docks: name -> (xy, role, occupant or None). Idle low vehicles go to the nearest free dock; charged ones leave."""
    orders, claimed = [], {name for name, (_, _, occupant) in docks.items() if occupant}
    for vehicle in sorted(vehicles, key=lambda v: v.id):
        if vehicle.battery is None:
            continue
        if vehicle.state == "charging" and vehicle.battery >= policy.charge_to:
            dock = next((n for n, (_, _, occupant) in docks.items() if occupant == vehicle.id), None)
            if dock:
                orders.append(ChargeOrder("release", vehicle.id, dock))
        elif vehicle.state == "idle" and vehicle.battery < policy.charge_below:
            free = [(n, xy) for n, (xy, role, _) in docks.items() if role == vehicle.role and n not in claimed]
            if free:
                name = min(free, key=lambda item: distance(vehicle.xy, item[1]))[0]
                claimed.add(name)
                orders.append(ChargeOrder("charge", vehicle.id, name))
    return orders
