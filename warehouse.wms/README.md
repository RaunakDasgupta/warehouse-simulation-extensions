# Warehouse WMS Connector

This extension connects the existing storefront/WMS API to the simulator. It
does not create or replace the storefront.

Set `exts."warehouse.wms".apiUrl` to the API base URL. The client reads
`GET /simulation/status`, claims work through `GET /simulation/missions/next`,
checks `GET /simulation/missions/{missionId}`, and reports progress with
`PATCH /simulation/missions/{missionId}`. The local storefront defaults to
`http://localhost:8001/api/v1`. Set `WAREHOUSE_MISSION_TOKEN` in both the
backend and Isaac environments; use HTTPS for a remote API. An empty queue
returns no mission. Transport, authentication, and protocol errors surface as
errors, not empty queues.

**Who calls what.** This extension is the storefront client shared by the other extensions. The **WMS tab** only reads (and records
return decisions). The **FMS** uses the same client to do the work: claim a mission (`GET /simulation/missions/next`, or `?order=ORD_nnnn`
for a specific order), report mission progress (`PATCH /simulation/missions/{id}`), reserve, depart and place in the slot ledger
(`/simulation/slots/...`), read and receive loads (`/simulation/loads`), seed demo work once per run (`POST /simulation/demo/seed`) and read
transports. All of them send `Authorization: Bearer $WAREHOUSE_MISSION_TOKEN`, which must equal the backend's `WAREHOUSE_MISSION_TOKEN`.
The API must be reachable at `apiUrl` (default `http://localhost:8001/api/v1`; port 8000 is another program on some PCs). For the full
start-up order and what each button does, see the
[operating guide](../warehouse.simulator/README.md#running-the-fleet-wms-and-fms-operating-guide).

Open the **WMS** tab of the Warehouse Simulator window on the Phase 1 fleet scene (the extension has no window of its own). It is read-only apart from return decisions and has tabs **Orders**,
**Inventory**, **Product catalog**, **Transport requests** and **Diagnostics**.
**Refresh from WMS** reads `/orders`, `/products`, `/simulation/status`,
`/simulation/stock`, `/simulation/loads`, `/simulation/slots`, `/simulation/transports`,
`/simulation/returns` and `/simulation/reconciliation` outside the Kit UI thread.
Select an order to inspect its actual lines, available stock, fulfilment step,
its load (ID, state, mission status; origin, destination and vehicle only when
the latest mission is for that order) and a fulfilment stepper derived from the
reported mission and order step. "Ready for dispatch" is never shown until every
load of the order is confirmed at its hand-off (a pallet at `OUTBOUND_PALLET` for bulk).
**Inventory** shows total, reserved, available and **quarantined** stock from the
storefront's reservations and returns. A cancelling order reads "Cancelling:
waiting for the warehouse" and only becomes "Cancelled" once the load has been
discarded. **Transport requests** lists every load, the replenishment and
trolley runs, and returns; each return awaiting a decision has Accepted /
Rejected / Uncertain buttons (the only writes this window makes; rejected and
uncertain stock is quarantined and never orderable). The footer also shows the
storefront's inventory reconciliation. The latest WMS mission is not an assignment registry. A
pickup is not a packing or dispatch confirmation. Diagnostics distinguish
empty responses from request failures. Missing vehicle, port or load data is
not inferred. The panel never calls the claim or update endpoints. The
**Station handoff** list shows the slots the selected order's load holds or has
reserved (from `/simulation/slots`), **Select load in scene** selects
`/World/Loads/<load ID>` when that object exists, and the footer checks the ledger
(not the scene) for a load occupying two slots. The reference's CSV import,
import validation and order history are not built yet.

If the storefront requires login, set `WAREHOUSE_STOREFRONT_TOKEN` to a
storefront bearer token authorized to view the intended orders; the mission
credential is not sent to order or product endpoints. Reopen or refresh for a
new snapshot; this panel does not import inventory or command vehicles.
