"""The charger handshake (architecture slides 31, 39 and 117): reserve, dock, connect, charge, disconnect, depart. The battery level may
rise only while `charging` is true: a connection confirmed by a docked vehicle, never a timer alone. One compatible vehicle per charger."""
from ..slots.endpoint import Blocked

CONNECT_SECONDS = 3.0  # simulation seconds to connect, and to disconnect
IN_USE = ("reserved", "connecting", "charging", "disconnecting")  # its vehicle is out of service (arch slide 31)


class Charger:
    def __init__(self, name, role):
        self.name, self.role = name, role
        self.state, self.vehicle, self.since = "available", None, 0.0
        self.events = []  # (state, time, note)

    @property
    def charging(self):
        return self.state == "charging"

    @property
    def in_use(self):
        return self.state in IN_USE

    def _set(self, state, now, note=""):
        self.state, self.since = state, now
        self.events = [*self.events, (state, now, note)][-50:]

    def reserve(self, vehicle, role, now):
        if self.state == "disabled":
            raise Blocked(f"{self.name} is disabled")
        if role != self.role:
            raise Blocked(f"{self.name} is a {self.role} charger")
        if self.vehicle not in (None, vehicle) or self.in_use:
            raise Blocked(f"{self.name} is {self.state} for {self.vehicle}")
        self.vehicle = vehicle
        self._set("reserved", now, vehicle)

    def update(self, now, connected):
        """`connected`: its vehicle stands docked at the charger with no movement open."""
        if self.state == "reserved" and connected:
            self._set("connecting", now)
        elif self.state in ("connecting", "charging") and not connected:
            self._set("reserved", now, "connection lost")
        elif self.state == "connecting" and now - self.since >= CONNECT_SECONDS:
            self._set("charging", now)
        elif self.state == "disconnecting" and now - self.since >= CONNECT_SECONDS:
            self._set("charged", now)
        elif self.state == "charged" and not connected:
            self._clear("available", now)

    def finish(self, now):
        if self.charging:
            self._set("disconnecting", now)

    def enable(self, on, now):
        """A charger taken out of use (V8 slide 19) stops charging at once; its vehicle looks for another one."""
        if on == (self.state == "disabled"):
            self._clear("available" if on else "disabled", now)

    def _clear(self, state, now):
        self._set(state, now, f"{self.vehicle} left" if self.vehicle else "")
        self.vehicle = None
