# Warehouse WMS Connector

This extension holds the warehouse: its ledger (`ledger.py`, PostgreSQL) keeps loads, missions, slots, transports, returns and bay
stock, and its order sync (`order_sync.py`) takes orders from the storefront and reports back what the customer must see. The storefront
owns orders; the extensions own warehouse state (WS.5, 2026-12-16).

**Set up.** One database, the store's: set `WAREHOUSE_LEDGER_URL` where Isaac starts to the same database as the backend's `DATABASE_URL`
(e.g. `postgresql://postgres:PASSWORD@localhost:5432/storefront_live`; `postgresql+psycopg://` as in the `.env` works too). Without it every
warehouse call fails with "The warehouse ledger is not set up". The ledger keeps its tables in their own schema `warehouse` in that
database, made on first use, so they never meet the shop's (both have an `orders` table). `/exts/warehouse.wms/orderSource`
picks where orders come from: `storefront` (default) or `scenario` (a JSON file, `scenarioFile`, for runs without the shop). With the
storefront, set `apiUrl` (default `http://localhost:8001/api/v1`) and `WAREHOUSE_MISSION_TOKEN` equal to the backend's.

**The shop's thin order API** is all the extensions call there, every call safe to retry: `GET /simulation/orders?since=` (new and changed
orders), `POST /simulation/orders/{code}/accept|commit|progress|cancelled`, `POST /simulation/returns/{code}/outcome`,
`POST /simulation/stock/receipts`, and `GET /simulation/stock/locations` (read once, when a new ledger has no bays yet). A 409 is the shop's
refusal (for example a commit while the customer's cancel waits) and is not repeated; other failures are retried on the next pass.

**Who calls what.** `service.py` builds one warehouse per process: the ledger for warehouse calls, the order sync every few seconds. The
**FMS** claims missions, reserves, departs and places loads in slots, receives loads, asks for replenishments and reads transports through
it; the **WMS tab** reads it and records return decisions. A load's departure from its source and a trolley's departure commit their orders
with the shop first, so a customer's cancel cannot slip past a pickup. Operator commands outside Isaac (trolley requests, replenishments,
putting down a load after a stop, the cross-checks): `tools/ledger_cli.py`. For the full start-up order and what each button does, see the
[operating guide](../warehouse.simulator/README.md#running-the-fleet-wms-and-fms-operating-guide).

Open the **WMS** tab of the Warehouse Simulator window on the Phase 1 fleet scene (the extension has no window of its own). It is read-only apart from return decisions and has tabs **Orders**,
**Inventory**, **Product catalog**, **Transport requests** and **Diagnostics**.
**Refresh from WMS** reads the shop's `/orders` and `/products`, and the ledger's mission status, stock, loads, slots, transports,
returns and reconciliation, outside the Kit UI thread.
Select an order to inspect its actual lines, available stock, fulfilment step,
its load (ID, state, mission status; origin, destination and vehicle only when
the latest mission is for that order) and a fulfilment stepper derived from the
reported mission and order step. "Ready for dispatch" is never shown until every
load of the order is confirmed at its hand-off (a pallet at `OUTBOUND_PALLET` or `OUTBOUND_PALLET_2` for bulk).
**Inventory** shows total, reserved, available and **quarantined** bay stock from the
ledger's reservations and returns. A cancelling order reads "Cancelling:
waiting for the warehouse" and only becomes "Cancelled" once the load has been
discarded. **Transport requests** lists every load, the replenishment and
trolley runs, and returns; each return awaiting a decision has Accepted /
Rejected / Uncertain buttons (the only writes this window makes; rejected and
uncertain stock is quarantined and never orderable). The footer also shows the
ledger's reconciliation. The latest WMS mission is not an assignment registry. A
pickup is not a packing or dispatch confirmation. Diagnostics distinguish
empty responses from request failures. Missing vehicle, port or load data is
not inferred. The panel never calls the claim or update endpoints. The
**Station handoff** list shows the slots the selected order's load holds or has
reserved (from the ledger's slots), **Select load in scene** selects
`/World/Loads/<load ID>` when that object exists, and the footer checks the ledger
(not the scene) for a load occupying two slots. The reference's CSV import,
import validation and order history are not built yet.

If the storefront requires login, set `WAREHOUSE_STOREFRONT_TOKEN` to a
storefront bearer token authorized to view the intended orders; the mission
credential is not sent to order or product endpoints. Reopen or refresh for a
new snapshot; this panel does not import inventory or command vehicles.
