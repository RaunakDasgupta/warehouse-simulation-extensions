"""One slide 14 transfer per load movement (RB.4). The ledger owns the slots; the transfer follows what the ledger and the job confirm and
keeps the ordered event record. Pure Python, so pytest covers it."""
from warehouse_stations.operations.transfer import TransferDesk
from warehouse_stations.slots.endpoint import Endpoint


class JobTransfer:
    """The transfer of one job, on a desk of its own: the job starts only once the ledger has the load and reserved the destination."""

    def __init__(self, transfer_id, load, source, destination, vehicle, now):
        at_source = Endpoint(source, releases=True)
        at_source.put(load)
        self.id, self.load = transfer_id, load
        self.desk = TransferDesk({source: at_source, destination: Endpoint(destination, accepts=True)})
        self.desk.request(transfer_id, load, source, destination, now)
        self.desk.reserve(transfer_id, now)
        self.desk.dispatch(transfer_id, vehicle, now)

    @property
    def reason(self):
        return self.desk.transfers[self.id].reason

    def record(self):
        return self.desk.transfers[self.id].record()


def open_transfer(run, load, source, destination, vehicle, now):
    return JobTransfer(f"{run}:{load}:{source}>{destination}", load, source, destination, vehicle, now)


def follow(job, now):
    """Bring the job's transfer up to date; returns the statuses it went through. Called every tick: a step already done changes nothing."""
    transfer = job.transfer
    if transfer is None:
        return []
    desk, before = transfer.desk, len(transfer.record())
    if job.released:  # the ledger accepted the departure
        desk.pick_up(transfer.id, now)
    if job.state in ("At destination", "Finishing", "Delivered to approach"):  # pose checked by the worker and against PhysX
        desk.arrive(transfer.id, now, aligned=True)
    if job.placed:  # the ledger accepted the placement
        desk.confirm_receipt(transfer.id, transfer.load, now)
        desk.commit(transfer.id, now)
    if job.state in ("Cancelled", "Stopped"):
        desk.cancel(transfer.id, now)
    elif job.state == "Interlocked":
        desk.hold(transfer.id, now, job.detail)
    return [row["status"] for row in transfer.record()[before:]]
