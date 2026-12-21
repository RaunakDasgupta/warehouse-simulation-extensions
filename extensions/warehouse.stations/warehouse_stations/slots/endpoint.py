"""One handoff endpoint as a timed, finite buffer (V8 slides 02 and 13): counters, ready / busy / fault, release and processing timers.

Backpressure is mandatory: a full endpoint refuses deliveries and an endpoint without a free load refuses pickups. Times are simulation
seconds supplied by the caller.
"""


class Blocked(Exception):
    """A request refused by backpressure or a fault. Nothing changed; the caller may retry when the endpoint frees up."""


class Endpoint:
    def __init__(self, id, capacity=1, releases=False, accepts=False, release_interval=None, process_seconds=None):
        self.id = id
        self.capacity = capacity
        self.releases = releases  # vehicles pick loads up here
        self.accepts = accepts  # vehicles deliver loads here
        self.release_interval = release_interval  # a timed source makes a new load this often while it has space
        self.process_seconds = process_seconds  # a timed destination clears a delivered load after this long
        self.loads = []  # present, oldest first
        self.reserved_in = {}  # transfer id -> load id on its way here
        self.reserved_out = {}  # transfer id -> present load promised to a pickup
        self.processed = []
        self.fault_reason = ""
        self._next_release = release_interval
        self._full_since = None
        self._blocked = 0.0
        self._processing = None  # (load id, done at)

    @property
    def state(self):
        if self.fault_reason:
            return "fault"
        return "busy" if self._processing else "ready"

    def free_space(self):
        return self.capacity - len(self.loads) - len(self.reserved_in)

    def can_accept(self):
        return self.state != "fault" and self.free_space() > 0

    def available_loads(self):
        promised = set(self.reserved_out.values())
        return [load for load in self.loads if load not in promised]

    def _refuse_if_faulted(self):
        if self.fault_reason:
            raise Blocked(f"{self.id} is in fault: {self.fault_reason}")

    def reserve_in(self, transfer_id, load_id):
        self._refuse_if_faulted()
        if self.free_space() <= 0:
            raise Blocked(f"{self.id} is full ({len(self.loads)} present, {len(self.reserved_in)} on the way, capacity {self.capacity})")
        self.reserved_in[transfer_id] = load_id

    def release_in(self, transfer_id):
        self.reserved_in.pop(transfer_id, None)

    def reserve_out(self, transfer_id, load_id):
        self._refuse_if_faulted()
        if load_id not in self.available_loads():
            raise Blocked(f"{self.id} has no load {load_id} free for pickup")
        self.reserved_out[transfer_id] = load_id

    def release_out(self, transfer_id):
        self.reserved_out.pop(transfer_id, None)

    def put(self, load_id):
        """A load placed here without a handshake (a source releasing it, or setup)."""
        if self.free_space() <= 0:
            raise Blocked(f"{self.id} is full")
        self.loads.append(load_id)

    def take(self, load_id):
        self.loads.remove(load_id)

    def receive(self, transfer_id, load_id, now):
        """The reserved load is physically here; a timed destination starts processing it."""
        self.reserved_in.pop(transfer_id)
        self.loads.append(load_id)
        self._start_processing(now)

    def fault(self, reason):
        self.fault_reason = reason

    def clear_fault(self):
        self.fault_reason = ""

    def blocked_seconds(self, now):
        """How long a timed source has waited, full, with a load due."""
        return self._blocked + (now - self._full_since if self._full_since is not None else 0.0)

    def advance(self, now, make_load_id):
        """Run the timers up to `now`; returns the loads released (made available for pickup)."""
        released = []
        if self.process_seconds is not None:
            while self._processing and now >= self._processing[1]:
                load, done_at = self._processing
                self.loads.remove(load)
                self.processed.append(load)
                self._processing = None
                self._start_processing(done_at)
        if self.release_interval is None or self.fault_reason:
            return released
        while self._next_release is not None and now >= self._next_release:
            if self.free_space() <= 0:
                self._full_since = self._full_since if self._full_since is not None else self._next_release
                break
            at = self._next_release
            if self._full_since is not None:  # space freed after a wait: release at once, then on the interval again
                self._blocked += now - self._full_since
                self._full_since = None
                at = now
            load = make_load_id()
            self.loads.append(load)
            released.append(load)
            self._next_release = at + self.release_interval
        return released

    def _start_processing(self, now):
        if self.process_seconds is None or self._processing:
            return
        waiting = [load for load in self.loads if load not in self.reserved_out.values()]
        if waiting:
            self._processing = (waiting[0], now + self.process_seconds)
