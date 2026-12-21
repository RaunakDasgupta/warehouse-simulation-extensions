"""The vehicle command lifecycle (architecture slide 35), shared by every vehicle type.

Received -> Accepted -> Executing -> Succeeded | Cancelled | Failed; a pre-execution refusal is Rejected. A stop goes Executing ->
Stopping -> Held only once the motion stop is confirmed, and Held keeps the command's phase and progress. Held work resumes only with
authority, route grants and readiness. A terminal command still reports pose, motion and load for FMS reconciliation; completion does
not make the vehicle dispatchable (the FMS decides that).
"""
from dataclasses import dataclass, field

MOVEMENT = ("navigate", "dock", "depart")  # one at a time per vehicle
HANDLING = ("lift", "lower", "attach", "detach")
OUTCOMES = ("succeeded", "cancelled", "failed")
TERMINAL = OUTCOMES + ("rejected",)


class LifecycleError(RuntimeError):
    """A transition the lifecycle does not allow: the caller's bug, not a vehicle outcome."""


@dataclass(frozen=True)
class Readiness:
    """Slide 34: scene binding, controller, map / route revision, localization and load state, checked before accepting movement."""
    scene: bool
    controller: bool
    route_revision: bool
    localized: bool
    load_known: bool

    def missing(self):
        names = {"scene": "scene binding", "controller": "controller", "route_revision": "route revision", "localized": "localization",
                 "load_known": "load state"}
        return [label for key, label in names.items() if not getattr(self, key)]


@dataclass
class Command:
    id: str
    kind: str
    state: str = "received"
    reason: str = ""
    phase: str = ""
    progress: float = 0.0
    pose: tuple | None = None
    final: dict | None = None  # pose, motion and load reported with the terminal outcome
    history: list = field(default_factory=list)  # (state, reason)


class VehicleCommands:
    """One vehicle's commands, from one command source at a time ("fms" or "commissioning")."""

    def __init__(self, vehicle, authority="fms"):
        self.vehicle = vehicle
        self.authority = authority
        self.commands = {}
        self.active = None  # the movement command that is accepted, executing, stopping or held

    def _move(self, command, state, reason=""):
        command.state, command.reason = state, reason
        command.history.append((state, reason))
        if state in TERMINAL and self.active is command:
            self.active = None
        return command

    def _expect(self, command_id, *states):
        command = self.commands[command_id]
        if command.state not in states:
            raise LifecycleError(f"{self.vehicle} {command_id} is {command.state}, not {' or '.join(states)}")
        return command

    def receive(self, command_id, kind):
        if kind not in MOVEMENT + HANDLING:
            raise LifecycleError(f"unknown command kind {kind}")
        command = Command(command_id, kind)
        self.commands[command_id] = command
        return self._move(command, "received")

    def accept(self, command_id, readiness, authority):
        command = self._expect(command_id, "received")
        if authority != self.authority:
            return self._move(command, "rejected", f"{self.authority} holds control of {self.vehicle}, not {authority}")
        if command.kind in MOVEMENT and self.active is not None:
            return self._move(command, "rejected", f"{self.active.id} is still {self.active.state}")
        if command.kind in MOVEMENT and readiness.missing():
            return self._move(command, "rejected", "not ready: " + ", ".join(readiness.missing()))
        if command.kind in MOVEMENT:
            self.active = command
        return self._move(command, "accepted")

    def start(self, command_id):
        return self._move(self._expect(command_id, "accepted"), "executing")

    def report(self, command_id, phase, progress, pose):
        command = self._expect(command_id, "executing", "stopping")
        command.phase, command.progress, command.pose = phase, progress, pose
        return command

    def request_stop(self, command_id, reason):
        return self._move(self._expect(command_id, "executing"), "stopping", reason)

    def confirm_stopped(self, command_id):
        command = self._expect(command_id, "stopping")
        return self._move(command, "held", command.reason)

    def resume(self, command_id, authority, granted, ready):
        command = self._expect(command_id, "held")
        missing = [name for name, ok in (("authority", authority), ("route grant", granted), ("readiness", ready)) if not ok]
        if missing:
            command.reason = "resume needs " + ", ".join(missing)
            return command
        return self._move(command, "executing")

    def finish(self, command_id, outcome, pose, moving, load, reason=""):
        if outcome not in OUTCOMES:
            raise LifecycleError(f"{outcome} is not one of {OUTCOMES}")
        command = self._expect(command_id, "accepted", "executing", "stopping", "held")
        command.final = {"pose": pose, "moving": moving, "load": load}
        return self._move(command, outcome, reason)
