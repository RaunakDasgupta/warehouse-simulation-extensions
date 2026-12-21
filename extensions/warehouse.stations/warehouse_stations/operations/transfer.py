"""The common transfer handshake (V8 slide 14): request, reserve destination, dispatch, arrive with align and interlock, confirm receipt,
commit location and release. One transfer ID per physical move.

A repeated or late message for a step already done changes nothing, so it can never make a second physical transfer. A step out of
order, a timeout or a failed interlock holds the transfer for reconciliation; a transfer ID reused with other contents, or a receipt for
another load, quarantines it for review (V8 slide 18). Neither is ever treated as completion (TR-21).
"""
from dataclasses import dataclass, field

from ..slots.endpoint import Blocked

STEPS = ("requested", "reserved", "dispatched", "picked_up", "arrived", "transferred", "committed")
STOPPED = ("held", "quarantined", "cancelled", "committed")


@dataclass
class Transfer:
    transfer_id: str
    load_id: str
    source: str
    destination: str
    status: str = "requested"
    vehicle: str = ""
    reason: str = ""
    last_good: str = "requested"
    since: float = 0.0  # when the current status began
    events: list = field(default_factory=list)  # (status, time, note)

    def record(self):
        """The slide 14 record: transfer ID, load ID, source, destination, status and event time, one row per event."""
        return [{"transfer_id": self.transfer_id, "load_id": self.load_id, "source": self.source, "destination": self.destination,
                 "status": status, "time": time, "note": note} for status, time, note in self.events]


class TransferDesk:
    """Stations' transfer authority over a set of endpoints."""

    def __init__(self, endpoints):
        self.endpoints = endpoints
        self.transfers = {}

    def _set(self, transfer, status, now, note=""):
        transfer.status, transfer.since = status, now
        if status in STEPS:
            transfer.last_good = status
        transfer.events.append((status, now, note))
        return transfer

    def _hold(self, transfer, now, reason, status="held"):
        transfer.reason = reason
        return self._set(transfer, status, now, reason)

    def _step(self, transfer_id, step, now):
        """The transfer if `step` should run now; otherwise None after handling a repeat (no change) or an out-of-order message."""
        transfer = self.transfers[transfer_id]
        if transfer.status in STOPPED:
            return None
        index, current = STEPS.index(step), STEPS.index(transfer.status)
        if current >= index:
            return None  # repeated or late message: already done
        if current != index - 1:
            self._hold(transfer, now, f"{step} before {STEPS[index - 1]}")
            return None
        return transfer

    def request(self, transfer_id, load_id, source, destination, now):
        existing = self.transfers.get(transfer_id)
        if existing:
            if (existing.load_id, existing.source, existing.destination) != (load_id, source, destination):
                return self._hold(existing, now, f"transfer ID reused for {load_id} {source} -> {destination}", "quarantined")
            return existing
        if load_id not in self.endpoints[source].available_loads():
            raise Blocked(f"{source} has no load {load_id} free for pickup")
        transfer = Transfer(transfer_id, load_id, source, destination, since=now)
        self.transfers[transfer_id] = transfer
        return self._set(transfer, "requested", now)

    def reserve(self, transfer_id, now):
        transfer = self._step(transfer_id, "reserved", now)
        if transfer is None:
            return self.transfers[transfer_id]
        destination, source = self.endpoints[transfer.destination], self.endpoints[transfer.source]
        destination.reserve_in(transfer_id, transfer.load_id)  # may refuse: a full destination blocks delivery
        try:
            source.reserve_out(transfer_id, transfer.load_id)
        except Blocked:
            destination.release_in(transfer_id)
            raise
        return self._set(transfer, "reserved", now)

    def dispatch(self, transfer_id, vehicle, now):
        transfer = self._step(transfer_id, "dispatched", now)
        if transfer is None:
            return self.transfers[transfer_id]
        transfer.vehicle = vehicle
        return self._set(transfer, "dispatched", now, vehicle)

    def pick_up(self, transfer_id, now):
        transfer = self._step(transfer_id, "picked_up", now)
        if transfer is None:
            return self.transfers[transfer_id]
        source = self.endpoints[transfer.source]
        source.take(transfer.load_id)
        source.release_out(transfer_id)
        return self._set(transfer, "picked_up", now)

    def arrive(self, transfer_id, now, aligned):
        transfer = self._step(transfer_id, "arrived", now)
        if transfer is None:
            return self.transfers[transfer_id]
        if not aligned:
            return self._hold(transfer, now, "arrived without align and interlock")
        return self._set(transfer, "arrived", now)

    def confirm_receipt(self, transfer_id, load_id, now):
        transfer = self._step(transfer_id, "transferred", now)
        if transfer is None:
            return self.transfers[transfer_id]
        if load_id != transfer.load_id:
            return self._hold(transfer, now, f"receipt names {load_id}, the transfer carries {transfer.load_id}", "quarantined")
        self.endpoints[transfer.destination].receive(transfer_id, load_id, now)
        return self._set(transfer, "transferred", now)

    def commit(self, transfer_id, now):
        transfer = self._step(transfer_id, "committed", now)
        if transfer is None:
            return self.transfers[transfer_id]
        return self._set(transfer, "committed", now, f"at {transfer.destination}")

    def resume(self, transfer_id, now):
        """After reconciliation, continue a held transfer from its last known state. A quarantined one needs review instead."""
        transfer = self.transfers[transfer_id]
        if transfer.status != "held":
            return transfer
        transfer.reason = ""
        return self._set(transfer, transfer.last_good, now, "resumed")

    def hold(self, transfer_id, now, reason):
        """A vehicle or station fault: keep the last good step for reconciliation."""
        transfer = self.transfers[transfer_id]
        return transfer if transfer.status in STOPPED else self._hold(transfer, now, reason)

    def cancel(self, transfer_id, now):
        transfer = self.transfers[transfer_id]
        if transfer.status in STOPPED:
            return transfer
        if STEPS.index(transfer.status) >= STEPS.index("picked_up"):
            return self._hold(transfer, now, "cancel after pickup: the load is on the carrier")
        self.endpoints[transfer.destination].release_in(transfer_id)
        self.endpoints[transfer.source].release_out(transfer_id)
        return self._set(transfer, "cancelled", now)

    def check_timeouts(self, now, limits):
        """Hold every transfer that stayed in a status longer than its limit (seconds by status)."""
        late = [t for t in self.transfers.values() if t.status in limits and now - t.since > limits[t.status]]
        for t in late:
            self._hold(t, now, f"timeout: {t.status} for {now - t.since:g} s")
        return late
