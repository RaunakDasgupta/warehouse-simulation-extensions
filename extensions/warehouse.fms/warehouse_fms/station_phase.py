"""What happens at each station slot now (arch slide 98), with how long it has lasted and why it stands. Only shown: a time here never frees
anything (TR-21). Kit-free."""


def phase(slot, visits, timers):
    """(phase, detail). `visits`: [(vehicle, load, standing at the port?)] for the vehicles whose goal is this port."""
    load = slot.get("loadId")
    if slot.get("blocked"):
        return "Blocked", f"out of service: {slot.get('note') or 'no reason given'}"
    if slot.get("state") == "unknown":
        return "Unresolved", "what stands here has to be checked"
    for vehicle, brought, there in visits:
        if there:
            return "Transferring", f"{vehicle}, {brought}"
    if slot.get("state") == "occupied":
        return ("Processing" if load in timers else "Ready for pickup"), load or ""
    if visits:
        return "Awaiting docking", f"{visits[0][0]} is on its way"
    return "Idle", ""


class Phases:
    def __init__(self):
        self.now, self.seen = 0.0, {}  # port -> (phase, detail, since)

    def update(self, now, slots, visits, timers):
        """`visits`: [(port, vehicle, load, there)]."""
        if now < self.now:
            self.seen.clear()
        self.now = now
        for slot in slots:
            port = slot["port"]
            name, detail = phase(slot, [v[1:] for v in visits if v[0] == port], timers)
            old = self.seen.get(port)
            self.seen[port] = name, detail, old[2] if old and old[0] == name else now

    def rows(self, now):
        return {port: (name, detail, max(0.0, now - since)) for port, (name, detail, since) in self.seen.items()}
