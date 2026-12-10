<!-- Slide number: 1 -->
Warehouse fleet simulation
Phase 1 solution and development handover

Five vehicles.
One coordinated warehouse.
Retail, bulk, replenishment and trolley operations
with controlled cancellation and recovery.


FUNCTIONAL BASELINE v1.0
01
Warehouse Simulator   /   Scope   /   Phase 1 baseline v1.0

<!-- Slide number: 2 -->
Reading guide
The wireframes connect operator actions to system behavior. Detailed contracts and acceptance remain available for implementation.

| Section | Purpose | Slides |
| --- | --- | --- |
| Scope and warehouse model | Fleet, boundaries, inventory and source-only spawning | 1–5 |
| Customer and material journeys | Fulfillment, cancellation, returns and replenishment abort | 6–14 |
| Architecture and extensions | Ownership, native UIs and operational behavior | 15–39 |
| Runtime and asset preparation | Retail trace, motion and artist responsibilities | 40–49 |
| Technical implementation | Stack, interfaces, persistence, recovery and build plan | 50–73 |
| UI wireframe walkthrough | Master workspace, connected route steps and decision branches | 74–87 |
| Acceptance and delivery | Evidence, implementation sequence and freeze | 88–91 |
| Technical reference | Contracts, rules, USD properties and full acceptance matrices | 92–125 |

02
Warehouse Simulator   /   Reading guide   /   Design v1.0

<!-- Slide number: 3 -->
Phase 1 scope: five vehicles and five extensions
Fleet management and navigation across the agreed warehouse journeys. All AMRs carry their loads.



2 forklift AGVs
2 carton AMRs
1 trolley AMR
Guided pallet transport
Autonomous carton transport
Prepared trolley transport
Included
Deferred
Simulator, WMS, FMS, vehicles and stations. Customer web storefront, four journeys, cancellation and controlled returns.
OEM connectors, detailed handling mechanics, payments, partial cancellation, post-dispatch returns and Unbox sorting.
Five vehicles is the agreed workload. Performance and acceptance still require measured implementation evidence.
03
Warehouse Simulator   /   Scope   /   Phase 1 baseline v1.0

<!-- Slide number: 4 -->
Inventory, asset templates and the physical warehouse
WMS decides what stock is released. Simulator creates the identified load at an authorized source.
Inventory CSV
One released load
warehouse.wms
System / location, SKU, quantity
Starting stock for the scenario
Validate stock and reserve quantities.
Select source and request release.

Product and load definitions
SKU, pack rules and mappings.
USD: pallet, carton and trolley.
warehouse.simulator
Artist-authored warehouse
Resolve template and source pose.
Create one load after Stations authorizes.
Systems, vehicle bindings and exact
load-placement / docking markers
SKU contents stay in WMS.
The USD asset supplies appearance.
Opening the warehouse does not spawn every CSV item. A workflow releases each required physical load.
04
Warehouse Simulator   /   Warehouse model   /   Phase 1 baseline v1.0

<!-- Slide number: 5 -->
Source-only spawning: one carton through the journey
Example: CARTON_1001 appears at AutoStore output and keeps its identity through packing and shipping.




1  Release at source
2  Carry the same carton
3  Receive and process
4  Stage at shipping
Reserve stock and free source space.
Stations authorizes one load creation.
Simulator confirms the load binding.
WMS requests movement through FMS.
PACKING_IN receives the existing load.
PACKING_OUT hands off that same carton.
SHIPPING_IN receives the delivery.
No second carton spawns here.
Occupied sources wait. Retries reuse request and load IDs. Full access-point policy: slide 101.
05
Warehouse Simulator   /   Warehouse model   /   Phase 1 baseline v1.0

<!-- Slide number: 6 -->
Retail journey: one carton, two AMR missions
Checkout releases a prepared open carton. Packing changes its appearance while the load ID stays the same.
Customer checkout
WMS validates availability and reserves the order contents.
CARTON_1001





1
2
3
4
5
AutoStore
source release
AMR delivery
to packing
Packing
complete
AMR delivery
to shipping
Ready for
dispatch
Stations + Simulator
FMS + Vehicles
Stations + WMS
FMS + Vehicles
WMS
Identity survives packing
Two independently assigned legs
Customer status follows evidence
Open becomes closed after the emulated delay. The carton ID and SKU contents remain unchanged.
FMS reserves receiving capacity for each leg. Any eligible carton AMR can perform the second mission.
All cartons must arrive at shipping. Cancellation is eligible before trolley loading or dispatch commits.
06
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 7 -->
Bulk journey: full pallets from ASRS to outbound
Each pallet moves under its own mission. The order is ready when every required pallet is staged.
Bulk checkout
Example: two full pallets. WMS validates pack quantities and reserves stock.
2 pallet missions



1
2
3
ASRS output
Forklift AGV transport
Outbound pallet buffer
Stations + Simulator
FMS + Vehicles
Stations + WMS
Source release
One pallet per mission
Staging precedes dispatch
Emulated retrieval releases PALLET_2001, then PALLET_2002 as output capacity permits.
Reserve the outbound slot before collection. Confirm docking, transfer and full AGV departure.
Both pallets must arrive. A confirmed simulated dispatch completes the outbound transaction.
07
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 8 -->
Replenishment journey: two sources, one handoff
WMS selects inbound stock or ASRS stock and requests a pallet delivery to the receiving system.
Replenishment
Operator request or configured stock threshold. One source is selected.
PALLET_3001


Inbound receipt

Introduces new stock
at the inbound buffer.

ASRS retrieval
Relocates existing
warehouse stock.
ONE SUPPLY SOURCE
FORKLIFT AGV TRANSPORT
REPLENISHMENT HANDOFF
Reserve capacity before pickup
Same pallet through delivery
Internal acceptance completes it
Stations releases the source pallet when its slot is free. FMS reserves the receiving handoff.
Vehicles docks and stops. Stations authorizes placement and Simulator confirms the load.
WMS commits receiving stock. Simulator removes the external load before the slot is freed.
Stingray boundary: pallet-compatible external handoff. Internal depalletizing and storage operations are emulated.
08
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 9 -->
Trolley journey: carry the prepared load to outbound
A loaded trolley is ready at staging. The AMR lifts and carries it on the vehicle platform.
Trolley release
WMS commits the order-to-trolley mapping. Cancellation then closes.
TROLLEY_4001



1
2
3
Prepared trolley staging
AMR lifts and carries
Outbound trolley buffer
Stations + Simulator
FMS + Vehicles
Stations + WMS
Preparation is assumed complete
Loaded navigation rules apply
Delivery and dispatch are separate
Commit contents once. Reconcile upstream cartons and reject cancellation for orders already loaded.
Reserve the destination. Confirm platform attachment and apply trolley footprint and clearance limits.
Confirm placement and full AMR departure. The trolley waits for explicit simulated dispatch.
09
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 10 -->
Cancellation closes at trolley loading or dispatch
The whole order remains eligible only while neither commitment has occurred.
Commitment boundary



OR
Eligible stages
Any order carton loaded
into a trolley
Any part of the order
dispatched
Queued, preparing, at source,
in transit, at packing or staged
at shipping before dispatch.
Reject the cancellation request and continue the original order.
Cancellation accepted first blocks consolidation and dispatch. Stage-by-stage rules: slide 104.
10
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 11 -->
Retail cancellation: Stingray, decanting and AutoStore
CANCEL_1001 recovers the existing CARTON_1001 and returns accepted contents to inventory.
AMR recovery
AMR return
Emulated internal transfer




Current carton
Order-buffer Stingray
Decanting station
AutoStore
WMS confirms location
and load ownership.
Dedicated return receiving,
storage and output slots.
Open, inspect and transfer
accepted contents.
Accept replenishment
and reconcile stock.
Same carton ID through Stingray to decanting. Reserve receiving capacity before each leg.
The carton ends at decanting. Accepted contents continue in the replenishment representation.
Stock stays unavailable until target acceptance. Rejected or uncertain contents remain in quarantine.
11
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 12 -->
Return inventory and cancellation completion
WMS closes the cancellation only after every affected load and quantity has a confirmed disposition.
Requested
RecoveryInProgress
Completed
Block further fulfillment.
Persist the cancellation operation.
Recover the existing load.
Keep return stock non-orderable.
Reconcile every load and quantity.
Persist the final result.

Accepted quantities
Rejected or uncertain
Decant and emulate transfer to AutoStore. Record target acceptance once before stock becomes available.
Use non-orderable quarantine with operator disposition. Record a destination or disposition for every quantity.
Full capacity or vehicle fault: hold confirmed ownership and required resources.
Reconcile capacity or vehicle state before resuming.
Dedicated return slots
Separate from outbound stock
Retries and reload must not duplicate missions, stock credit or loads. Detailed rules: slide 105.
12
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 13 -->
Replenishment abort: the destination acceptance boundary
WMS approves a compatible recovery destination. FMS routes the existing pallet and preserves required resources.
Before release
1

Stop preparation and confirm no later release.
Released / carried
2
Keep at source if supported, or reserve a compatible recovery destination.
Placement pending
3
Resolve transfer and whether destination acceptance can still stop.
Bulk pallet returns
Acceptance committed
4
Use an approved pallet return or
ASRS receiving interface. Restore
availability after receiving acceptance.
Reject abort as too late. Any reversal is a new movement request.
Keep stock allocated while recovery or ownership is unresolved. Detailed decision table: slide 106.
13
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 14 -->
Fulfillment and recovery operating rules
Every scenario preserves load ownership, station capacity, inventory and confirmed completion.
Source occupied
Destination unavailable
Vehicle or transfer fault
Confirmed release
Queue the release. Reuse existing loads and never spawn overlapping copies.
Secure receiving capacity before collection. After pickup, hold safely and ask WMS to approve an alternate.
Retain the load and occupied resources. Reconcile actual attachment or placement before resuming.
Docking, load transfer and full departure are separate confirmations. Timeouts never prove clearance.
Duplicate messages
Reload or reconnect
Multiple loads per order
Concurrent journeys
Return the recorded result. A retry cannot create a second order, movement or stock transaction.
Restore saved ownership and progress. Compare with the scene before resuming work.
Ready for dispatch requires every required load at outbound. Simulated dispatch remains explicit.
All vehicles share FMS traffic control, station capacity and the same WMS inventory.
WMS owns fulfillment. FMS owns traffic. Stations owns slots. Vehicles executes motion. Simulator maintains scene state.
14
Warehouse Simulator   /   Journeys   /   Phase 1 baseline v1.0

<!-- Slide number: 15 -->
Warehouse Simulator technology architecture
Five custom extensions, one operator workspace, and an included customer storefront.
CUSTOM KIT EXTENSIONS • INSIDE ISAAC SIM
ROS 2 RUNTIME
Nav2 + AMCL
1  warehouse.simulator
Saved setup and route CRUD • Scene/load state • Lifecycle • Shared operator UI
Per-AMR planning,
localization and control

Same workstation;
Vehicles owns the adapter.
2  warehouse.wms
3  warehouse.fms
Catalog, inventory, fulfillment
and customer storefront API
Dispatch, traffic and docking grants,
charging schedules and recovery
CUSTOMER WEB APP
Browse → checkout
Order status

Connects to WMS API.
Included in delivery scope.
4  warehouse.vehicles
5  warehouse.stations
Guided AGV control, AMR navigation,
docking and movement feedback
Readiness, slot reservations,
transfers and charger handshakes
Vehicles ↔ ROS 2
NVIDIA ISAAC SIM / OMNIVERSE KIT
OpenUSD scene • Vehicle actuation • Sensors • Simulation clock • ROS 2 Bridge
15
Warehouse Simulator   /   Architecture   /   Phase 1 baseline v1.0

<!-- Slide number: 16 -->
Transport mission runtime flow
After source release, WMS requests transport. Confirmed transfers preserve the same load ID.
WMS
FMS
Vehicles
Stations
Simulator / Nav2
1  Submit transport order
2  Reserve source load and destination capacity
Reservation granted or denied
3  Dispatch movement
4  AMR: Nav2 goals / AGV: local guided control
Sensor-driven motion and docking feedback
5  Docked and stopped
6  Request transfer with vehicle, load and transfer IDs
Commit load state
Transfer confirmed
Pickup confirmed: repeat at delivery. Confirm placement, then clear the station before vehicle reuse.
FMS reports the result to WMS. Faults enter hold/recovery. Occupied zones stay restricted until clearance.
16
Warehouse Simulator   /   Architecture   /   Phase 1 baseline v1.0

<!-- Slide number: 17 -->
Extension dependencies and implementation
Five packages share contracts and one native workspace. No separate connector extension in Phase 1.
WMS includes the storefront API
Startup configuration
Expose catalog, availability, checkout and order status. The external site remains in scope.
Enables the five feature packages and validates the scenario.
Keep adapters inside their owners
Navigation adapters belong to Vehicles. Future OEM adapters remain behind replaceable contracts.
Operational providers
WMS • FMS • Vehicles • Stations
Validate before running
Check provider readiness, scene bindings, active route revision and vehicle readiness.
warehouse.simulator
Contracts, registry, scene, lifecycle, operator UI and results
One authority per resource
WMS owns fulfillment; FMS owns traffic; Stations owns slots; Vehicles owns motion execution.
Deferred: warehouse.integrations and OEM-specific connectors. Internal contracts remain part of the design.
17
Warehouse Simulator   /   Architecture   /   Phase 1 baseline v1.0

<!-- Slide number: 18 -->
warehouse.simulator: setup, scene and operator workspace
The shared warehouse environment supports all five vehicles and the other four extensions.
Asset registry and routes
WMS + storefront API
Discover assets. Create, edit and delete routes. Validate access points, docking profiles and rules. Save or load setups.
CSV stock, inventory, reservations, orders, transport requests, checkout, status and eligible cancellation.

Scene and runtime
FMS + vehicles
Spawn at approved sources. Preserve load identity during transport and placement. Model battery state.
Dispatch, traffic and recovery. Guided driving, AMR navigation and docking.
Lifecycle and interfaces
Stations
Initialize, validate readiness, run and diagnose. Record history/results. Register capabilities, queries and validated commands.
Readiness, occupancy, slot reservations and transfer authorization.
One native operator workspace
2 forklift AGVs + 2 carton AMRs + 1 trolley-carrying AMR. No towing. OEM connectors remain deferred.
18
Warehouse Simulator   /   Simulator   /   Phase 1 baseline v1.0

<!-- Slide number: 19 -->
Simulator UI: source points and reusable loads
Source-load UI reference. The connected Setup > Routes walkthrough is in slides 75–86.

Prepared environment
Discover fixed scene bindings, five vehicles and artist-positioned access points.
Explicit source rules
Inbound, ASRS and AutoStore outputs permit release. Delivery points receive existing loads.
Reusable assets
Resolve prebuilt USD templates. WMS selects contents and requests the physical load.
Persistent identity
Retain IDs through transport and packing. Restore state without spawning duplicates.
19
Warehouse Simulator   /   Simulator   /   Phase 1 baseline v1.0

<!-- Slide number: 20 -->
Route editing and traffic rules: extension ownership
warehouse.simulator owns route authoring. warehouse.fms executes the active network. UI walkthrough: slides 75–86.
Simulator: route editor
Simulator: saved profiles
Add or import routes. Modify nodes, segments and access links. Delete unused routes. Validate and save revisions.
Create, duplicate, import and export route/rule profiles. Reload saved configurations. Show effective values and their source.
FMS: route execution
Controlled activation
Select routes, grant shared-zone entry and replan within the active network. Close or reopen routes through controlled events.
Apply priority at queue decisions. Apply closures and speed restrictions as logged runtime events.
Priority hierarchy
Structural changes
Stop conditions and physical limits first, then occupancy, permissions, fairness and route optimization.
Reject deletion while routes are referenced or occupied. Hold affected work, resolve references and clear the area before activation.
Initial restrictions
Comparable scenarios
No overtaking. Narrow aisles admit one vehicle at a time. Reverse only on validated maneuvers.
Reuse demand, initial inventory, vehicle state and seed. Record profile revisions and runtime changes.
Guide colors: green one-way, blue two-way, amber controlled areas. Route metadata governs movement.
20
Warehouse Simulator   /   Simulator   /   Phase 1 baseline v1.0

<!-- Slide number: 21 -->
warehouse.wms: inventory and order orchestration
WMS owns SKU contents and stock. It decides which identified loads need to move.
1
2
3
4
Catalog and stock
Order reservation
Source release
Transport request
Import quantities by system. Resolve products, packs and asset definitions.
Accept retail / bulk. Atomically check and reserve without duplicate allocation.
Choose source and unique load ID. Release only when source capacity is available.
Request each leg. Advance only after confirmed outcomes.

Persistent live state
Cancellation and returns
Quantities, reservations, load locations and order history stay separate from the CSV baseline.
Apply trolley / dispatch cutoffs. Recover retail cartons through Stingray and decanting.
Stock conservation
Operator visibility
Logical stock becomes load contents once. A visual spawn never adds inventory.
Inspect inventory, orders and transport. Show actionable import and fulfillment errors.
CSV initialization, scenario replacement and replenishment retain their explicit inventory rules.
21
Warehouse Simulator   /   WMS and storefront   /   Phase 1 baseline v1.0

<!-- Slide number: 22 -->
WMS UI: orders, inventory and load progress
The operator can trace one retail order from its reserved contents to the carton moving toward packing.

Order and contents
ORD_1001 allocates 3 detergent units and 2 shampoo units to CARTON_1001.
Physical progress
AMR_CT_01 carries the open carton from AutoStore output to packing input.
Destination stays empty
PACKING_IN is reserved while transport is active. No second carton appears there.
Customer completion
After packing and the shipping leg, WMS reports ready for dispatch.
22
Warehouse Simulator   /   WMS and storefront   /   Phase 1 baseline v1.0

<!-- Slide number: 23 -->
Customer storefront: browse, checkout and track
The web application connects to the API inside warehouse.wms. Retail and bulk share the same inventory.
Browse and choose
1

Current sellable availability, individual retail items and complete bulk packs.
Simulated checkout
2
Collect quantities, validate on submission and create one order per request. Retries reuse identity.
Track and cancel
3
Show confirmed fulfillment and cancellation progress. Reject cancellation after trolley loading or dispatch.
WMS allocates stock and controls load release. The site shows shortage, invalid-quantity and unavailable-service messages.
Demonstration scope: no payments, tax, carrier integration or last-mile delivery. Picking and packing are emulated.
23
Warehouse Simulator   /   WMS and storefront   /   Phase 1 baseline v1.0

<!-- Slide number: 24 -->
Customer storefront reference
Retail and bulk shopping share a simulated checkout and a simple order-progress view.

Illustrative products and prices. The customer sees shopping and order progress, while WMS manages fulfillment.
24
Warehouse Simulator   /   WMS and storefront   /   Phase 1 baseline v1.0

### Notes:
AI-generated storefront concept, not a deployed website. The current cart and the recent order are distinct illustrative records. Retail examples: three detergent items at INR249 total INR747 and two shampoo items at INR199 total INR398, cart total INR1145. Bulk navigation offers complete cartons or pallets. No payment is collected. Customer status remains Preparing while warehouse transport to packing is active. Image provenance: generated_images/exec-98e1a8c8-d384-431a-8821-47173e6fb762.png.

<!-- Slide number: 25 -->
warehouse.fms: one fleet authority
Accept transport requests, coordinate permitted movement and return confirmed outcomes to WMS.
Transport execution


Allocate an eligible vehicle. Track each pickup-to-delivery leg.
Traffic coordination
Select routes, reserve shared zones and explain blocked queues.
Availability and energy
Check health and charge. Schedule compatible chargers between missions.
WMS
Execution partners
Inventory, load contents, demand, priority and alternate destinations.
Vehicles controls motion. Stations owns slots and transfer. Simulator prepares routes, poses and rules.
Recovery and evidence
Retain load ownership. Reconcile faults and record grants, decisions and outcomes.
One active transport per vehicle. Simulator authors routes; FMS grants traffic and docking-zone access.
25
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Five extensions remain; standalone Integrations is deferred. One active transport mission per vehicle. No towing, automatic vehicle rescue or detailed load-transfer physics. A functional freeze does not imply the UI, command schemas or numerical thresholds have been implemented.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
warehouse.fms: agreed functional scope
One fleet authority coordinates five vehicles and reports confirmed transport outcomes to WMS.
Transport execution
Accept WMS requests, allocate an eligible vehicle and track each pickup-to-delivery leg.
Traffic coordination
Select permitted routes, reserve shared zones and explain queues and blocked movements.
Availability and charging
Check vehicle health and energy. Schedule compatible chargers between transport missions.
Recovery and evidence
Reconcile faults, retain load ownership and record decisions, reservations and outcomes.
Simulator prepares the environment
Create, modify and delete routes. Validate and save map bindings, docking profiles and scenario rules.
Vehicles execute movement
Guided forklift control, AMR navigation, docking, controller ownership and motion feedback.
Stations control interfaces
Readiness, slot capacity and occupancy, charger state and transfer authorization. FMS grants docking-zone access.
WMS owns fulfillment
Inventory and load contents, transport demand, business priority and alternate destinations.
Initial fleet: 2 forklift AGVs, 2 carton AMRs and 1 trolley-carrying AMR. One active transport per vehicle.

<!-- Slide number: 26 -->
Route-map example and commissioning boundary
Simulator authors the route network. FMS applies direction, capacity and intersection rules at runtime.
Y north (m)
140
GUIDE LEGEND
N
C  AutoStore output
One-way lane
Travel follows the arrows.
D  Packing handoff
120
B  Stingray input*
Z16
Z17
Z07
AutoStore
A  ASRS output
Two-way connection
Z22
Either direction, subject to grants.
Z02
Pallet ASRS
Z18
Storage
Stingray
100
Z09
Packing
Z21
D
Controlled junction
Z08
A
C
Wait upstream for FMS permission.
F1
C1
B
Z15
H2
J3
Color shows direction, not vehicle type.
H1
80
Z05
J1
ONE-WAY LOOP
EXAMPLE MOVEMENTS
Z10
Order-buffer
Stingray
C2
60
T1
Forklift: A to B
Z03
Pallet processing
Z06
Decanting
ASRS to storage Stingray. Reserve the connecting lane.
40
Carton AMR: C to D to E
Z11
Sorting
Z12
AutoStore to packing, then shipping. Two missions carry the same carton.
F2
E  Shipping handoff*
J2
20
Z19
Z01
Inbound
Trolley AMR: Z11 to Z14
Z20
Z13
Z14
E
Sorting to trolley staging. The AMR carries the trolley.
0
0
20
40
60
80
100
120
140
160
180
200
220
Two-way routes still restrict narrow sections to one vehicle at a time.
J4
D1
D2
D3
D4
D5
X east (m)   /   Warehouse envelope 230 × 140 m
Illustrative layout: validate clearances, turning paths and access points. * Proposed handoffs.
26
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Editable reconstruction of the route example embedded in version 5 of this deck, originally Warehouse_Route_Map_Example.png. Equipment arrangement and route topology follow that illustration. Diagram coordinates are traced for explanation and are not a surveyed layout or an operational route definition. Version 8 equipment arrangement. Directions and starred handoffs are proposed. No occupancy map was supplied. Validate loaded clearance, turning paths, station interfaces and pedestrian crossings before commissioning. Source map annotations: shared two-way spine along C2; green left loop is F2. All routes, arrows, equipment blocks, labels and legend items are native PowerPoint objects.

<!-- Slide number: 27 -->
Vehicle allocation and dispatch
A request becomes an assignment only after eligibility and required resources are confirmed.
1  Queue order
2  Eligibility
3  Energy
Mission priority, bounded aging, then FIFO for ties.
Compatible load / station, valid route, healthy, connected, idle and clear of recovery.
Enough for the mission, travel to a compatible charger and reserve.
Select and commit
Override and reassignment

Choose the lowest estimated permitted-route travel time to pickup among eligible vehicles. One active mission per vehicle.
Operator selection still passes eligibility. Before pickup, reconcile old commands and claims. After pickup, recover the load.
No eligible vehicle: keep the request in the central queue and show its specific blocking reason.
27
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Transport request identifies request ID, load ID, source, destination, capability, priority and related order. The fleet does not need SKU line contents. Eligibility includes load footprint, payload, station interface, permitted route, connectivity, health and energy. Route travel time is preferred over straight-line distance. Dispatch weights and fairness settings are editable.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
Vehicle allocation and dispatch
FMS selects from eligible vehicles, then commits the assignment only when required resources are available.
Decision
Initial policy
Request order
Mission priority, bounded priority aging, then FIFO for ties.
Vehicle eligibility
Compatible load and station, valid route, healthy, connected, idle and clear of recovery.
Energy eligibility
Enough for mission, travel to a compatible charger and configured reserve.
Vehicle selection
Lowest estimated permitted-route travel time to pickup among eligible vehicles.
Assignment and override
One active mission per vehicle. Operator selection still passes eligibility checks.
Reassignment
Before pickup only after old commands and claims are reconciled. After pickup requires load recovery.
No eligible vehicle: retain the request in the central queue and show the specific blocking reason.

<!-- Slide number: 28 -->
Transport mission lifecycle
The mission phase records progress. Its execution condition separately explains running, waiting, pause or recovery.



1
2
3
Queued / assigned
To pickup / picking up
To delivery / dropping off
Validate, reserve capacity and commit a compatible vehicle.
Travel to approach, obtain docking access, align and confirm the identified load is attached.
Carry under traffic grants. Dock and transfer the same load into its reserved slot.
Example: To delivery / Waiting / J3 occupied / CARTON_1001 attached to AMR_CT_01.
Completed = placement confirmed + interface fully cleared + resources reconciled. WMS releases the next leg.
28
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Primary mission phases: Queued, Assigned, To pickup, Picking up, To delivery, Dropping off, Completed. Terminal Cancelled and Failed require a reconciled outcome. Departure remains a substep before completion/vehicle reuse. WMS may receive DeliveryConfirmed after placement while vehicle departure is still active. The retail order has separate AutoStore-to-packing and packing-to-shipping requests.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Example execution condition: To delivery / Waiting / J3 occupied / CARTON_1001 attached to AMR_CT_01. Navigation arrival, docking and transfer remain distinct confirmations.
Approved content retained for implementation reference:
Transport mission lifecycle
Mission phase records progress. A separate execution condition explains waiting, pause or recovery.
1  Queued / Assigned
Validate, reserve capacity and commit a compatible vehicle.
2  To pickup
Travel to approach, obtain docking access and align.
3  Picking up
Confirm the identified load is attached to the vehicle.
6  Completed
Confirm placement, clear the station and reconcile resources.
5  Dropping off
Dock and transfer the same load to the reserved slot.
4  To delivery
Carry the confirmed load under traffic permissions.
Execution condition
Running, waiting, paused, recovering or operator action required. The mission retains its current phase.
Example
To delivery / Waiting / J3 occupied / CARTON_1001 attached to AMR_CT_01.
Navigation arrival, docking and load transfer are separate confirmations. WMS controls the next fulfillment leg.

<!-- Slide number: 29 -->
Traffic reservations: permission before entry
Illustrative conflict zone: one vehicle enters only after its route grant and downstream exit space are available.
Before pickup
AMR B waits
Reserve destination capacity and claim the vehicle / load for the mission.
No conflicting grant.
No entry without exit space.
Exclusive zone J3
During movement
Acquire pickup, traffic and delivery docking permissions as execution advances.

After transfer
Placement converts destination reservation to occupancy. Release traffic only after full clearance.
AMR A: grant confirmed
Stations owns slots. FMS owns traffic and docking grants. Complete resource lifecycle: slide 102.
29
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Phase 1 scope and behavior agreed in the AMR Navigation Sim project discussions. Functional baseline v1.0, frozen 8 November 2026.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.

<!-- Slide number: 30 -->
Docking: approach, align, transfer and clear
A position alone does not complete a handoff. The vehicle and station confirm each step separately.
Approach pose
Dock pose
1
2
3  Confirm transfer

Correct vehicle, load ID and slot. Docked, stopped, settled and authorized. Confirm attachment or placement once.

4  Depart and release
Reach departure pose. Confirm the full vehicle and load clear the interface before releasing the zone.
LoadPose
Vehicle reference frame
LoadMount
Low-speed alignment
Schematic positions only. Artist-authored markers and vehicle profiles define the actual geometry.
Bounded docking retries. Uncertain transfer requires reconciliation. Pose and confirmation contract: slide 103.
30
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Phase 1 scope and behavior agreed in the AMR Navigation Sim project discussions. Functional baseline v1.0, frozen 8 November 2026.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.

<!-- Slide number: 31 -->
Vehicle availability and charging
Battery consumption and charging follow simulation time. Pausing the simulation pauses both.
Available energy ≥ mission energy + travel to a compatible charger + reserve
Reserve + travel
1

Compatible charger. If occupied, wait at a reachable approved holding point.
Dock + confirm
2
Stations confirms active charging before the battery can increase.
Charge + depart
3
Reach configured target, undock and clear before availability returns.
Dispatchable
Healthy, connected, enabled, idle, compatible, clear of recovery / departure and energy-sufficient.
Settings: start charge, empty / loaded / idle use, handling energy, reserve, trigger, target and charge rate.
Queue by energy urgency and waiting time. Unexpected energy shortage triggers load-preserving recovery.
31
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Simulator owns battery state. FMS owns dispatch eligibility and charging decisions. Stations owns charger readiness, occupancy, queue and handshake. Vehicles owns travel, docking and departure. A percentage threshold alone is insufficient: energy estimate includes loaded travel, idle/wait, handling and travel to charger with reserve. No routine loaded charging or charging interruption for urgent work in initial scope. Numeric parameters remain commissioning assumptions. Communication watchdogs use a separate pause-aware policy.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Unavailable states: active mission, charger travel or queue, charging, departure, fault, disconnection or maintenance.
Approved content retained for implementation reference:
Vehicle availability and charging
Charging occurs between transport missions using a configurable battery model driven by simulation time.
Dispatch energy check
Available energy ≥ mission energy + travel to a compatible charger + reserve
Dispatchable
Healthy, connected, enabled, idle, clear of recovery and departure, compatible and energy-sufficient.
Charging sequence
Reserve a compatible charger, travel, dock, confirm charging, reach target, undock and clear.
When all chargers are occupied
Wait at a reachable approved holding point. Queue by energy urgency and waiting time.
Unavailable
Active mission, charger travel/queue, charging, departure, fault, disconnection or maintenance.
Battery settings
Starting charge, empty/loaded/idle consumption, handling energy, reserve, trigger, target and charge rate.
Fault behavior
No charging increase without active confirmation. Unexpected energy shortage triggers load-preserving recovery.
Pausing simulation pauses battery consumption and charging. Vehicle availability returns after charger clearance.

<!-- Slide number: 32 -->
Exceptions and recovery
Detect, contain, reconcile, recover and confirm. Unaffected vehicles continue where their routes remain valid.

| Exception | Initial response | Recovery boundary |
| --- | --- | --- |
| Blocked route / long wait | Hold at a valid point; consider a permitted alternate | No-progress and normal queue waiting are distinct |
| Deadlock | Hold conflicting movements and identify dependencies | Validated retreat only, otherwise operator action |
| Docking failure | Stop and check approach clearance | Bounded retry, then interface inspection |
| Transfer unresolved | Retain interface and load ownership | Verify source, attachment or destination before retry |
| Vehicle / feedback fault | Exclude dispatch and block uncertain occupancy | Reconcile fresh feedback and invalidate stale commands |
| Destination failure after pickup | Retain load; use reachable approved holding space | WMS authorizes return or alternate destination |

Fault or timeout never proves a zone is clear. Reassignment never moves a carried load to another vehicle.
32
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Mission keeps its phase and adds Waiting, Recovering or Operator action required. A command-validity watchdog belongs in the vehicle controller because a stop command cannot be assumed to arrive over a failed link. Block the last authorized movement area until location is reconciled. Automatic rescue/towing and arbitrary vehicle-to-vehicle transfers are excluded. No retry may duplicate a load or transfer.

<!-- Slide number: 33 -->
Cancellation, reload and restart
Cancellation completes after ownership is resolved. Resume starts from a consistent checkpoint in recovery hold.
Queued or before pickup
1  Hold and invalidate
Cancel uncommitted work. Reconcile vehicle commands and any maneuver before releasing claims.
Start in Recovery hold. Prevent old movement commands from restarting execution.
During transfer
2  Restore and compare
Resolve whether pickup or placement completed. A cancellation request does not undo a physical handoff.
Load a consistent checkpoint. Compare mission records with scene, attachment and station occupancy.
After pickup
3  Rebuild ownership
Keep load ownership. WMS authorizes return or another compatible destination.
Recreate valid reservations and isolate inconsistent resources. Require compatible map and profile versions.
After confirmed delivery
4  Enable deliberate resume
Preserve the completed delivery. Any return becomes a new transport request.
Resume only after checks pass. An unavailable checkpoint requires an explicit scenario reset.
Transport cancellation and customer-order cancellation are separate decisions. WMS retains fulfillment authority.
33
Warehouse Simulator   /   Fleet management   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Persist run, request, mission, command and transfer IDs; mission phase/condition; vehicle assignment; load ownership; reservations/occupancy; last confirmed transfers; map/layout/rule versions; coherent scene and battery state. Reject stale events from obsolete runs and command generations. Save FMS records and simulation checkpoint consistently. Without a compatible checkpoint, offer explicit new-run reset rather than automatic resume. Runtime waiting timers follow simulation time; communication-health checks are separate and pause-aware.

<!-- Slide number: 34 -->
warehouse.vehicles: motion and measured outcomes
Each vehicle executes authorized commands and confirms actual pose, motion and handling results.



2 forklift AGVs
2 carton AMRs
1 trolley-carrying AMR
Validated guided routes. Respect loaded turning, reverse and clearance limits.
Navigate permitted corridors. Obstacle avoidance respects traffic and one-way rules.
Carry on the platform. Use the correct loaded footprint and docking interface.
Readiness
One active controller
Simplified handling
Scene binding, controller, map / route revision, localization and load state.
FMS automation or authorized commissioning. Navigate, dock, depart, stop and handle.
Fork lift / lower or timed attachment. FMS grants access; Stations authorizes transfer.
Simulator maintains load representation. Navigation success is separate from confirmed transfer of the same load ID.
34
Warehouse Simulator   /   Vehicles   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Capability profiles include payload, size, turning/reverse limits, compatible loads and docking interfaces. Empty/loaded speed, footprint and clearance differ. Unknown load attachment blocks motion pending reconciliation. Detailed fork insertion, load sliding and deformation physics are excluded from the first phase.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
warehouse.vehicles: frozen scope
Execute authorized movement and report physical outcomes for the five-vehicle fleet.
2 forklift AGVs
Follow validated guided routes. Enforce loaded turning, reverse and clearance limits.
2 carton AMRs
Navigate within permitted corridors. Local obstacle avoidance respects traffic and one-way restrictions.
1 trolley-carrying AMR
Carry the trolley on the vehicle. Use the correct loaded footprint and docking interface.
Simplified handling
Fork lift/lower animation or timed platform attachment. Detailed contact mechanics are deferred.
Owns motion execution
Navigate, dock, depart, stop and handling actions. Confirm actual pose, motion and command outcome.
Readiness is explicit
Validate scene binding, controller, map/route revision, localization and load state before accepting movement.
One active controller
FMS automation or authorized commissioning control. No simultaneous command sources.
Respects other authorities
FMS grants route access; Stations authorizes transfer; Simulator maintains the load representation.
Navigation success does not prove load transfer. Each confirmed transfer preserves the same load ID.

<!-- Slide number: 35 -->
Vehicle command lifecycle
A mission contains several commands. Each vehicle executes only one movement command at a time.
Received
Accepted
Executing
Validate identity, readiness and authority.
Commit command ownership.
Report phase, pose and progress.
Rejected
Stopping → Held
Terminal outcome
Pre-execution refusal with a reason.
Stop confirmed; retain phase and progress.
Succeeded • Cancelled • Failed
Resume is conditional
Report the actual state
Held work resumes only with valid authority, route grants and readiness. Operator pause needs explicit resume.
A failed or cancelled command still reports pose, motion and load state for FMS reconciliation.
A stop request is not a stopped confirmation. Command completion does not make the vehicle dispatchable.
35
Warehouse Simulator   /   Vehicles   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  From Executing, a stop transitions through Stopping to Held only after motion-stop confirmation. Held retains command identity, phase and progress. Valid resume returns to execution; cancellation or a fault can lead to a terminal outcome. Failed is not a claim that the vehicle is stopped or its resources are clear. FMS determines mission completion and dispatchability independently. Local watchdog handles lost communication; detailed schemas and numerical timeouts remain technical design.

<!-- Slide number: 36 -->
Vehicle faults, recovery and commissioning
Stop safely, retain evidence and reconcile before resuming or assigning new work.
Obstacle and traffic waits
Commissioning controls
Wait with a clear reason. Resume only when clearance and permissions remain valid.
Select a vehicle, move to a test target, test docking and stop. Resolve FMS work before control handover.
Localization or displacement
Protected authority handover
Stop on position loss or unexpected relocation. Revalidate pose, route and load binding.
Exactly one controller at a time. FMS releases control only after active work and resources are reconciled.
Motion and controller faults
Reset coordination
Distinguish no progress, unexpected motion, collision and controller failure. Report actual state.
Simulator and Vehicles agree pose, controller state and load binding before the next run.
Connection loss or restart
Correlated command history
Use a local watchdog. Reconnect must not restart a stale command or release an occupied zone.
Vehicle, mission, command and session IDs; state, reason, timestamp and pose support investigation.
Duplicate command IDs return prior state. Reject conflicting commands and stale sessions; never execute twice.
36
Warehouse Simulator   /   Vehicles   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Keyboard/joystick commissioning is optional. Fault recovery may require explicit operator action. Uncertain occupancy is retained until observed clearance; timeout does not prove a zone is empty. Command retries use the same ID; session changes require state reconciliation. Do not imply production safety certification: this contract is for simulation.

<!-- Slide number: 37 -->
warehouse.stations: readiness, capacity and handshakes
Use the existing artist-authored access points. Coordinates are configured once in Simulator.
Own slots and reservations
FMS + vehicles
Track each load slot / charging bay, physical occupancy and reservation owner.
FMS grants traffic and docking access. Vehicles confirms docked, stopped and fully departed states.

Authorize operations
WMS
Check the correct vehicle, load and slot before transfer, processing or charger connection.
Owns inventory, fulfillment and alternate destinations. Stations cannot invent stock or reroute orders.
Emulate equipment
Simulator
Editable simulation-time delays and status transitions. Internal mechanics remain out of scope.
Uses existing IDs / Xforms. Spawns at approved sources and applies identified scene changes on confirmation.
One independently tracked slot
per load or charging vehicle
A docking pose cannot prove a transfer. Multi-position buffers use multiple independently tracked slots.
37
Warehouse Simulator   /   Stations   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  A shared physical dock can serve multiple logical slots; only one transfer at that dock unless independently operable interfaces are explicitly configured. FMS owns movement priorities and holding points. Stations starts with FIFO processing. Add decant/sort/secondary Stingray interfaces only where agreed vehicle journeys touch them; detailed mechanics remain excluded.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
warehouse.stations: frozen scope
Behavior at existing access points: readiness, capacity and confirmed operational handshakes.
Reuse spatial setup
Reference Simulator asset IDs and artist-authored access-point Xforms. Do not configure coordinates again.
Own slots and reservations
Track each load slot or charging bay, its occupancy and its reservation owner.
Authorize operations
Validate the correct vehicle, load and slot before a transfer, processing step or charger connection.
Emulate equipment behavior
Use editable simulation-time delays and status transitions. Internal equipment mechanics are out of scope.
FMS owns vehicle access
FMS grants traffic and docking-zone entry using station readiness and slot reservation as prerequisites.
WMS owns business meaning
WMS owns inventory, fulfillment and alternate destinations. Stations cannot invent stock or reroute orders.
Simulator owns scene changes
Spawn only at approved sources. Attach, place, update or remove the identified representation on confirmation.
Vehicles owns physical alignment
Report docked, stopped and fully departed conditions. A docking pose alone cannot prove a transfer.
One load or charging vehicle per slot. Multi-position buffers use multiple independently tracked slots.

<!-- Slide number: 38 -->
Station handshakes: receiving and collecting
Every transfer verifies identity and applies once. Station capacity and vehicle access remain separate.
RECEIVE A LOAD

1
2
3
Reserve + dock
Commit placement
Clear interface
Empty compatible slot. FMS grants approach; Vehicles confirms docking and stop.
Stations authorizes. Simulator confirms the same load in the slot. Reservation becomes occupancy.
Confirm full departure before FMS releases the docking zone.
COLLECT A LOAD

1
2
3
Reserve + approach
Commit attachment
Process without duplication
Identified ready load and slot. Grant access only to the expected vehicle with valid work.
Simulator confirms that same load attached. Mark source empty after confirmed transfer.
Packing keeps the carton if output is blocked. Secure output before handoff / appearance update.
Blocked output retains the current load and ownership. Uncertain transfers enter reconciliation.
38
Warehouse Simulator   /   Stations   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Pickup source occupancy is cleared only after confirmed attachment; the vehicle can still occupy the shared docking zone until departure. Receiving slot occupancy persists after vehicle departure. Packing uses emulated operation completion and an internal handoff only after output is secured; retain the carton ID and SKU contents through appearance changes. Wrong vehicle, wrong load or duplicate confirmation must not alter state.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
Pickup, delivery and processing handshakes
Every transfer checks identity and is applied once. Capacity and vehicle access remain separate.
1  Receive a load
Reserve an empty compatible slot. FMS grants approach access; Vehicles confirms correct docking and stop.
2  Commit placement
Stations authorizes placement; Simulator confirms the load in the slot. Convert reservation to occupancy.
3  Clear the interface
Confirm full vehicle/load departure before FMS releases the docking zone.
1  Collect a ready load
Reserve the identified load and slot. Grant access only to the expected vehicle with valid work.
2  Commit attachment
Simulator confirms attachment of that same load. Mark source empty once transfer is confirmed.
3  Process without duplication
Packing retains the carton if output is blocked. Secure output before internal handoff and open-to-closed update.
A blocked output retains the current load and ownership. An uncertain transfer enters reconciliation.

<!-- Slide number: 39 -->
Station exceptions, charging and operator controls
Keep physical occupancy and business state consistent through faults, reloads and dispatch.
Disable or fault
Operator visibility
Disable drains a valid authorized operation. A processing fault pauses its timer and retains elapsed time.
Readiness, slot/load, reservation owner, operation, timer, blocking reason and charger connection.
Reload and reconciliation
Validated controls
Restore ownership and timers, compare with scene state, and hold uncertain transfers before reuse.
Enable/disable; inject/clear fault; request reconciliation; simulate dispatch. Recheck readiness after fault clear.
Storage and shipping completion
Protected configuration edits
Storage acceptance needs stock/scene confirmation. Shipping holds until explicit simulated dispatch.
Changing capacity or bindings requires stopped, resolved affected work. Reload saved bindings without re-entry.
Charging handshake
Queues and alternate destinations
Reserve → dock → connect → charge → disconnect → depart. No connection means no battery increase.
FMS controls movement priorities and holding points. WMS approves any business destination change.
Dispatch may be manual or use an explicit configured delay. “Ready for dispatch” remains a separate status.
39
Warehouse Simulator   /   Stations   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Dispatch is an emulated external warehouse exit, not carrier or last-mile integration. Complete it only after the load and WMS inventory/order state reconcile, then free the slot. Faults during a transfer require actual attachment/placement reconciliation, never blind retry. Charging interruptions retain bay occupancy until connection and departure are resolved.

<!-- Slide number: 40 -->
Guided AGV motion with closed-loop wheel control
The simulated articulation follows a feasible path through physics. Ground-truth AGV pose is a Phase 1 simplification.
1  FMS permission
2  Path / speed profile
3  Tracking

Corridor, speed limit, stop boundary and direction.
Feasible curves and curvature, acceleration, braking and steering-rate limits.
Pure-pursuit-style tracking with simulated pose feedback and controlled stop.
6  Measured feedback
5  Physics execution
4  Wheel commands
Pose, velocity and boundary clearance feed the next step.
Articulation drives move joints / wheels. Load follows its declared attachment.
Ackermann / rear-steering mapping for the chosen forklift configuration.
Guided forklift AGV
AMRs use Nav2. The guided AGV
controller does not require Nav2.
Motion uses wheel and joint commands. No root teleportation. Actual loaded geometry constrains the route and controller.
40
Warehouse Simulator   /   Runtime design   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Phase 1 recommendation: guided forklift AGVs use our route tracking module with simulated ground-truth pose. Pure pursuit is a candidate path follower; tuning, direction changes and reverse operation require validation. Isaac Ackermann controller maps desired speed/steering to wheel commands, not route planning. Rear-steering assets require the correct inverted-steering configuration, e.g. invert_steering where supported. AMRs retain the proposed Nav2 navigation stack. Controller names/settings must be pinned to the selected Isaac Sim version.
Sources:
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/robot_simulation/mobile_robot_controllers.html
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
Guided AGV motion: smooth steering without Nav2
Follow a feasible route with closed-loop wheel control. Move the simulated articulation through physics.
1  FMS permission
Granted corridor, speed limit, stop boundary and travel direction.
2  Path + speed profile
Feasible curves; curvature, acceleration, braking and steering-rate limits.
3  Closed-loop tracking
Pure-pursuit-style tracking with simulated pose feedback and controlled stop.
4  Wheel commands
Ackermann / rear-steering mapping for the selected forklift configuration.
5  Physics execution
Articulation drives move joints and wheels; load follows the declared attachment.
6  Measured feedback
Pose, velocity and boundary clearance feed the next control step.
No root teleportation. Ground-truth AGV pose is an explicit first-phase simplification; AMRs use Nav2.

<!-- Slide number: 41 -->
Shared message identity and system ownership
One order trace links source release, transport, packing, cancellation and inventory reconciliation.

| Authority | Owned state / evidence | Key identifiers |
| --- | --- | --- |
| WMS | Order, SKU contents, allocation, return destination and inventory disposition. | order_id, load_id, cancellation_id |
| Stations | Readiness, slot reservation, processing, source release and transfer authorization. | station_id, access_point_id, slot_id |
| FMS | Mission assignment, permitted resources and controlled recovery routing. | mission_id, vehicle_id, resource_id |
| Vehicles | Measured movement, docking, stopped state and handling execution. | vehicle_id, command revision |
| Simulator | Scene binding, creation, attachment, placement and appearance. | load_id, instance_id, scene binding |
| Shared envelope | Version, run identity, trace, operation identity, simulation time and state revision. | message_id, operation_id, correlation_id |

An acknowledgment accepts work. Each stage advances only after its authoritative completion evidence.
41
Warehouse Simulator   /   Runtime design   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Proposed command/event envelope: schema_version, message_id, scenario_id, run_id, correlation_id, causation_id, operation_id, relevant entity IDs, sim_time, state_revision and result/reason. Retries retain operation_id while each emitted message can carry its own message_id. Reject stale runs, use state/command revisions to invalidate superseded work and record outcomes for idempotency. Acknowledgment means accepted, not completed. Transport implementation is still pending.
Sources:

<!-- Slide number: 42 -->
Retail runtime: checkout and source release
Example order: two units of SKU_001 and one unit of SKU_002 in CARTON_1001.

1  Storefront / WMS
Validate catalog, quantities and available stock.
One accepted order with an atomic stock reservation.
2  WMS
Save checkout result and durable preparation work together. Assign carton ID / contents.
Order survives retries and reload.
3  WMS / Stations
Request AutoStore preparation and run the configured simulation-time picking delay.
ORDER_1001
CARTON_1001
Preparation complete and an eligible output slot available.
4  Stations / Simulator
Reserve source capacity. Authorize one open carton at the saved LoadPose.
LoadSpawned confirms the load ID and scene binding.
5  WMS / FMS
Request AutoStore-to-packing movement. Reserve receiving space and assign a carton AMR.
Mission, vehicle and destination reservation confirmed.
Checkout acceptance queues work. It does not prove a carton exists or a vehicle has collected it.
42
Warehouse Simulator   /   Runtime design   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
The reference order fits one configured carton. Larger orders require the configured multi-carton plan and remain subject to whole-order cancellation. E-commerce submits SKU quantities, not stations, routes, vehicles or USD paths. WMS owns SKU allocation. Stations controls source capacity and preparation. Simulator performs scene creation only with authorization. All protocol names shown are proposed technical identifiers.
Sources:

Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
Retail reference journey: checkout and source release
Example: ORDER_1001 requests two units of SKU_001 and one unit of SKU_002 in CARTON_1001.
Step / owner
Action
Confirmation
1  E-commerce / WMS
Submit checkout. Validate the catalog, quantities and available stock.
One accepted order with an atomic stock reservation.
2  WMS
Save the checkout result and durable preparation work together. Assign the carton ID and contents.
Accepted order survives retries and reload.
3  WMS / Stations
Request preparation at AutoStore. Run the configured picking delay in simulation time.
Preparation complete and an eligible output slot available.
4  Stations / Simulator
Reserve source capacity and authorize one open-carton spawn at the saved LoadPose.
LoadSpawned confirms the ID and scene binding.
5  WMS / FMS
Request AutoStore-to-packing transport. Secure a receiving slot and assign an eligible carton AMR.
Mission, vehicle and destination reservation confirmed.
Acceptance of checkout queues work. It does not prove that a carton exists or a vehicle has collected it.

<!-- Slide number: 43 -->
Retail runtime: transport and fulfillment
Two independent AMR missions preserve the same carton identity through packing.

6  FMS / Vehicles
Navigate through granted resources and dock at AutoStore.
Docked and stopped within profile tolerances.
7  Stations / Simulator
Authorize pickup and attach CARTON_1001 to the AMR mount.
Attachment confirmed before loaded travel.
8  FMS / Vehicles /
Stations
Carry to packing, dock, place and depart.
ORDER_1001
CARTON_1001
Placement and full vehicle clearance confirmed separately.
9  Stations / WMS
Emulate packing, select closed appearance and secure output.
Same carton and contents ready at packing output.
10  WMS / FMS
Reserve shipping capacity. Either carton AMR may execute the second mission.
Carton placed at shipping and vehicle clear.
11  WMS / operator
Check all order loads are staged, then execute explicit dispatch.
ReadyForDispatch precedes confirmed Dispatched.
Eligible cancellation branches into the return journey before trolley loading or dispatch commits.
43
Warehouse Simulator   /   Runtime design   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Vehicles confirms docking/stopping. Stations authorizes transfer. Simulator confirms scene attachment or placement. FMS releases traffic allocations only after full vehicle/load clearance. Packing is emulated and changes open/closed appearance without changing load ID or contents. Internal input/output movement must secure output capacity. AMR is released during packing. Explicit simulated dispatch is a separate committed transaction, not last-mile delivery.
Sources:

Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
Retail reference journey: transport and fulfillment
Two independent AMR missions preserve the same carton identity through packing.
Step / owner
Execution
Completion evidence
6  FMS / Vehicles
Navigate through granted resources and dock at AutoStore.
Docked and stopped within the profile tolerance.
7  Stations / Simulator
Authorize pickup and attach CARTON_1001 to the AMR mount.
Attachment confirmed before loaded travel.
8  FMS / Vehicles / Stations
Carry to packing, dock, place and depart.
Placement and full vehicle clearance confirmed separately.
9  Stations / WMS
Emulate packing, select closed appearance and secure output.
Same carton and contents ready at packing output.
10  WMS / FMS
Reserve shipping capacity. Either carton AMR can execute the second transport mission.
Carton placed at shipping and vehicle clear.
11  WMS / operator
Check all order loads are staged, then execute explicit dispatch.
ReadyForDispatch precedes confirmed Dispatched.
Eligible cancellation branches into the return journey before trolley loading or dispatch commits.

<!-- Slide number: 44 -->
Asset preparation: five vehicles, clear owners
Reusable USD templates plus family profiles reduce repeated configuration.

| Asset family | Phase 1 baseline | Preparation and acceptance boundary |
| --- | --- | --- |
| Carton AMR | 2 × customized Nova Carter | Add a carton platform and load mount; preserve and validate drive and navigation sensors. |
| Trolley AMR | 1 × Idealworks iw.hub | Use an articulated variant; validate under-trolley fit and carrying interface. No towing. |
| Forklift AGV | 2 × NVIDIA library forklift | ForkliftC first candidate; ForkliftB alternative. Select the exact variant after functional tests. |
| Future sorter | Unbox Robotics • Phase 2 | Order-buffer cartons to designated trolleys. Model, asset and transfer mechanism still require validation. |

Artist / technical artist
Robotics developer
Simulator + scenario team
Geometry, pivots, markers and packaging.
Physics, articulation, sensors and controllers.
Helpers, bindings, routes and validation.
A visually complete asset is accepted only after its simulation and scenario checks pass.
44
Warehouse Simulator   /   Asset preparation   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Use separate project layers for customization. Library availability does not establish simulation readiness. Forklift source and exact variant are pinned after isolated steering, lifting and clearance tests. Phase 2 Unbox is outside the five-vehicle fleet.
Sources:
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/assets/usd_assets_robots_wheeled.html
https://unboxrobotics.com/solutions-unbox-sort

<!-- Slide number: 45 -->
Asset layers, configuration and runtime state
Artists author stable geometry and poses. Helpers generate reusable bindings; each extension owns its live state.
Source USD / geometry
Artist
Geometry, materials, textures, pivots, variants and dependencies.

Simulation layer
Robotics developer
USD / PhysX collision, rigid bodies, mass, joints, drives and sensors.
Warehouse binding layer
Simulator helper + artist
warehouse:* properties, relationships and marker Xforms.
Family / scenario profiles
Developer + scenario owner
Motion limits, footprints, compatibility, station timing and traffic policy.
Catalog / inventory CSV
WMS + scenario owner
SKU, pack type, quantities, inventory location and template selection.
One reusable robot asset
Runtime / checkpoint
Owning extension
Placed instances bind to profiles.
Live inventory stays in WMS.
Mission, reservations, occupancy, ownership and reconciliation.
Save reusable setup separately from transient loads. Reload restores bindings; New scenario starts explicitly.
45
Warehouse Simulator   /   Asset preparation   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Logical layer boundaries are the baseline; exact package filenames and runtime persistence implementation follow in interface design. Preserve upstream assets. Binding layers hold scene-instance IDs; reusable templates do not contain unique IDs. WMS inventory and current orders are not artist asset data.
Sources:

Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
Author once; separate geometry, bindings and state
The artist supplies stable geometry and poses. Scripts generate IDs, defaults and reusable bindings.
Layer / record
Owner
What belongs here
Source USD + geometry layer
Artist
Geometry, materials, textures, pivots, variant appearance and dependency references.
Simulation layer
Robotics developer
Standard USD / PhysX APIs: collision, rigid bodies, mass, joints, drives and sensors.
Warehouse binding layer
Simulator helper + artist
Project warehouse:* properties, relationships and placed marker Xforms.
Family / scenario profiles
Developer + scenario owner
Motion limits, footprints, load compatibility, station timing and traffic policy.
Catalog + inventory CSV
WMS / scenario owner
SKU, pack type, quantities, inventory location and template selection.
Runtime state + checkpoint
Owning extension
Mission, reservation, occupancy, load ownership and reconciliation state.
Save reusable setup separately from transient loads. Reload restores bindings; New scenario starts explicitly.

<!-- Slide number: 46 -->
Robot asset handover: geometry, frames and evidence
Illustrative carton AMR. The final customized Nova Carter asset must pass its own motion and load tests.
Asset identity
Load mount

assetTypeId and assetRevision identify the template. instanceId belongs to each placed robot.
A relationship targets the carrying-platform frame. Validate the actual loaded footprint.
Reference frame
Joints and sensors
One verified Xform defines forward, left and up for navigation and docking.
Bind real drive / steering joints and profile-required sensors. Check target types and missing requirements.
Acceptance evidence
Discover → drive → stop → carry → dock → transfer → reload
Field definitions and robot acceptance remain explicit in slides 111–113. No generic asset certificate substitutes for tests.
46
Warehouse Simulator   /   Asset preparation   /   Phase 1 baseline v1.0

### Notes:
Phase 1 scope and behavior agreed in the AMR Navigation Sim project discussions. Functional baseline v1.0, frozen 8 November 2026.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.

<!-- Slide number: 47 -->
Family-specific tests use the actual customized asset
A generic robot certificate cannot replace checks on our platform, load and station interfaces.
Nova Carter carton AMR
iw.hub trolley AMR
Forklift AGV
Platform and carton leave navigation sensors usable.

Recheck mass assumptions and empty / loaded footprints.

Test drive, turn, stop, dock, attach, carry, place and depart.

Two independently namespaced instances.
Articulated asset, with lift capability verified or simplified action declared.

Measure underside fit, overhang and support interface.

Test under-trolley approach, carrying, placement and full departure.
Record wheelbase, wheel radii, steering limits, fork spacing and travel.

Test forward / reverse turns and loaded fork-entry clearance.

Tune guided tracking and stop points on the selected asset variant.
Phase 1 permits declared simplified lift / attachment. Contact-accurate manipulation is a separate scope.
47
Warehouse Simulator   /   Asset preparation   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Pin Isaac Sim and asset versions in the commissioning record. Check sensor runtime cost on final hardware. Forklift reverse tracking and rear-steering convention require dedicated tests. Exact physical specifications are measured or sourced, not assumed.
Sources:
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/assets/usd_assets_robots_wheeled.html
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/robot_simulation/mobile_robot_controllers.html

<!-- Slide number: 48 -->
Shared point, multiple poses, one capacity decision
One access point can support different vehicles and headings without creating extra physical capacity.
PACK_01 • AP_PACK_IN • SLOT_PACK_IN
Same transform, several roles
Approach and departure may reference one Xform when position and orientation are genuinely identical.
LoadPose
Load and robot poses
remain distinct
Shared XY
Same position, different rotation
Create separate pose Xforms and bind each to its vehicle profile. Both still share SLOT_PACK_IN and the same exclusive zone.
Nova profile
heading 0°
Second compatible profile
heading 90°
Dock-pose record: vehicleProfileId + poseRole
Both are warehouse: token attributes.
Two poses ≠ two slots. Concurrent occupancy requires separate, physically validated capacity positions.
48
Warehouse Simulator   /   Asset preparation   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Dock pose records are Xform prims. Each has warehouse:vehicleProfileId token (required) and warehouse:poseRole token (required, e.g. dock). An access point warehouse:dockPoses relationship targets them. One marker can serve several roles if identical transforms truly apply; distinct rotations require separate Xforms even with equal translations. LoadPose is the target for load PlacementFrame, not robot referenceFrame. Illustration is schematic, not dimensional.
Sources:

<!-- Slide number: 49 -->
Automated setup: configure families, validate instances
The authoring helper inside warehouse.simulator reduces repeated configuration while keeping errors visible.
1
2
3
4
5
Choose template
Place and bind
Apply profile
Validate / publish
Save / reload / new
Robot, load, station or route class.
Adjust frames and select real joints / sensors.
Choose compatible motion, handling or station profile.
Review errors, test maneuvers and approve revision.
Save, reopen or create a new scenario.
Create schema fields and marker groups from family defaults.
Populate relationships, check target types and flag missing requirements.
Reuse family settings. Show overrides and missing thresholds.
Check IDs, graph, frames, dependencies, compatibility and release roles.
Restore bindings, isolate new state and prevent duplicate IDs.
Artists place geometry and markers once. Runtime stock and business orders continue to come from WMS.
49
Warehouse Simulator   /   Asset preparation   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
The helper creates project properties and marker groups using OpenUSD APIs, imports authored templates, assigns unique instance identifiers and links saved profiles. It must not infer unverified physical capabilities or silently fill required safety-related thresholds. Validation blocks publication of incomplete critical bindings. Structural edits during active missions are gated; changes require a new validated revision.
Sources:

Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Approved content retained for implementation reference:
Automated setup: configure the family, validate instances
The authoring helper is a development deliverable inside warehouse.simulator.
Step
User / artist action
Helper behavior
Choose template
Select robot, load, station or route class.
Create correct schema fields and marker groups with family defaults.
Place and bind
Adjust frames and choose actual joints / sensors.
Populate relationships; validate target types and detect missing requirements.
Apply profile
Select compatible motion / handling / station profile.
Reuse family configuration; show overrides and missing thresholds explicitly.
Validate + publish
Review errors, test maneuvers and approve revision.
Check IDs, graph, frames, dependencies, compatibility and source-release roles.
Save / reload / new
Save configuration; reopen or start a new scenario.
Restore bindings without manual setup; isolate new scenario and prevent duplicate IDs.
Artists place geometry and markers once. Runtime stock and business orders continue to come from WMS.

<!-- Slide number: 50 -->
Deployment: one simulation host, five extensions
Reference qualification target: Isaac Sim 6.1.0 on Ubuntu 24.04 with ROS 2 Jazzy. Lock exact builds before coding.
ROS 2 processes
ISAAC SIM PROCESS
3 × AMCL + Nav2
Same host / clock
Unique frames + namespaces
warehouse.simulator
Registry · contracts · scene · routes · persistence · UI
warehouse.wms
warehouse.fms
Inventory + orders
FastAPI / static site
Dispatch + traffic grants
Mission and recovery state
Customer browser
React static build
HTTP → embedded WMS API
No payment gateway
warehouse.vehicles
warehouse.stations
AGV controllers · ROS adapter
Motion evidence + actuator gate
Slots · readiness · transfers
Emulated equipment operations
Local files: USD + maps + profiles
Per-run SQLite + checkpoints
The storefront and ROS processes are included in scope; warehouse business logic remains in the five Kit extensions.
50
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Deployment design v1.0. Install Isaac Sim 6.1.0 with its bundled Kit, OpenUSD, PhysX and Python 3.12; do not upgrade those components independently. Qualification target is Ubuntu 24.04 + ROS 2 Jazzy. NVIDIA documents Windows multi-robot navigation limitations, so Windows 11/Pixi remains a development option that requires its own five-vehicle qualification. Fast DDS (rmw_fastrtps_cpp) is the reference profile. If retaining the existing Zenoh setup, validate compatible Isaac bridge libraries and all peers under a separate locked profile; do not mix unverified RMW settings. Three AMR Nav2/AMCL process groups run alongside Isaac Sim; forklift controllers stay in warehouse.vehicles. The browser loads a built React site served by the WMS extension. One embedded Uvicorn server, no reload, no multi-worker mode. Bind 127.0.0.1:8765 initially. Gate 0 records OS, GPU, VRAM, driver, Isaac build, ROS packages, RMW, Python wheels and asset hashes. This reference target is a proposed engineering baseline, not a claim that a specific user machine has passed.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/installation/install_ros.html
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/ros2_tutorials/robot_control/tutorial_ros2_multi_navigation.html

<!-- Slide number: 51 -->
Technology choices and their exact responsibilities
Use NVIDIA runtime APIs for simulation; small Python components implement the warehouse rules.

| Layer | Selected technology | Implementation responsibility |
| --- | --- | --- |
| Simulation + UI | Isaac Sim 6.1 / Kit / OpenUSD / PhysX | USD, sensors, articulations, simulation clock; omni.ui extension panels. |
| Domain + persistence | Python 3.12, Pydantic 2, SQLite | Typed contracts; owner state machines; durable inbox, outbox and ledger. |
| FMS + route geometry | NetworkX 3.x, Shapely 2.x | Graph search and polygon checks; custom traffic scheduler and recovery. |
| AMR navigation | ROS 2 Jazzy, Nav2, AMCL, Fast DDS | Smac State Lattice + Regulated Pure Pursuit; three isolated robot namespaces. |
| Stations + guided AGVs | Python Enum / heapq; Isaac controllers | Station state machines and sim-time timers; closed-loop wheel control. |
| Customer experience | FastAPI, Uvicorn; React / TypeScript / Vite | API inside WMS; compiled static site, simulated checkout and order status. |

Pin package versions and wheel hashes against the bundled Python ABI at Gate 0. No independent Kit/OpenUSD upgrades.
51
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Library roles are deliberately narrow. NetworkX is open source under BSD-3-Clause; it supplies graph algorithms, not a fleet scheduler. Use dijkstra_path on the compiled nonnegative-cost lane-state graph and strongly_connected_components for wait-for diagnosis. Shapely checks 2D swept geometry; it is not a full 3D clearance engine. Pydantic provides shared validation and JSON Schema generation; packaged wheels must be tested in Kit Python. Stations use explicit domain transitions with a heapq deadline queue driven by simulation time, not a separate process simulator. Forklift path tracking is project code feeding a qualified NVIDIA controller adapter. React is a build-time client choice; no external Node backend is required. Testing: pytest for pure logic, Kit extension tests for stage mutation, ROS launch tests for bridge/navigation, Playwright for customer flows. No Kafka, Redis or Kubernetes is needed for the five-vehicle local deployment. Exact patch versions are locked after the compatibility smoke test, not guessed in the design.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://github.com/networkx/networkx
https://shapely.readthedocs.io/en/stable/manual.html
https://fastapi.tiangolo.com/deployment/manually/
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/installation/install_ros.html

<!-- Slide number: 52 -->
Five extension packages, without circular dependencies
Shared contracts and infrastructure live in warehouse.simulator. Providers register implementations at startup.
warehouse.simulator
contracts / services / scene / routes / persistence / ui
Versioned protocols and provider registry
warehouse.wms
warehouse.fms
warehouse.vehicles
warehouse.stations
domain / api / workflows
dispatch / router / scheduler
controllers / ros2 / docking
profiles / slots / operations
Application + launch
External runtime + client
Reproducible inputs
apps/warehouse.kit
Enables packages; readiness barrier
ros2_ws/warehouse_nav_bringup
web/storefront
scenarios/ · tests/ · locks/
USD, graph, CSV and profile hashes
The app manifest enables five extensions. Simulator UI queries provider interfaces; it does not import their implementations.
52
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Repository contract: apps/warehouse.kit (or equivalent validated launch profile); exts/warehouse.simulator/{contracts,services,scene,routes,persistence,ui}; exts/warehouse.wms/{domain,api,inventory,workflows}; exts/warehouse.fms/{dispatch,router,scheduler,recovery}; exts/warehouse.vehicles/{controllers,ros2,docking}; exts/warehouse.stations/{profiles,slots,operations}; ros2_ws/src/warehouse_nav_bringup; web/storefront; scenarios; tests; locks. Four provider extensions depend on simulator contracts. Simulator owns a service registry and lifecycle barrier, not provider domain rules. startup: load contracts/storage, register providers, validate all required service IDs/schema versions, then enable Run. shutdown: reject new work, stop motion, drain durable queues, unregister subscriptions/providers. Callback handles and tasks are owned per extension and disposed on unload. No sixth shared extension and no integration extension in Phase 1. Future OEM adapters implement the same protocols when separately scoped.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 53 -->
Thread boundaries protect the stage and the control loop
HTTP, ROS and storage work through bounded queues; only the Kit owner thread changes the USD scene.
HTTP + ROS callbacks
Kit update owner
Storage worker
Deserialize → validate → queue
No USD object access
Domain transitions + scene effects
Immutable snapshots for readers
One SQLite writer
Persist result → completion queue
Physics callback
Apply current wheel / steering targets.
Check stopping envelope and grant validity.
Simulation clock
Monotonic wall clock
Station timers, battery model,
mission deadlines. Freeze on pause.
API / ROS watchdogs latch a hold.
Timeout ≠ physical clearance.
No blocking network or database calls in the physics callback.
Simulation time drives operational timers. Wall time detects stale connections; it never releases an occupied resource.
53
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Execution contract. Kit update: drain bounded immutable command/event queues, run domain state transitions, apply completed durable effects and update UI. Kit physics callback: read latest grant/control target and apply joint commands at physics step. Neither path waits synchronously for HTTP, a ROS action or SQLite. HTTP server thread and ROS executor thread validate/deserialize then submit commands; they must not read/write stage objects. A single storage worker owns the SQLite write connection; completion futures enqueue a result for Kit. Snapshots used by readers are immutable and revisioned. Planning heavy work uses a frozen graph snapshot off the hot path; returned route revision and run epoch must still match. Backpressure returns BUSY/503 or defers noncritical telemetry; never drop an inventory transition. Proposed rates: physics 60 Hz, FMS tick 10 Hz plus events, UI 5 Hz. Simulation clock drives station processing, mission deadlines and battery integration. Pause freezes these timers and requests zero motion; real-time transport watchdogs can latch a hold while paused. On resume, clear stale velocity commands and require current-epoch readiness. No timing target has yet been measured.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://docs.omniverse.nvidia.com/kit/docs/omni.usd/1.13.61/index.html

<!-- Slide number: 54 -->
Simulator: OpenUSD APIs and saved configuration
The artist layer defines stable geometry and bindings. Runtime state is generated in a separate layer.

| Operation | API / data choice | Ownership and acceptance |
| --- | --- | --- |
| Discover + bind | Usd.Stage.Traverse; Prim attributes / relationships | Stable IDs, class, capabilities and marker links resolve once; duplicates fail validation. |
| Spawn / reuse a load | Usd.Stage.DefinePrim; Usd.References | Reference the chosen template under /World/Runtime/Loads; operation ID prevents duplicates. |
| Pose + bounds | UsdGeom.Xformable / XformCache / BBoxCache; Gf | Resolve named frames; invalidate transform cache after edits. Bounds are only a first check. |
| Guides + physics | UsdGeom.BasisCurves / Mesh / Imageable; UsdPhysics | Guide purpose for route overlays; collisions and body APIs only where required. |
| Save / new configuration | Sdf.Layer; Usd.EditContext / EditTarget | Artist + binding layers persist. New scenario copies configuration, not active transactions. |
| Runtime and inventory | runtime.usda + per-run SQLite + manifest | USD stores scene identity; WMS ledger is authoritative for quantities and order ownership. |

Load a saved scenario on reload. Import inventory only for an explicitly created or reset scenario.
54
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Scene APIs: Stage.GetPrimAtPath, Traverse, DefinePrim, RemovePrim only after lifecycle authorization; Prim.CreateAttribute with namespaced warehouse:* properties; CreateRelationship for bound access-point, LoadPose, DockPose, ApproachPose, DeparturePose and LoadMount targets; Usd.References for load and vehicle templates; UsdGeom.Xformable/XformCommonAPI for transforms; XformCache for world poses and BBoxCache for conservative bounds; UsdGeom.Imageable.SetPurpose(guide) for authoring overlays. Cache invalidation is explicit after transform/layer changes. Use Sdf.Layer.CreateNew/Export/Save and Usd.EditContext to keep authoring and runtime edits separate. Scenario JSON records schema version, root/binding layer URIs, route/profile/config revisions, inventory/catalog input hashes and asset URI mappings. Coordinates come from USD markers, not duplicate CSV coordinates. Each movable object has a stable load_id or vehicle_id and a template_id; runtime tags include run_id and operation_id. Shared physical slots may expose several poses without increasing capacity. Transform convention: meters, Z-up, X-forward, Y-left. Explicitly convert ROS xyzw quaternions to Gf real-plus-imaginary representation. Placement aligns the template PlacementFrame to LoadPose; carried alignment uses AttachmentFrame to LoadMount. Validate frame transforms with a known offset/rotation fixture.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://openusd.org/release/api/class_usd_geom_xform_cache.html
https://openusd.org/release/api/class_usd_edit_context.html
https://openusd.org/release/api/class_usd_references.html

<!-- Slide number: 55 -->
Compile artist-authored route guides into executable lanes
The occupancy map proposes free space. The route compiler checks direction, clearance and vehicle feasibility.
1 · Author
2 · Validate
3 · Compile
4 · Activate
Nodes, directed edges
Access-pose links
Vehicle/load profiles
Occupancy + colliders
Swept loaded envelope
Turns, gears, clearance
Lane-state DiGraph
Legal turn transitions
Conflict resources
Versioned graph.json
Stop affected traffic
Swap only when clear
Guide visualization
Runtime routing
One-way: green →     Two-way: blue ← →
Controlled resource: amber
Generated overlays stay non-colliding.
Dijkstra cost = travel time + turn cost + congestion
Profile + map revision bound to every route
Route intent never grants access to a conflict zone.
Create, modify and delete routes in Simulator setup. FMS consumes only a validated, versioned compiled graph.
55
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Route pipeline: operator authors stable route-node and edge IDs in the binding layer, links stop/approach/dock markers, sets direction, allowed vehicle/load profiles, speed and resource IDs. Geometry is not itself the traffic policy. Generate green one-way, blue two-way and amber controlled-zone guide overlays as non-colliding purpose=guide geometry. Two-way geometry yields two directed lanes with explicit shared conflict resources where needed. The occupancy map proposes traversable space; collision geometry, loaded swept polygons, height envelope and turning/gear constraints must pass. Use Shapely for 2D corridor/polygon checks plus scene/PhysX or offline 3D clearance validation; BBoxCache alone is insufficient. Compile a NetworkX DiGraph whose states identify (edge_id, direction, gear) and whose transitions permit only validated turns. This preserves parallel lane identity and turn constraints. Attach virtual source/goal states at accepted access poses. Export graph.json with schema_version, map_revision, profile_hashes, geometry_hash, node/edge/resource records; do not serialize unsafe Python pickle. Structural changes activate only after affected vehicles stop and affected resources clear. Active missions keep their compiled revision until safely migrated. UI preview is allowed while a runtime revision remains active.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://github.com/networkx/networkx
https://shapely.readthedocs.io/en/stable/manual.html

<!-- Slide number: 56 -->
FMS: route intent is separate from permission to move
NetworkX finds a route. A single scheduler grants exclusive resources before a vehicle enters them.
1 · Select
2 · Prepare
3 · Claim route
4 · Grant atomically
Capability + battery
Priority / aging / FIFO
Lowest eligible pickup ETA
Reserve source + destination
Claim one vehicle
Persist the mission
Versioned lane sequence
Resources + holding points
Intent, not occupancy
Crossing + narrow segment
Plus clear exit space
All required resources or none
Normal progress
Conflict / no progress
Grant → enter → observe full footprint exit → free
Next segment waits at a validated holding point.
Wait-for graph + cycle check → stop and diagnose
Validated reroute / retreat, otherwise operator hold.
Occupied zones stay owned until the full vehicle/load footprint clears. Expiry or a missing heartbeat never proves clearance.
56
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Dispatch algorithm: filter by capability, load/weight, availability, battery reserve and route feasibility; queue priority with bounded aging and FIFO; choose lowest permitted estimated pickup ETA, tie by vehicle_id. Reserve pickup and destination capacity via Stations before pickup. Mission preparation is a saga: reserve slots, persist vehicle claim, then activate; release only unused/unoccupied reservations on failed preparation. One active mission per vehicle. Search dijkstra_path on a frozen nonnegative cost snapshot: travel time + turn penalty + estimated congestion; cache by profile and map revision. Route claim is intent, following openTCS claim/allocate/free concepts. Scheduler is project code: one serialized owner atomically grants the full required set (conflict zone, narrow segment, exit holding space) or grants none. No partial acquisition while inside a critical crossing. Current occupied resources remain in the claim. Check downstream space and whether tentative grants create cyclic waits. Maintain vehicle/resource wait-for graph; strongly connected components and a no-progress deadline trigger hold/diagnosis. Resolve through an already validated alternate route or explicitly supported retreat after stop and clearance; otherwise operator intervention. Do not claim openTCS lacks deadlock handling: its scheduler contract explicitly addresses collision/deadlock avoidance. Nav2 may replan only within the approved corridor; Vehicles enforces grant boundaries and stopping distance. Release after confirmed swept-footprint exit, not goal success alone.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://github.com/networkx/networkx
https://opentcs.org/docs/7/api-base/org/opentcs/components/kernel/Scheduler.html

<!-- Slide number: 57 -->
AMR navigation: three isolated stacks, one warehouse map
Nav2 controls local motion inside the corridor granted by FMS. Vehicles remains the actuator gate.

| Concern | Concrete configuration | Verification |
| --- | --- | --- |
| Namespaces + frames | /amr_ct_01, /amr_ct_02, /amr_tr_01 Unique odom/base/sensor frame IDs; shared map and /clock | Namespace alone does not prefix TF. Confirm each transform tree. |
| Localization + sensors | AMCL: map → odom; Isaac odometry: odom → base /scan, /odom, /tf; use_sim_time=true | Sensor QoS and timestamps match the bridge; stale data causes a stop. |
| Plan + control | SmacPlannerLattice + Regulated Pure Pursuit Versioned lattice for each drive / loaded-footprint profile | Update loaded footprint before departure; test narrow turns and reversing policy. |
| Corridor + safety stop | Static / obstacle / inflation layers; keepout filters Vehicles checks grants and braking envelope each control tick | Nav2 avoidance cannot enter an ungranted lane. Collision Monitor is an extra stop layer. |
| Action + docking handoff | NavigateToPose to a safe approach / holding pose Confirmed stop → local docking controller → transfer | One controller owns actuation. Goal success alone does not confirm a dock. |

Lock Jazzy plugin parameters and cmd_vel message type to the bridge profile; do not copy parameters from rolling documentation.
57
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Three robot namespace groups have independent AMCL and Nav2 lifecycles. Example /amr_ct_01/odom and amr_ct_01/base_link; map is common. AMCL publishes map→robot odom; Isaac publishes odom→base; static sensor transforms complete the tree. Proposed lidar 10 Hz, odometry/TF 30 Hz, controller 20 Hz. SensorData best-effort QoS for scans when bridge publisher matches; command/action reliability and time stamps are explicit. Use standard NavigateToPose action via a Vehicles-owned ROS executor and action adapter; no custom ROS message build is required initially. Match Twist or TwistStamped to Jazzy stack and bridge configuration, rather than assuming either. Smac State Lattice supports non-circular footprints and model-specific motion primitives. Use a validated differential-drive lattice for Nova Carter/iw.hub variants; do not assume original asset dimensions after customization. RPP tracks the planned path and regulates velocity; it does not itself choose an obstacle bypass. Replan within granted space or stop/request another grant. Static keepout masks mirror FMS corridors in global and local costmaps; Vehicles additionally verifies geometric stopping envelope before executing velocity commands. Nav2 plugin availability and dynamic mask update cost are Gate 0/vertical-slice checks. Collision Monitor is CPU collision supervision, not a certified safety function. Docking begins only after Nav2 action cancellation/completion and zero-motion confirmation.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/ros2_tutorials/robot_control/tutorial_ros2_multi_navigation.html
https://api.nav2.org/nav2-jazzy/html/md_nav2_smac_planner_README.html
https://api.nav2.org/nav2-jazzy/html/md_nav2_regulated_pure_pursuit_controller_README.html

<!-- Slide number: 58 -->
Guided forklifts move through steering and wheel commands
A validated path supplies curvature and speed. Closed-loop control uses the actual simulated articulation pose.
1 · Feasible path
2 · Track pose
3 · Actuate
4 · Confirm dock
Curvature-continuous route
Gear-change / stop points
Loaded envelope checked
Pure pursuit + speed profile
Steering / acceleration limits
Actual PhysX pose feedback
Qualified controller adapter
Steer / drive joint targets
Mapped joint signs and units
Low-speed final approach
Pose + velocity dwell
Station authorization
Asset-specific model
Docking and carry
Front/rear steering, wheelbase, wheel radius,
turning limits and actual articulation DOFs.
Validate the adapter for each forklift asset.
ApproachPose → DockPose → LoadMount / LoadPose
One controller owns motion during the handoff.
Same load ID before and after transfer.
No root-transform animation for vehicle travel. Use joint targets and physics; carry mechanics stay simplified in Phase 1.
58
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Vehicle profile records steering geometry (front/rear/other), wheelbase, wheel radius, track, steer/drive joint names and signs, steering angle/rate, acceleration/deceleration, jerk policy, forward/reverse speeds and loaded footprint. A model must pass joint mapping and kinematic tests before joining the fleet. Route centerline is converted into a curvature-continuous feasible path, with stop/gear-change points and a constrained speed profile; invalid curvature is rejected at route validation, not hidden by smoothing. Runtime pure-pursuit tracker produces steering/velocity demands from actual PhysX pose; tuning includes speed-dependent lookahead and curvature-limited speed. Use the Isaac Sim 6.1 experimental wheeled_robots AckermannController adapter only if the asset matches its model. invert_steering supports the documented rear-steering case; unsupported forklift geometry requires an explicit tested adapter. Map returned wheel positions/velocities to the articulation, with sign validation. Ground-truth pose is acceptable for guided AGVs in this phase; perception-based localization is not implied. Dock controller follows ApproachPose→DockPose at limited speed, using loaded envelope, pose/velocity dwell, and reverse restrictions. AMRs use the same final docking evidence contract but their own drive adapter. Stop and hold on stale command, off-path deviation, unsafe grant boundary or control error.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://docs.isaacsim.omniverse.nvidia.com/6.1.0/py/source/extensions/isaacsim.robot.experimental.wheeled_robots/docs/index.html

<!-- Slide number: 59 -->
Stations authorize operations; poses only locate them
A small state machine controls slot capacity, readiness, transfer ownership and simulated processing time.
1 · Reserve
2 · Prepare
3 · Authorize
4 · Confirm
Claim physical slot
Validate load compatibility
Keep occupancy separate
Source ready / output ready
Sim-time operation timer
WMS release permission
Stopped + dock evidence
Both owners and slots valid
Persist transfer intent
Simulator effect verified
Commit slot / owner change
Emit acceptance evidence
State machines
Implementation
Slot: Available / Reserved / Occupied / Blocked
Operation: Idle → Prepared → Authorized → EffectPending
Then Completed, or RecoveryRequired.
Enum transitions + invariant checks
heapq timers on simulation time
No external PLC or process engine
One physical slot can have several docking poses. Capacity, occupancy and reservation ownership remain a single record.
59
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Stations implement explicit state transitions and invariants rather than a generic factory-process simulation library. Slot states: Available, Reserved, Occupied, Blocked; reservation is a separate durable record from occupancy, with allowed load/profile and owner. Operation states: Idle, Prepared, Authorized, EffectPending, Completed, RecoveryRequired. PrepareOutput requests a source release only after WMS inventory permission. Transfer preconditions: valid run epoch, mission and transfer ID, compatible load, owned source/destination slots, dock pose and stopped dwell evidence, source ready/destination capacity, WMS order gate where required. Station persists authorization before commanding Simulator. Simulator performs spawn/attach/place once and returns object/owner/pose evidence. Stations commit slot occupancy change and emit a confirmed event. WMS consumes InventoryAccepted only at the destination business acceptance boundary. Completed processing is an emulated timer/appearance state change using the same load identity. A charging station grants charger occupancy and ReadyToCharge; Vehicles integrates the configured battery model only while stopped/docked/authorized. Stop charging before departure. Sim-time deadlines freeze on pause; errors remain latched until verified recovery. No physical slot release from a heartbeat timeout. PackML can inform terminology, but no PackML engine or external PLC is required.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 60 -->
One message envelope makes retries safe and traceable
Internal commands are typed Python objects. The same schema generates JSON validation for the storefront API.
Identity and scope
Preconditions and payload
schema_version · message_id · operation_id
correlation_id · causation_id
run_id · epoch · sender · target
entity_id · expected_revision
sim_time_s · issued_at_utc
payload · payload_hash

| Phase | Meaning | Retry / evidence |
| --- | --- | --- |
| Accepted | Durably queued; execution may still fail. | Same operation ID + same payload returns stored status. |
| Terminal | Succeeded / Rejected / Failed / Cancelled. | Reason code, observed revision and completion evidence. |
| Unknown physical result | RecoveryRequired; retain ownership and hold. | Query scene / controller before retry or compensation. |

Delivery is at least once. Idempotent operations and reconciliation prevent duplicate effects; physical actions are not “exactly once”.
60
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Envelope schema v1: schema_version:int; message_id:UUID; operation_id:UUID; correlation_id:UUID; causation_id:UUID|null; run_id:UUID; epoch:uint; sender:str; target:str; entity_id:str; expected_revision:uint|null; sim_time_s:float; issued_at_utc:RFC3339; payload:typed discriminated union; payload_hash:SHA256 of canonical payload. Retry retains operation_id and payload; a new delivery may get a new message_id. Inbox uniqueness is (run_id,operation_id,consumer); mismatched payload_hash returns IDEMPOTENCY_CONFLICT. Consumer validates schema, epoch, entity revision and route revision before state transition. Persist the terminal result so duplicate delivery returns the same result, not a new side effect. ACK_ACCEPTED means durable queued acceptance only. Terminal result enum: SUCCEEDED, REJECTED, FAILED, CANCELLED; fields reason_code, retryable, observed_revision, evidence and completed_at_sim_s. Ambiguous physical state is RECOVERY_REQUIRED with a latched hold, not success or blind rollback. Events carry event_id, operation_id, aggregate_id, aggregate_revision and producer_seq; consumers detect gaps and reconcile via a revisioned snapshot. Owner writes its own domain state; others request a transition. Cross-owner operations are sagas with explicit pending and compensation states.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 61 -->
Transport and motion interfaces
Command payloads are explicit; observations are evidence, and each domain retains its own state authority.

| Caller → owner | Command / required payload | Success event / rejection |
| --- | --- | --- |
| WMS → FMS | SubmitTransport: mission_id, load_id, source_slot, destination_slot, profile_id, priority | MissionAccepted / Queued; unsupported profile or invalid route → Rejected. |
| WMS → FMS | RequestCancel / Redirect: mission_id, order_revision, recovery_destination | CancelAcknowledged or RedirectAccepted; physical recovery remains asynchronous. |
| FMS → Vehicles | Navigate: vehicle_id, motion_id, target_pose_id, route_revision, corridor / grant_ids | MotionAccepted → ApproachReached; STALE_GRANT, BLOCKED or DEVIATION. |
| FMS → Vehicles | Dock / Depart: motion_id, pose_id, slot_id, grant_ids, tolerance_profile | Docked / InterfaceCleared with measured pose, velocity, load and grant evidence. |
| FMS / lifecycle → Vehicles | Stop: vehicle_id, reason, hold_mode; QueryStatus | Stopped with measured velocity; timeout → RecoveryRequired and retained occupancy. |

MissionCompleted requires confirmed delivery and interface clearance. WMS alone decides fulfillment and inventory acceptance.
61
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Protocol TransportService.submit_transport(command)->CommandAck; request_cancel, redirect, query_mission. MotionService.navigate, dock, depart, stop, query_vehicle. Commands return a durable ack; completion arrives as a correlated event. Temporary vehicle/capacity unavailability stays queued with a reason; an unsupported profile or structurally invalid route is rejected. A temporarily blocked route is held/replanned, not silently treated as a permanent invalid mission. All carry the shared envelope. A transport mission explicitly names immutable load_id and source/destination slot IDs, a compatibility profile, optional not_before_sim_s and requested priority; WMS cannot send direct wheel commands. FMS selects the vehicle, validates route revision and grants, then issues motion segments. Navigate includes safe stopping/holding end pose and an allowed corridor polygon or versioned corridor reference; no unconstrained global goal is sent. Docked evidence includes pose_error_xy_m, pose_error_yaw_rad, linear_speed_mps, angular_speed_radps, within_tolerance_since_sim_s, dock_pose_revision and active_load_id. InterfaceCleared includes last occupied resources and full footprint clearance evidence. Stop acceptance is not Stopped confirmation. Error codes are machine-readable with human detail separate. Route/grant changes invalidate dependent commands. Out-of-order motion results with old epoch or motion_id are ignored and logged. FMS delivery confirmation cannot itself credit WMS stock or mark a customer order dispatched.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 62 -->
Station and scene interfaces
Station authorization precedes scene mutation; each operation carries stable IDs and a revision precondition.

| Caller → owner | Command / required payload | Confirmation and invariant |
| --- | --- | --- |
| FMS → Stations | ReserveSlots: reservation_id, slot_ids, mission_id, load_profile, expected_revisions | All requested slots reserved or none; an occupied slot is never freed by expiry. |
| WMS → Stations | PrepareOutput: release_id, source_slot, load_id, template_id, contents_ref | SourceReady after one authorized load is visible; retries reuse the same load_id. |
| FMS → Stations | AuthorizeTransfer: transfer_id, load_id, from_owner, to_owner, dock_evidence | TransferAuthorized only after slot, pose, readiness and ownership checks. |
| Stations → Simulator | SpawnLoad / AttachLoad / PlaceLoad: operation_id, load_id, template / frame refs | Verified prim, owner and transform; destination receives the same transported object. |
| Stations → WMS | CommitTrolley / Dispatch / InventoryAccept: order or transfer ID, evidence, revision | Serialized business acceptance; cancelled or stale requests are rejected. |

A scene effect that cannot be proven complete enters RecoveryRequired. Never recreate a transported carton at the destination.
62
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
StationService.reserve_slots supports a defined resource set and idempotency key; validate all revisions before atomic station reservation transaction. Reservation expiration can clear only unoccupied, unused preparation after coordinated cancellation; it cannot clear occupancy. PrepareOutput is legal only for the configured source interfaces such as INBOUND_OUT, ASRS_OUT, AUTOSTORE_OUT and only after WMS stock allocation. TransferAuthorization records expected source owner, destination owner, load_id and docking evidence. SceneService executes on Kit thread and exposes query_load(load_id) for reconciliation. Spawn uses template PlacementFrame aligned to LoadPose. Attach aligns AttachmentFrame to vehicle LoadMount with a documented carry offset; Place restores station world placement. Carry mode is a simplified kinematic attachment/follow mechanism with consistent collision and loaded-footprint profile, not a detailed fork/contact simulation. Store operation tags in the runtime layer. Attach/place completion means the expected object exists with verified owner and pose; a function return alone is insufficient. Appearance changes for packing use a variant/template representation while preserving logical load_id. CommitTrolley is the phase-1 prepared-trolley emulator business event, not new Unbox robot functionality. InventoryAccept and Dispatch are WMS-owned serialized operations.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 63 -->
The storefront API is small and transactional
The WMS extension serves the static customer site and local /api/v1 endpoints. Payments are simulated.

| Endpoint | Request / response | Behavior |
| --- | --- | --- |
| GET /session, /catalog, /availability | Run ID, catalogue revision and available sellable quantities | Read-only snapshots; no inventory mutation from browsing. |
| POST /checkouts | checkout_id, run_id, catalog_revision, order_type, lines | 201 only after order + allocation commit; a retry returns the stored result. |
| GET /checkouts/{id} GET /orders/{id} | Include run_id; return current order and fulfillment state | Use after a timeout before retrying; poll every 0.5–1 s in the demo. |
| POST /orders/{id}/cancel | cancellation_id, run_id, expected_order_revision | 202 means request accepted, not return completed. Whole-order cancellation only. |
| GET /cancellations/{id} | Accepted / Returning / Completed / Rejected + reason | Expose trolley/dispatch cutoff and recovery status without a false success. |
| Errors + limits | 409 conflict; 422 invalid input; 429 busy; 503 unavailable | Stable reason_code; bounded request queues; no operator reset controls in the customer API. |

Default bind is localhost. Any remote/shared deployment needs an explicit authentication and network profile before exposure.
63
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
POST /checkouts validates schema, active run state, catalogue revision, quantities, UOM and sellable availability in one owner transaction. Use stable checkout_id as idempotency key with payload hash. The same key and payload returns its stored HTTP status/body; same key with changed payload yields 409 IDEMPOTENCY_CONFLICT. Atomic SQL update prevents overselling. A business rejection is durable for that request; a changed order needs a new checkout_id. Error codes include STOCK_SHORT, STALE_CATALOG, STALE_RUN, ORDER_REVISION_CONFLICT, CANCELLATION_CUTOFF, IDEMPOTENCY_CONFLICT, RECOVERY_HOLD. HTTP acceptance waits for the storage commit result asynchronously; it does not mutate USD. If the response times out, client first queries the stable checkout/cancellation ID because commit may have succeeded. A 503 before durable acceptance can be retried using the same key. All IDs are scoped to run_id. Same-origin static hosting avoids permissive CORS; limit body size, SKU count and integer quantities; validate strings; keep operator API off the public surface. Node/Vite is only needed for development/build. In a local demonstration there are no real payments, credentials or customer PII requirements. Production auth/payment/security is not implied.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://fastapi.tiangolo.com/deployment/manually/

<!-- Slide number: 64 -->
A concrete retail checkout and cancellation exchange
The identifiers connect browser retries, WMS decisions, FMS missions and the returned carton.
POST /api/v1/checkouts
POST /api/v1/orders/ORD-1001/cancel
{
  "schema_version": 1,
  "run_id": "RUN-001",
  "checkout_id": "CHK-1001",
  "catalog_revision": 3,
  "order_type": "RETAIL",
  "lines": [
    { "sku_id": "SKU-001", "quantity": 2, "uom": "EA" }
  ]
}
{
  "schema_version": 1,
  "run_id": "RUN-001",
  "cancellation_id": "CAN-1001",
  "expected_order_revision": 4
}
202 → ACCEPTED · revision 5
Order: CANCEL_PENDING_RETURN
409 CANCELLATION_CUTOFF if any carton
is already trolley-committed or dispatched.
201 → ORD-1001 · ALLOCATED · revision 1
“Accepted” starts a durable workflow. The UI keeps showing Returning until the original carton reaches its accepted recovery outcome.
64
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Illustrative exact payloads. POST /api/v1/checkouts: {"schema_version":1,"run_id":"RUN-001","checkout_id":"CHK-1001","catalog_revision":3,"order_type":"RETAIL","lines":[{"sku_id":"SKU-001","quantity":2,"uom":"EA"}]}. Response 201: {"order_id":"ORD-1001","checkout_id":"CHK-1001","state":"ALLOCATED","revision":1}. Production identifiers use UUIDs; these are readable examples. POST /api/v1/orders/ORD-1001/cancel: {"schema_version":1,"run_id":"RUN-001","cancellation_id":"CAN-1001","expected_order_revision":4}. Response 202: {"cancellation_id":"CAN-1001","state":"ACCEPTED","order_state":"CANCEL_PENDING_RETURN","revision":5}. If trolley/dispatch was already committed: HTTP 409 with reason_code CANCELLATION_CUTOFF and current revision. If cancellation won first, WMS rejects later CommitTrolley and Dispatch operations for any order line/carton. A partially dispatched order rejects whole-order cancellation. Accepted cancellation is tracked through the fixed return journey; stock is credited at destination InventoryAccept only. UI reads status; it cannot force a completion or edit stock quantities.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 65 -->
One per-run database, with clear table ownership
SQLite is local to the simulation host. A single writer commits domain changes together with inbox/outbox records.

| Owner | Principal tables | Invariant / key |
| --- | --- | --- |
| Simulator infrastructure | run_manifest; inbox; outbox; checkpoints; scene_effects | Unique (run, operation, consumer); schema/config/asset hashes; monotonically increasing epoch. |
| WMS | orders; order_lines; allocations; inventory_ledger; load_contents; cancellations | Order revision CAS; integer base units; load contents and stock movements recorded once. |
| FMS | missions; vehicle_claims; resource_grants; wait_queue | One active claim per vehicle; exclusive resources have one owner; release needs clearance. |
| Stations | slots; reservations; transfers; operations | Slot revision CAS; occupancy and reservation are separate; one active transfer per load. |
| Vehicles + scene bindings | vehicle_command_state; sim_load_bindings; checkpoint poses | Latest confirmed command/owner evidence; high-rate sensor telemetry stays outside transactional tables. |

Enable foreign keys, WAL and synchronous=FULL. Store the DB on local disk; use the SQLite backup API for a consistent checkpoint.
65
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Schema version v1 is migration-controlled. Tables are prefixed by domain in the implementation, for example wms_orders and fms_missions. Shared storage service serializes transactions but cannot bypass domain transition APIs. Use foreign keys and unique indexes, revision compare-and-swap and BEGIN IMMEDIATE where reservation/allocation decisions require write serialization. WAL allows readers alongside a single writer, not concurrent writers; avoid network filesystems. Handle SQLITE_BUSY with bounded retries and a busy result, not silent data loss. order_id, load_id, mission_id, transfer_id, operation_id and run_id are explicit keys; no primary identity uses a USD prim path. inbox/result and outbox events commit in the same transaction as the owner transition. Outbox delivery remains at least once until consumer acknowledgment. Schema upgrades require a clean checkpoint plus tested migration; no live experimental migration while vehicles move. Keep raw ROS bags/logs outside SQL. Checkpoints store restorable robot joint/pose state, load bindings, domain snapshots and revision/hash manifest; they do not claim bitwise PhysX determinism.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://sqlite.org/wal.html
https://www.sqlite.org/lang_transaction.html

<!-- Slide number: 66 -->
Inventory CSV initializes stock; the ledger tracks every move
SKU quantities are business data. USD templates determine representation, placement and transport compatibility.
inventory.csv
system_id,location_id,sku_id,quantity,uom,status
AUTOSTORE,AS_BIN_A,SKU-001,120,EA,AVAILABLE
AVAILABLE
RESERVED
LOAD_ALLOCATED
Final disposition
Sellable stock in a system
Quantity not allocated
Order allocation
Same stock, new bucket
Released into one load ID
Travel updates location
Dispatched: stock leaves
Cancelled: RETURN_HOLD
Await receiving acceptance
Catalogue + template mapping
Return credit
SKU → pack/UOM rules → load_template_id → USD asset
No manual carton-by-carton contents configuration.
InventoryAccept → AVAILABLE
Quarantine remains unsellable.
Movement changes location and owner. It does not create additional stock or another copy of the load.
66
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Input schema v1, inventory.csv columns: system_id,location_id,sku_id,quantity,uom,status. Example AUTOSTORE,AS_BIN_A,SKU-001,120,EA,AVAILABLE; ASRS,ASRS_LOC_01,SKU-002,12,CASE,AVAILABLE. Product catalogue CSV defines sku_id, display name, base_uom, units_per_case/pallet where applicable, retail_enabled, bulk_enabled, load_template_id or package class; load_templates.json resolves open carton, closed carton, pallet and trolley USD references, compatible transport profiles and optional SKU-specific overrides. Validate unique composite stock rows or explicitly aggregate duplicates before import; reject unknown locations, SKUs, units, negative/noninteger base units and unresolved templates. CSV is imported once when a new scenario is created, never blindly on extension reload. Imported file hash is in run_manifest. Reservation moves quantity from AVAILABLE to RESERVED; source release moves it to LOAD_ALLOCATED linked to load_id; in-flight moves only change location/owner; return creates RETURN_HOLD then AVAILABLE only on receiving-system acceptance. QUARANTINE stays unsellable. Reservation is a partition of stock, not additional inventory. Conservation: baseline + accepted inbound - dispatched - disposed = stored + physical load contents + return hold + quarantine, with mutually exclusive buckets. Orders have separate allocation references so stored stock is not counted again when reserved. Retail return carton terminates at decanting; accepted contents move into AutoStore stock. Cancellation does not credit sellable quantity before that acceptance.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 67 -->
Bridge the database and USD with a durable scene-effect journal
A database transaction cannot atomically commit a USD/physics action. Every physical effect therefore has an inspectable intent.
1 · Persist intent
2 · Apply in Kit
3 · Verify result
4 · Accept outcome
operation_id + load_id
Expected source owner
Desired target / effect
Inspect tags and state
Spawn / attach / place once
Main-thread USD mutation
Object + owner + pose
Store confirmed evidence
Durable completion event
Station occupancy commit
WMS acceptance when due
Release only on evidence
Crash after USD changed, before DB result
Unprovable ownership
Inspect the tagged object. If it matches the intended result,
complete the journal and redeliver the same event.
Do not replay SpawnLoad blindly.
Keep the load / zone held.
RecoveryRequired with audit trail.
Compensate through a new authorized operation.
On restart, inspect the intent, the object tags and confirmed ownership. Ambiguous state holds the load for recovery.
67
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Scene-effect saga: 1 owner persists effect intent with operation_id, load_id, expected owner/revision, target frame and desired effect; also records outbox. 2 Kit scene service deduplicates by operation_id, inspects current prim and owner tags, validates preconditions, performs the effect once on the main thread. 3 verify existence, template, transform and owner; persist effect result and emit LoadSpawned/Attached/Placed. 4 Stations/WMS commit their domain acceptance from verified evidence. Crash windows: intent only -> inspect before applying; scene changed but result not stored -> verify expected physical state and complete journal; result stored but event not delivered -> redeliver same event; inconsistent or missing object -> RecoveryRequired. Never assume transaction rollback moved the physical load back. Active load bindings always map load_id to one prim and one physical owner. Repeated SpawnLoad cannot create a second prim at a destination. Compensation is another authorized operation, not direct database edits. Transfer station slot ownership is pending until physical evidence is reconciled; occupied zones/slots remain reserved during uncertainty. Keep operator recovery actions auditable with reason, precondition and resulting evidence.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 68 -->
Serialize cancellation against the two irreversible cutoffs
WMS owns one order commitment gate. Trolley loading and dispatch cannot bypass it, including emulated operations.

| Competing decisions | Atomic WMS decision | Required follow-through |
| --- | --- | --- |
| Cancel vs source release | Cancellation wins → block new release. Release already occurred → return the same load. | Reconcile any pending scene effect before deciding whether stock is still stored or carried. |
| Cancel vs trolley commitment | Cancel accepted first → reject CommitTrolley. Any carton committed first → reject cancellation. | Phase 1 prepared-trolley emulator uses this gate; no Unbox loading implementation is added. |
| Cancel vs dispatch | Cancel accepted first → reject Dispatch. Any quantity dispatched first → reject whole-order cancel. | Record business commit with revision and evidence; do not infer it from a UI click. |
| Return vs available stock | Return remains held until the receiving system accepts contents. | Retail: return Stingray → decanting → AutoStore contents. Bulk: approved pallet / ASRS receiving. |
| Replenishment abort vs acceptance | Abort wins before InventoryAccept → recover load. InventoryAccept wins first → reject abort. | Physical placement without proven acceptance remains held for reconciliation; never double-credit. |

Cutoff is a durable business commitment with evidence, not arrival at a pose or the passage of a timer.
68
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Use a single serialized WMS operation per order aggregate with expected_revision and CAS. Cancellation, CommitTrolley and Dispatch transactions read the same flags and write an ordered event; no distributed timestamp race is used. Replenishment uses the same pattern on its transfer/stock-operation aggregate. The accepted cancellation locks further source release, trolley commitment and dispatch; return workflow commands are exempt only for authorized recovery destinations. If a physical transfer is in progress when cancellation arrives, stop further commitments and reconcile; return the original object when it is safe. Never pretend a load is returned solely because the cancel API accepted the request. A cutoff commit may be recorded only after required station evidence and before exposing the committed state; interrupted evidence/commit is RecoveryRequired. Prepared trolley operations are station-emulated in Phase 1. For retail return, staging is a dedicated return slot within order-consolidation Stingray, then transfer to decanting. The carton lifecycle ends at decanting and WMS credits accepted SKU contents to AutoStore. Original source is not guessed; return destination is explicitly selected by order type and stock disposition. Bulk return must preserve/restore a compatible pallet identity and be accepted by the approved receiving interface. All alternate destinations are WMS decisions; FMS only executes transport.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 69 -->
Lifecycle commands have distinct persistence semantics
Reloading the extension is not a reset. A new scenario does not inherit the previous run’s transactions.

| Operator action | System behavior | Completion evidence |
| --- | --- | --- |
| Start / resume | Validate hashes, providers, poses, stock and navigation readiness. On recovery, reconcile before enabling motion. | All required services Ready; no unknown load or resource owner. |
| Pause | Freeze sim-time timers; request zero motion and retain claims, slots, loads and command history. | Stopped confirmation; no timer-based release while paused. |
| Save checkpoint | Quiesce admission; stop and settle; drain durable work; save runtime USD, robot state and DB backup. | One final manifest references consistent hashes. An incomplete save is not resumable. |
| Reload / crash recovery | Enter RecoveryHold; increment epoch; reject stale ROS goals and commands; restore and reconcile. | Relocalized AMRs, verified ownership/occupancy, explicit Resume. |
| New / reset scenario | Operator selects a saved configuration; create a new run ID; import starting inventory once. | Fresh DB and runtime layer; previous checkpoint remains identifiable. |

A checkpoint restores a consistent operational state. It does not promise bit-for-bit replay of physics or ROS navigation.
69
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Normal shutdown rejects new admissions, stops vehicles, completes or marks pending effects, flushes journals and disposes callbacks. Extension reload while active is treated as a controlled lifecycle request, not a module import trick. Checkpoint: request quiescence, stop and verify, wait for active station effects to settle or record recoverable pending state, pause timeline, drain queue/storage, snapshot runtime layer and vehicle joint/pose/battery/controller state, backup SQLite using its API, write files to a new checkpoint directory, compute hashes, publish manifest last by atomic rename. Failure before final manifest leaves an incomplete checkpoint. Never copy a live WAL database file as a checkpoint. Resume verifies scenario, route, asset and schema hashes, restores state while paused, increments run epoch, invalidates old commands, restores occupancy conservatively and requires relocalization/readiness before release. If physical state and DB disagree, operator recovery or a known last checkpoint is required. Unknown zones remain held. A new configuration creates a distinct scenario ID; loading it never mutates an existing active run in place. Destructive reset is an explicit operator action and archives the prior run manifest rather than silently erasing evidence.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.
https://sqlite.org/wal.html

<!-- Slide number: 70 -->
Commissioning values are editable, versioned and measurable
These are initial engineering targets for the qualification run. They are not measured capacity claims.

| Area | Initial candidate / rule | Evidence to record |
| --- | --- | --- |
| Control + update rates | Physics 60 Hz; AMR controller 20 Hz; scan 10 Hz; odom/TF 30 Hz; FMS 10 Hz + events; UI 5 Hz | Actual rates, jitter, queue depth and simulation-time / wall-time ratio. |
| Dock confirmation | XY ≤ 0.03 m; yaw ≤ 2°; speed ≤ 0.01 m/s; yaw rate ≤ 1°/s; dwell 0.5 s | Tune per vehicle/load/access point; report measured errors and repeated dock success. |
| Performance target | Five vehicles for 60 min; real-time factor ≥ 0.9; VRAM headroom ≥ 15% | Record GPU, driver, scene, sensors and workload. Adjust only by reviewed profile change. |
| Response target | Local checkout p95 < 1 s; FMS decision p95 < 100 ms after durable input is ready | Trace correlation/operation IDs; separate queue wait, planning and storage time. |
| Correctness counters | Zero duplicate loads, stock drift, ungranted entries or unexpected collisions | Log every invariant violation; preserve failing seed, ROS bag and checkpoint. |

Telemetry: run / operation / correlation IDs, mission age, resource wait, docking error, stock ledger, CPU/GPU/VRAM and real-time factor.
70
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
All numeric thresholds on this slide are proposed commissioning candidates, not sourced hardware capability guarantees. Acceptance profile is versioned with scenario and vehicle/load profile hashes. Dock tolerances require calibration against robot geometry, collision margins and station design; a failed qualification must trigger a documented change, not silently widen tolerances. Controller rates and sensor rates must sustain target real-time factor on the designated host. Choose station/mission timeouts from the agreed profiles, with simulation-time semantics and bounded retry count. Stale-command watchdogs use monotonic wall time to stop, not to release resources. Structured JSON logs include run_id, epoch, operation_id, correlation_id, entity revision, event name, sim timestamp and wall timestamp. Keep low-cardinality counters and gauges in the native UI; high-rate recording is opt-in rosbag2 or diagnostic files. Record performance distribution over the whole five-vehicle workload rather than a single successful run. Observed unexpected collision, double ownership or accounting drift is a failed acceptance even if transport completes.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 71 -->
Build work packages in dependency order
Deliver one working retail slice early, then add recovery and the complete mixed fleet.

| Gate / work package | Owner and concrete deliverable | Exit evidence |
| --- | --- | --- |
| G0 · qualify the environment | Tech lead + robotics: lock host, bridge, dependency hashes and one robot model. | Bridge, wheel-control and API tests; reproducible launch. |
| WP1 · foundation | Kit/core + artist: registry, saved scene, route compiler, contracts, storage and lifecycle. | Reload retains setup; source spawn and identity tests pass. |
| WP2 · domain services | WMS/frontend + FMS/stations: API, ledger, scheduler, station states; provider test doubles. | Checkout, reservation and contract tests pass. |
| WP3 · retail vertical slice | Robotics + core + WMS: AutoStore output → packing → shipping using one carton AMR. | Same load; correct grants, docks, handoffs and stock. |
| WP4 · recovery and cancellation | All domains + QA: return Stingray/decanting, abort gates, fault injection and checkpoints. | Race, retry and restart pass; no stock/load drift. |
| WP5 · mixed fleet qualification | Robotics + QA: 2 forklifts, 2 carton AMRs, 1 trolley AMR; all journeys. | Scenario matrix and one-hour mixed fleet report pass. |

WP2 domain work can run in parallel against the frozen contracts. Integration starts with WP3, not at the end of the project.
71
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Work package boundaries are intended for team assignment, not a calendar commitment without staffing/capacity information. G0 produces a lock manifest and test transcript; unresolved vehicle articulation or middleware ABI blocks that profile, not the whole contract implementation. WP1 implements the shared bus and persistence before downstream domains. WMS/frontend can implement checkout/status with fake transport/station providers while FMS/stations build pure state machines against the same contract fixtures. WP3 must include actual ROS navigation, physical wheel movement, docking evidence and durable load transfer; a teleporting diagram does not count as the vertical slice. WP4 injects process/extension/ROS failures at effect-journal boundaries and tests accepted cancellation versus trolley/dispatch commits. WP5 covers all four frozen fulfillment journeys plus cancellation and replenishment abort, at the agreed five-vehicle mix. Deliver source, launch/config profiles, locked dependencies, artist USD packages, schema exports, fixtures, runbooks and test evidence with the deck. OEM adapters and Unbox remain a separately approved later phase.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 72 -->
Tests prove invariants before they prove throughput
Run meaningful automated checks at each boundary, then qualify the complete fleet on the designated host.

| Test layer | Minimum test set | Pass criterion |
| --- | --- | --- |
| Pure domain / property tests | Stock conservation; idempotency; revision/epoch rejection; route legality; atomic resource sets; fairness. | No counterexample under generated concurrent/retry sequences. |
| Kit + ROS integration | Template/frame transforms; joint signs; loaded footprints; grant boundary stops; three distinct TF trees. | No teleport motion, cross-robot commands, duplicate objects or ungranted entry. |
| Customer journey tests | Retail + bulk checkout; shortage; duplicate request; timeout lookup; eligible and cutoff cancellation. | Correct API state and quantity ledger; cancellation never falsely reports completion. |
| Recovery fault injection | Crash before/after scene effect; stale ROS result; blocked station; lost controller; DB/scene mismatch. | Hold or reconcile safely; one load owner; no premature resource or stock release. |
| Fleet acceptance run | ≥100 transport legs across four journeys; ≥20 cancellation/race/retry cases; 60 min mixed fleet. | Zero invariant violations; meet the versioned performance and docking targets. |

Retain test seed, exact configuration and asset hashes, event trace and checkpoint for every failed scenario.
72
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Candidate acceptance suite: pytest domain tests and property tests for state-machine/ledger/resource invariants; Kit extension tests for scene mutation and lifecycle; ROS launch tests for TF, action completion, command gating and QoS; Playwright tests for storefront API journeys. The 100-leg and 20-case figures are proposed minimum coverage targets; distribute cases across vehicle/load profiles, pickup/delivery poses, one-way/two-way/conflict resources and every cancellation boundary. Test exactly one winner at cancellation/trolley/dispatch and abort/acceptance races. Inject duplicate and out-of-order events and restart between intent, USD effect, journal completion and consumer acceptance. Verify source-only spawn and preserved identity at every transported leg. Unexpected vehicle or load collision is a failure; intentional validated load/station contact is handled according to the profile. A seed gives reproducible business scenarios, not guaranteed bitwise PhysX or ROS execution. No tests described here have been run as part of deck authoring; this slide defines the build acceptance contract.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 73 -->
Technical design v1.0 is ready for implementation
The functional freeze is preserved. Engineering choices and interfaces are now concrete enough to assign work packages.
Specified in this section
To qualify during the build
Deployment and package boundaries
Scene, route and controller implementation
Commands, HTTP, data model and retry semantics
Cancellation gates and durable scene effects
Lifecycle, telemetry, work packages and tests
Target GPU / OS / driver and dependency hashes
Robot USD model, joint map and drive geometry
Warehouse, access-point and route revisions
Per-profile tuning and measured fleet performance
Test reports, traces and recovery evidence
Design complete  →  Implementation  →  Measured acceptance  →  Team handover
Next execution step: complete Gate 0, then build the one-carton retail vertical slice. Runtime acceptance follows implementation.
73
Warehouse Simulator   /   Technical implementation   /   Design v1.0 · 9 Nov 2026

### Notes:
Design completion status: deployment topology, selected technology roles, five-extension dependency structure, thread/clock ownership, scene APIs, route compilation, scheduling, navigation/control profiles, station transitions, command schemas, HTTP endpoints, table ownership, quantity invariants, durable effects, cutoff serialization, lifecycle, telemetry and phased acceptance are specified in slides 50–73. Detailed asset metadata and operational rules remain in the technical reference section. Commissioning inputs still required before a build can be called qualified: exact target hardware/driver and OS profile; exact packaged dependency/ROS/Isaac hashes; selected robot USD assets and actual joint map/geometry; warehouse/access-point/route revision; tested per-profile dock/control/clearance limits; measured performance. These are implementation evidence, not unresolved functional scope. Do not mark the system production-ready, collision-safe or five-vehicle-qualified from architecture slides alone. The design makes the chosen scope implementable; G0 and the vertical slice validate environment and asset compatibility before scaling.

Primary documentation checked 9 November 2026. Architecture, thresholds and interfaces are project design decisions; this deck is not evidence of a running or benchmarked implementation.

<!-- Slide number: 74 -->
Read the wireframes as one connected operator flow
One shared workspace. The route example makes each action, response and decision gate visible in the presentation.
01
02
03
04
Author
Validate
Save
Activate
S00  Overview  →  R01  Routes
R02A  Endpoints  →  R02B  Holding
R02  Geometry  →  R03  Rules
R04  Issues found
R04B  Fix the loaded turn
R05  Validation passed
R06  Save draft r13
Saved setup retains the revision.
Active graph stays at r12.
R07  Wait for traffic to clear
R08  Revision r13 active
New work uses the new graph.
Slides 75–80
Slides 81–83
Slide 84
Slides 85–86
Validation branch
Activation branch
Issues → fix geometry or rules → validate again.
A first-pass success goes directly to R05.
Occupied → keep waiting. Cancel → retain saved r13.
Confirmed clearance → activate r13.
Use the highlighted controls and “Next step” links in Slide Show. The screens explain intended behavior; they do not run the simulator.
74
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Sequence of the 12 approved Figma screen states: S00, R01, R02A, R02B, R02, R03, R04, R04B, R05, R06, R07, R08. Failed validation and clearance waiting are explicit branches, not extra mandatory states for every operation. All screen elements and connectors are native PowerPoint objects.

<!-- Slide number: 75 -->
01 · Start in the shared warehouse workspace
S00 · Reuse the saved warehouse setup and inspect the fleet before editing routes.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Open Setup → Routes. The selected warehouse remains Main Warehouse.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
S00  /  Warehouse overview
Overview
2  System response
Setup 07 restored
Graph r12 active
5 vehicles
Assets & points
Simulator restores saved bindings and configuration 07. Runtime state is reconciled before work resumes.

| Vehicle | Role | State |
| --- | --- | --- |
| AGV01 | Forklift AGV | Available |
| AGV02 | Forklift AGV | Moving · CZ-01 |
| AMR01 | Carton · Carter | Delivering |
| AMR02 | Carton · Carter | Available |
| AMR03 | Trolley · iw.hub | Charging |

Inventory sources
1
Routes
Traffic profiles
3  Gate / next state
Opening or reloading the extension does not reseed inventory or create duplicate loads.
Configurations
Saved setup 07
Reload restores setup
Open Routes
Next step →
← Flow map
Saved setup 07 · Active graph r12 · Five vehicles
75
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe S00. Native editable explanatory reconstruction of the approved Figma state. Open Setup → Routes. The selected warehouse remains Main Warehouse. Simulator restores saved bindings and configuration 07. Runtime state is reconciled before work resumes. Opening or reloading the extension does not reseed inventory or create duplicate loads. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 76 -->
02 · Create a draft from the route library
R01 · Existing active routes remain available while the new revision is prepared.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Select New route. Modify and duplicate also create a draft revision.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R01  /  Routes
1
Overview
2  System response
New route
Import
Export
Assets & points
The route editor starts an unsaved draft against the current warehouse, map and vehicle profiles.

| Route | Direction | Status |
| --- | --- | --- |
| Main transport spine | Two-way | Active · r12 |
| Packing → order buffer | Two-way | Active · r12 |
| Order buffer → shipping | One-way | Active · r12 |

Inventory sources
Routes
Traffic profiles
3  Gate / next state
Deletion is blocked while a route is occupied or referenced. Resolve dependencies, then validate the removal.
Configurations
Modify   ·   Duplicate   ·   Delete
Saved setup 07
Reload restores setup
Structural edits use a validated replacement revision.
Next step →
← Flow map
Configuration 07 · Graph r12 active · No live graph changes
76
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R01. Native editable explanatory reconstruction of the approved Figma state. Select New route. Modify and duplicate also create a draft revision. The route editor starts an unsaved draft against the current warehouse, map and vehicle profiles. Deletion is blocked while a route is occupied or referenced. Resolve dependencies, then validate the removal. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 77 -->
03 · Choose the source and destination access points
R02A · The artist defines precise poses; the operator selects their logical access-point IDs.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Choose AP_IN_01 at Inbound and AP_SR_01 at Stingray receiving.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R02A  /  Choose route endpoints
Overview
2  System response
FROM · source approach
Storage
Assets & points
AP_IN_01  /  Inbound buffer
Simulator resolves the authored ApproachPose and linked DockPose for each selected access point.
Stingray
Inventory sources
TO · destination approach
Routes
AP_SR_01  /  Stingray receiving
Traffic profiles
3  Gate / next state
Equipment
Route geometry connects approach poses. Final docking remains a vehicle and station handshake.
Configurations
Inbound
Docking and load placement are separate poses.
Schematic · not to scale
Saved setup 07
Reload restores setup
1
Confirm endpoints
Next step →
← Flow map
Draft r13 · Active r12
77
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R02A. Native editable explanatory reconstruction of the approved Figma state. Choose AP_IN_01 at Inbound and AP_SR_01 at Stingray receiving. Simulator resolves the authored ApproachPose and linked DockPose for each selected access point. Route geometry connects approach poses. Final docking remains a vehicle and station handshake. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 78 -->
04 · Add a holding point before the controlled area
R02B · A safe waiting location prevents a vehicle from stopping inside the junction.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Choose Add holding point and place H01 on the inbound approach.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R02B  /  Place holding point
Overview
2  System response
Placement mode
Storage
Assets & points
Simulator stores a draft node and its pose. The map shows where the full loaded vehicle would wait.
Holding point H01
Stingray
Inventory sources
Before junction J01
Outside CZ-01
Loaded footprint checked
Routes
1
Traffic profiles
3  Gate / next state
H01
The hold location must clear the junction and adjacent traffic. Validate the loaded footprint before saving.
Configurations
Equipment
Inbound
Confirm H01
Schematic · not to scale
Saved setup 07
Reload restores setup
Next step →
← Flow map
Draft r13 · Active r12
78
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R02B. Native editable explanatory reconstruction of the approved Figma state. Choose Add holding point and place H01 on the inbound approach. Simulator stores a draft node and its pose. The map shows where the full loaded vehicle would wait. The hold location must clear the junction and adjacent traffic. Validate the loaded footprint before saving. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 79 -->
05 · Draw and connect the route geometry
R02 · Connect the inbound approach to H01 and J01, then join the existing trunk to Stingray.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Draw the segment from Inbound → H01 → J01. Connect J01 to the existing trunk.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R02  /  Draw route geometry
Overview
2  System response
Route legend
Storage
Assets & points
Simulator stores connected nodes and directed edges in the draft. The guide overlay updates in the scene.
→  One-way lane
Stingray
Inventory sources
Two-way trunk
Routes
J01
□  Controlled zone
Traffic profiles
3  Gate / next state
CZ-01
H01
Non-colliding guides
Excluded from occupancy
A guide is a visualization. FMS still requires traffic reservations before a vehicle enters CZ-01.
Configurations
→
Equipment
Inbound
1
Schematic · not to scale
Configure rules
Saved setup 07
Reload restores setup
Next step →
← Flow map
Draft r13 · Active r12
79
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R02. Native editable explanatory reconstruction of the approved Figma state. Draw the segment from Inbound → H01 → J01. Connect J01 to the existing trunk. Simulator stores connected nodes and directed edges in the draft. The guide overlay updates in the scene. A guide is a visualization. FMS still requires traffic reservations before a vehicle enters CZ-01. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 80 -->
06 · Apply the vehicle profile and traffic rules
R03 · Rules are editable scenario inputs; physical limits and exclusive-zone protection remain enforced.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Assign Forklift AGV + pallet, one-way travel and conflict resource CZ-01. Select Validate.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R03  /  Configure route rules
Overview
2  System response

| Rule | Draft value |
| --- | --- |
| Vehicle + load profile | Forklift AGV · pallet |
| Direction | One-way · Inbound → J01 |
| Maximum loaded speed | 1.0 m/s · example only |
| Conflict resource | CZ-01 · exclusive entry |

Assets & points
Simulator combines the route, vehicle/load profile, station links and map revision into one validation request.
Inventory sources
Routes
Traffic profiles
3  Gate / next state
A changed rule or geometry invalidates the previous validation result. Run validation again.
Configurations
Example values require commissioning on the target robot and layout.
Saved setup 07
Reload restores setup
1
Validate route
Next step →
← Flow map
Draft r13 · Active r12
80
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R03. Native editable explanatory reconstruction of the approved Figma state. Assign Forklift AGV + pallet, one-way travel and conflict resource CZ-01. Select Validate. Simulator combines the route, vehicle/load profile, station links and map revision into one validation request. A changed rule or geometry invalidates the previous validation result. Run validation again. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 81 -->
07 · Stop at a failed validation and inspect the issue
R04 · The wireframe includes a failure path so developers can implement actionable feedback.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Select the loaded-turn issue at H01, then choose Fix in editor.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R04  /  Validation needs attention
Overview
2  System response
Validation failed
Assets & points
The affected bend is highlighted. Required turn radius is 2.0 m; available radius is 1.2 m in this example.
Loaded turn at H01
Inventory sources
Storage
Required radius    2.0 m
Available radius    1.2 m
Stingray
Routes
J01
Traffic profiles
3  Gate / next state
Illustrative dimensions.
Use the approved loaded envelope.
Save / activate remains blocked for this invalid candidate. Fix the issue and revalidate.
CZ-01
Configurations
H01
→
Equipment
Inbound
Schematic · not to scale
Saved setup 07
Reload restores setup
Fix in editor
Fix the issue →
← Flow map
Draft r13 invalid · Active r12 unchanged
81
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R04. Native editable explanatory reconstruction of the approved Figma state. Select the loaded-turn issue at H01, then choose Fix in editor. The affected bend is highlighted. Required turn radius is 2.0 m; available radius is 1.2 m in this example. Save / activate remains blocked for this invalid candidate. Fix the issue and revalidate. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 82 -->
08 · Adjust the bend and rerun the same checks
R04B · A geometry edit changes the candidate; the validation evidence must be refreshed.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Move H01 0.8 m west in this example, then select Revalidate.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R04B  /  Adjust the loaded turn
Overview
2  System response
Candidate changed
Storage
Assets & points
The guide regenerates. The revised bend provides a 2.2 m radius for the illustrative 2.0 m requirement.
H01 adjustment
Stingray
Inventory sources
Move west     0.8 m
New radius    2.2 m
Required       2.0 m
Routes
J01
Traffic profiles
3  Gate / next state
CZ-01
H01
Passing the turn check alone is insufficient. Recheck connectivity, clearances, rules and station links.
Configurations
→
Illustrative values only
Equipment
Inbound
Schematic · not to scale
Revalidate
Saved setup 07
Reload restores setup
Revalidate →
← Flow map
Draft r13 · Active r12
82
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R04B. Native editable explanatory reconstruction of the approved Figma state. Move H01 0.8 m west in this example, then select Revalidate. The guide regenerates. The revised bend provides a 2.2 m radius for the illustrative 2.0 m requirement. Passing the turn check alone is insufficient. Recheck connectivity, clearances, rules and station links. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 83 -->
09 · Confirm the complete validation result
R05 · Every required check must pass for the same geometry, profile and map revisions.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Review the passed checks, then choose Save revision.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R05  /  Route validation passed
Overview
2  System response
All checks passed
Assets & points
Simulator produces a validation result bound to the candidate revision and its dependencies.
✓
Graph connectivity and reachability
Inventory sources
✓
Loaded clearance and turning feasibility
Routes
✓
Direction, speed and vehicle/load permissions
Traffic profiles
3  Gate / next state
✓
Conflict resource IDs and waiting locations
An edit after validation clears the passed status. Return to validation before saving or activation.
Configurations
✓
ApproachPose and DockPose links
Successful first validation also lands here.
Saved setup 07
Reload restores setup
Save revision
Save revision →
← Flow map
Draft r13 validated · Active r12 unchanged
83
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R05. Native editable explanatory reconstruction of the approved Figma state. Review the passed checks, then choose Save revision. Simulator produces a validation result bound to the candidate revision and its dependencies. An edit after validation clears the passed status. Return to validation before saving or activation. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 84 -->
10 · Save the revision without changing live traffic
R06 · Persistence and runtime activation are separate operations with separate confirmation.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Save as revision r13 in configuration 07. Choose Request activation when ready.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R06  /  Revision saved
Overview
2  System response
SAVED
CURRENTLY ACTIVE
Assets & points
Simulator stores the route, rules, profile references and validation evidence. Reload restores this saved revision.
r13
r12
Inventory sources
Configuration 07
Existing traffic continues
Routes
Traffic profiles
3  Gate / next state
Reload restores saved configuration.
Inventory is seeded only for a new scenario.
Graph r12 remains active. The new graph becomes eligible only after the controlled activation gate.
Configurations
Saved setup 07
Reload restores setup
Request activation
Request activation →
← Flow map
Saved r13 · Active r12 · Activation not requested
84
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R06. Native editable explanatory reconstruction of the approved Figma state. Save as revision r13 in configuration 07. Choose Request activation when ready. Simulator stores the route, rules, profile references and validation evidence. Reload restores this saved revision. Graph r12 remains active. The new graph becomes eligible only after the controlled activation gate. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 85 -->
11 · Wait for evidence that the affected area is clear
R07 · A paused vehicle or expired timer does not prove that a traffic resource is physically empty.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Request activation. Inspect the waiting reason; cancel the request if needed.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R07  /  Activation waiting
Overview
2  System response
Waiting for CZ-01
Storage
Assets & points
AGV02
FMS holds new affected grants. AGV02 still occupies CZ-01, so r12 remains active while r13 waits.
Activation gates
Stingray
Inventory sources
1  Full footprint clear
2  Reservation released
3  State reconciled
Routes
J01
Traffic profiles
3  Gate / next state
CZ-01
H01
→
Proceed only after the full vehicle/load footprint clears, reservations release and state is reconciled.
Configurations
Equipment
Refresh only reads status.
Inbound
Schematic · not to scale
Saved setup 07
Reload restores setup
Refresh status
Cancel activation
Clearance confirmed →
← Flow map
Saved r13 pending · Active r12 · CZ-01 occupied
85
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R07. Native editable explanatory reconstruction of the approved Figma state. Request activation. Inspect the waiting reason; cancel the request if needed. FMS holds new affected grants. AGV02 still occupies CZ-01, so r12 remains active while r13 waits. Proceed only after the full vehicle/load footprint clears, reservations release and state is reconciled. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq . IMPORTANT: The presentation link “Clearance confirmed” illustrates a separate clearance event; clicking Refresh status does not cause a vehicle to clear the zone. Cancel activation returns to saved r13, with r12 active. Never force-release an occupied zone because of a timeout or pause.

<!-- Slide number: 86 -->
12 · Activate the revision and verify it with a guided run
R08 · After clearance and reconciliation, the system switches the active graph as a recorded event.
1  Operator action
Warehouse Simulator
Native Omniverse extension
Confirm r13 is active. Run the guided route test for every allowed loaded forklift profile.
Setup
Orders & inventory
Fleet
Stations
Run & results
MAIN WAREHOUSE
R08  /  Route revision active
Overview
2  System response
Graph r13 active
Assets & points
FMS plans new work against graph r13. Vehicles execute continuous motion and station docking handshakes.
Activation confirmed
Inventory sources
Storage
Affected zone clear
Reservations reconciled
Graph revision recorded
Stingray
Routes
J01
Traffic profiles
3  Gate / next state
CZ-01
Check loaded clearance, junction behavior and docking. Retain the activation event and test results.
Configurations
H01
→
No teleporting or abrupt
mid-route redirection.
Equipment
Inbound
Schematic · not to scale
Saved setup 07
Reload restores setup
Guided route test
Reuse the workspace →
← Flow map
Saved r13 · Active r13 · Activation event recorded
86
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
Wireframe R08. Native editable explanatory reconstruction of the approved Figma state. Confirm r13 is active. Run the guided route test for every allowed loaded forklift profile. FMS plans new work against graph r13. Vehicles execute continuous motion and station docking handshakes. Check loaded clearance, junction behavior and docking. Retain the activation event and test results. Buttons in the slide show navigation between explanatory states; no live simulator is connected. Figma source: https://www.figma.com/design/uo2aT5eALh4RfI9042V4vq .

<!-- Slide number: 87 -->
Reuse the workspace across the warehouse journeys
The route walkthrough is detailed here. Other journeys reuse the same navigation, shared IDs and state-feedback pattern.

| Journey | Start / operator focus | Trace through shared views | Critical decision |
| --- | --- | --- | --- |
| Retail / bulk | Storefront checkout → WMS order | Orders → mission → Fleet → station handoff | Source-only release; move the same load |
| Replenishment | WMS replenishment demand | Inventory → mission → receiving station | Abort cutoff is InventoryAccept |
| Trolley | Assigned trolley transport work | Order consolidation → Fleet → shipping | Carried trolley; loading changes cancellation eligibility |
| Cancellation / return | Cancel order in Orders view | Eligibility → return work → inventory credit | Reject after any carton is trolley-loaded or any dispatch |

Apply the same screen contract
Review before implementation
Visible action → system response → reason if blocked →
next state. Keep order, mission and load IDs traceable.
Walk the happy path, failed validation, cancel activation
and reload. Build remaining scenario screens from this pattern.
87
Warehouse Simulator   /   UI wireframe walkthrough   /   Design v1.0

### Notes:
This slide maps the already-frozen operational journeys into the shared UI. It does not claim that detailed clickable wireframes for every journey have been completed. The operator UI is inside Omniverse; only the customer storefront is a web app. Five extension owners: simulator authoring/persistence; WMS orders/inventory; FMS routing and reservations; vehicles motion evidence; stations readiness and handoff. Integration extension remains deferred.

<!-- Slide number: 88 -->
Phase 1 acceptance: fleet management and navigation
End-to-end scope across five extensions and the storefront. FMS-specific acceptance is on slide 120.
01  Inventory and scene agreement
05  Persistence and reset
Valid CSV resolves systems, SKUs, asset definitions and required access points. Invalid references block initialization.
Reload restores live state. CSV replacement and run reset cannot silently erase active orders or reservations.
02  Source-only load creation
06  Customer status accuracy
Approved source release creates exactly one identified load. Occupied sources wait and destinations never pre-spawn copies.
Checkout is simulated. Ready for dispatch requires every load for the order to arrive at shipping staging.
03  Same-load fulfillment
07  Recovery and cancellation
The load ID and contents survive pickup, packing-state change and shipping delivery. Transfers update inventory once.
Test cancellation cutoffs, Stingray returns and replenishment abort. Faults retain load ownership until reconciled.
04  Stock and order consistency
08  Fleet qualification
Concurrent orders cannot over-reserve stock. Retry requests cannot duplicate orders, inventory or loads.
Complete retail, bulk, replenishment and trolley journeys with all five vehicles on the agreed hardware.
Phase 1 evidence: validated routes, event traces, stock reconciliation, repeatable fleet runs and order-status checks.
88
Warehouse Simulator   /   Acceptance and delivery   /   Phase 1 baseline v1.0

### Notes:
Acceptance targets only. None of the generated UI images establishes implementation readiness. Exact API/data schemas, durability protocol, cancellation recovery rules and performance thresholds require engineering specification and validation under this frozen functional scope. Reconnection must reject stale run results and avoid duplicate source release. Tests should verify source creation failure, full destination buffer, duplicate checkout, multiple loads per order and restoring live stock without re-importing baseline quantities. No real-world safety certification is implied.
Update 3 November 2026: Phase 1 means the overall fleet-management and navigation use case. Simulator, WMS, Vehicles, Stations and the customer storefront support the FMS-driven journeys. Detailed picking, packing and equipment mechanics remain emulated. This slide covers integrated acceptance; slide 106 covers FMS-specific acceptance.
Revision 8 November 2026: Extended scenario matrix on slide 75 covers concurrent five-vehicle journeys, cancellation/dispatch and trolley races, destination acceptance versus abort, restocking, quarantine and reload. Numerical targets remain commissioning inputs required before technical acceptance.

<!-- Slide number: 89 -->
Phase 1 acceptance scenario matrix
All scenarios require event traces, scene checks and inventory reconciliation on the agreed five-vehicle setup.

| Scenario | Pass condition | Evidence owner |
| --- | --- | --- |
| Four normal journeys | Retail, bulk, replenishment and trolley reach their confirmed terminal outcomes. | WMS / FMS / Stations |
| Five-vehicle concurrency | No conflicting exclusive-zone grants or slot overbooking under the scenario workload. | FMS / Vehicles |
| Checkout retry / shortage | One order and allocation per checkout. No partial over-reservation. | WMS |
| Cancellation at each eligible stage | Existing carton recovers through Stingray, decanting and target acceptance. | WMS / Stations / Simulator |
| Trolley / dispatch race | Exactly one committed decision. Cutoff rejects cancellation and accepted cancellation blocks cutoff. | WMS / Stations |
| Restock / inspection hold | Available stock changes once after acceptance. Quarantine remains non-orderable. | WMS / Stations |
| Abort / acceptance race | Destination acceptance and replenishment abort cannot both commit. | WMS / Stations |
| Fault / full buffer / reload | Load ownership persists, occupied resources remain held and no stale work restarts. | All extensions |

Measured tolerances and workload targets must be commissioned before implementation acceptance.
89
Warehouse Simulator   /   Acceptance and delivery   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Functional acceptance matrix frozen with v1.0. Numeric docking/tracking tolerances, braking envelopes, timeouts, operation delays, scene/sensor rates, simulation performance and target hardware must be assigned before technical acceptance. Prototype measurements may establish these values. A functional freeze is not a tested performance guarantee. Test all four baseline journeys independently and concurrent five-vehicle mixes with cancellation and blocked capacity.
Sources:

<!-- Slide number: 90 -->
Phased implementation after the functional freeze
Each phase has an observable exit condition. Full-fleet qualification follows the working retail and recovery journeys.
1
2
3
4
Runtime foundation
One retail journey
Cancellation / returns
Five-vehicle qualification
Implement approved schemas, IDs, persistence and startup / reset behavior.
Checkout, source release, two transport legs, packing and explicit dispatch.
Stingray, decanting, cutoffs, quarantine and replenishment abort.
All journeys, congestion, charging, faults, reload and measured performance.
EXIT EVIDENCE
EXIT EVIDENCE
EXIT EVIDENCE
EXIT EVIDENCE
Validated contracts and a recoverable command lifecycle.
Stable load identity and stock conservation end to end.
Recovery and competing-decision tests pass.
Commissioned targets and the scenario matrix pass.
Behavior changes require a recorded scope decision and baseline revision. Implementation evidence remains to be produced.
90
Warehouse Simulator   /   Acceptance and delivery   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Scope baseline v1.0 frozen 8 November 2026. Five extensions are warehouse.simulator, warehouse.wms, warehouse.fms, warehouse.vehicles and warehouse.stations, with operator UI in Simulator and API in WMS. Customer storefront included. External ROS 2/Nav2 runtime for AMRs remains the documented necessary runtime boundary. Fleet fixed at two Nova Carter carton AMRs, one iw.hub carrying trolley AMR, and two commissioned NVIDIA forklift AGVs. Source-only creation, saved configuration and artist-authored layers remain. Structural changes require a versioned decision and impact review. Partial cancellations, post-dispatch customer returns, individual trolley-carton removal, detailed picking/packing/conveyor mechanics, payments, OEM integration and Phase 2 Unbox are excluded. Required technical contracts cover preparation, release, missions, transfers, cancellation, return/abort and inventory reconciliation.
Sources:

Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.
Deferred: OEM integration, detailed equipment mechanics, partial cancellation, post-dispatch returns and individual carton removal from trolleys. Unbox remains Phase 2.
Approved content retained for implementation reference:
Functional freeze and implementation sequence
Phase 1 behavior is fixed. Detailed contracts, commissioning values and delivery evidence remain technical work.
Implementation phase
Deliverable
Exit evidence
1  Contracts and runtime foundation
Pin message schemas, transport, IDs, persistence and startup / reset behavior.
Validated contracts and recoverable command lifecycle.
2  One retail journey
Checkout, source release, two transport legs, packing and explicit dispatch.
Stable load identity and stock conservation end to end.
3  Cancellation and controlled returns
Stingray / decanting return flow, cutoffs, quarantine and replenishment abort.
Recovery scenarios and competing-decision tests pass.
4  Five-vehicle qualification
All journeys together, congestion, charging, faults, reload and measured performance.
Commissioned thresholds and scenario matrix pass.
Deferred scope
OEM integration, detailed equipment mechanics, partial cancellation, post-dispatch returns and individual carton removal from trolleys. Unbox remains Phase 2.
A change to frozen behavior gets a new decision record, scope impact and baseline revision.

<!-- Slide number: 91 -->
Phase 1 functional baseline v1.0
Frozen on 8 November 2026: five extensions, five vehicles, storefront, fulfillment and controlled recovery.
Environment and fulfillment
Journeys and cancellation
Simulator setup, routes and persistence; WMS catalog/inventory; source-only spawning; e-commerce scope.
Four fulfillment journeys plus cancellation, Stingray returns and replenishment abort. See the journeys and runtime sections.
Fleet execution
Technical design v1.0
FMS dispatch, traffic, docking, charging and recovery; Vehicles motion and command contracts.
Deployment, stack, interfaces, shared IDs, persistence and recovery are specified in slides 50–73.
Station operations
Commissioning inputs
Stations readiness, slot ownership, transfer, processing, dispatch and charging behavior.
Lock builds and asset profiles; calibrate control limits and measure the agreed acceptance targets.
Deferred
Delivery proof
OEM connectors, detailed handling mechanics, partial cancellation and post-dispatch returns. Unbox is Phase 2.
Build one vertical slice, validate recovery, then scale to the five-vehicle fleet before handover.
Scope changes require a versioned decision. Implementation and measured fleet qualification follow this functional freeze.
91
Warehouse Simulator   /   Acceptance and delivery   /   Phase 1 baseline v1.0

### Notes:
Functional journey freeze agreed 3 November 2026. Retail: source-only open carton at AutoStore, two separately assigned AMR missions via packing to shipping, same load ID, separate simulated dispatch. Bulk: ASRS full pallets to outbound, one pallet per mission, all pallets required for readiness. Replenishment: selected inbound receipt or ASRS source, forklift delivery to pallet-compatible external receiving handoff, internal acceptance reconciles inventory and scene before freeing slot. Trolley: prepared load carried by AMR from staging to outbound, no towing or automatic empty return. Five extension contracts and storefront scope are frozen; OEM connector extension and detailed equipment mechanics remain deferred. Next is runtime/data-contract design, implementation specifications and measured prototype acceptance. Functional freeze does not establish working implementation or performance.
Revision 8 November 2026: Baseline v1.0 includes all five functional extensions and storefront. Cancellation is whole-order only and closes at confirmed trolley consolidation or committed dispatch. Retail returns use order-buffer Stingray then decanting then AutoStore acceptance. Bulk/replenishment recovery uses compatible pallet/source interfaces. A generic carton recovery area is superseded by the Stingray return function. Native table schema names and HTTP payloads remain detailed technical proposals until implementation contract freeze. Hardware, numeric performance targets and controller commissioning remain required technical acceptance work.

<!-- Slide number: 92 -->
Technical reference and handover specifications
Complete rules and acceptance tables remain here for implementation, configuration and review.
Interfaces and behavior
93–100
Storefront, checkout, FMS messages, vehicle evidence, station state and scheduler policies
Operational rules
101–110
Source points, reservations, docking, cancellation, returns and editable traffic parameters
Asset contracts
111–119
USD attributes, robot / load / station tests, route graph and environment checks
Acceptance and future scope
120–125
Extension sign-off, evidence gates, functional milestones and Phase 2 Unbox boundary
92
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Phase 1 scope and behavior agreed in the AMR Navigation Sim project discussions. Functional baseline v1.0, frozen 8 November 2026.
Illustrations are conceptual representations, not exact OEM equipment or engineering geometry. Technical payload names and commissioning values remain implementation work where indicated.

<!-- Slide number: 93 -->
WMS storefront API: included in Phase 1
The e-commerce application remains in scope; its API is a module inside warehouse.wms.
Catalog and availability
Retry without duplicate orders
Serve the approved catalog and current sellable quantities. WMS remains the inventory authority.
Correlate requests and responses. Retry with the same ID; look up an uncertain checkout before creating another.
Simulated checkout
Handle disconnection
Validate SKU, quantity and stock at submission. Create one order for each checkout request ID.
Show stale/unavailable status in the site. Accepted WMS work continues if the browser disconnects.
Tracking and cancellation
Keep future replacement possible
Return fulfillment and cancellation progress. Accept eligible requests and explain cutoff rejection.
Separate API handlers from fulfillment logic. Retain explicit contracts for future OEM adapters.
Clear failure responses
Acceptance evidence
Distinguish invalid input, shortage and unavailable service. Never show an unconfirmed order as accepted.
Retries create one order or cancellation. Stock stays consistent and reconnect restores current progress.
No standalone Integrations extension or OEM connector build now. The storefront connection is still delivered.
93
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  API methods, transport, authentication, retry limits, error schemas and runtime hosting are detailed technical-design deliverables. Checkout is simulated: no real payment collection, tax engine or carrier/last-mile integration. Future OEM control requires explicit authority selection and reconciliation; do not implement unused adapters in Phase 1.
Technical revision 9 November 2026: API v1.0: POST /api/v1/checkouts, GET /api/v1/checkouts/{checkout_id}?run_id=..., GET /api/v1/orders/{order_id}?run_id=..., POST /api/v1/orders/{order_id}/cancel. See slides 80, 81, 41, 90. Handler lives inside warehouse.wms and delegates to its domain service.

<!-- Slide number: 94 -->
Checkout contract: request and accepted result
The API module inside warehouse.wms delegates to the order service. Payloads align with technical design v1.0.

| Field / result | Owner | Contract rule |
| --- | --- | --- |
| schema_version | Client / API | WMS accepts a supported contract version. |
| checkout_id | E-commerce | Generate once per checkout attempt. Reuse it on network retries. |
| run_id / catalog_revision | WMS supplies, client echoes | Reject stale simulation runs or an outdated published catalog. |
| order_type / lines | Customer cart | Retail example. Unique SKU lines with positive integer quantities and configured limits. |
| 201 Created | WMS | Return order_id only after order and all stock reservations commit. |
| Accepted / Reserved / Queued | WMS | Separate order acceptance, stock reservation and fulfillment progress. |

All requested lines succeed together or none reserve stock. Physical preparation starts after the transaction commits.
94
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Proposed endpoint POST /api/v1/orders. Example request: {"schema_version":"1.0","checkout_id":"CHECKOUT_1001","run_id":"RUN_001","catalog_revision":"CATALOG_003","order_type":"retail","lines":[{"sku_id":"SKU_001","quantity":2},{"sku_id":"SKU_002","quantity":1}]}. Successful response after commit: {"schema_version":"1.0","checkout_id":"CHECKOUT_1001","order_id":"ORDER_1001","run_id":"RUN_001","status":"Accepted","inventory_status":"Reserved","fulfillment_status":"Queued","state_revision":1,"lines":[{"sku_id":"SKU_001","quantity":2},{"sku_id":"SKU_002","quantity":1}]}. Store order, reservations, idempotency result and pending work atomically. HTTP handler never directly mutates USD.
Sources:

<!-- Slide number: 95 -->
Checkout validation, retries and customer status
WMS remains the source of truth when the browser retries, disconnects or reconnects.

| Condition | Required behavior | Result / customer display |
| --- | --- | --- |
| Invalid cart or SKU | Reject malformed input, unorderable products or configured capacity violations. | Specific field or supported-limit explanation. |
| Insufficient stock | Atomically check and reserve all requested lines. | Shortage details without partial reservations. |
| Retry / duplicate checkout | Use (run_id, checkout_id) and compare the request payload. | Same outcome for the same request. Conflict for changed contents. |
| Reload / lost response | Persist the order, result and pending preparation action. | Look up checkout or order status before resubmitting. |
| Paused or unavailable | Queue preparation while healthy and paused. Reject new work while recovering. | Show queued, unavailable or stale status accurately. |
| Tracking and cancellation | Poll confirmed WMS progress and return a state revision. | Display cancellation progress separately from normal fulfillment. |

Checkout reserves availability once. Transport and packing never deduct the same inventory as another sale.
95
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Proposed HTTP codes: 400 INVALID_REQUEST for malformed requests, repeated SKU lines or invalid quantities. 422 SKU_NOT_ORDERABLE or ORDER_LIMIT_EXCEEDED. 409 INSUFFICIENT_STOCK, CATALOG_CHANGED, RUN_CHANGED or CHECKOUT_CONFLICT. 503 WMS_UNAVAILABLE during initialization or recovery. 202 CHECKOUT_PROCESSING with status reference if the same request is still executing. Replay recorded final outcome for repeated identical checkout. WMS processes an existing checkout before current stock/catalog validation so a retry does not become a new attempt. Customer changes a rejected cart using a new checkout ID. GET /api/v1/checkouts/{checkout_id}?run_id=... recovers uncertain result. GET /api/v1/orders/{order_id}?run_id=... exposes current state. Healthy paused simulation may accept checkout but preparation remains queued.
Sources:

<!-- Slide number: 96 -->
FMS interfaces and operator controls
This defines what each extension exchanges with FMS and what the operator can inspect or request.

| Connected extension | What it sends to FMS | What FMS sends back |
| --- | --- | --- |
| WMS | Transport requests, cancellation, approved alternate destination | Acceptance, pickup/delivery confirmation and mission outcome |
| Vehicles | Pose, health, progress, docked/stopped confirmation and faults | Navigate, dock, undock, hold and cancel movement commands |
| Stations | Readiness, capacity grants, occupancy, transfer and charging results | Capacity reservations, transfer requests and charging requests |
| Simulator | Validated route/rule revision, scene/load state, battery and lifecycle | Mission status, held resources and checkpoint records |

Operator view in Simulator UI
Operator requests to FMS
Show FMS mission progress, vehicle/load IDs, held zones, blocking reason and the next permitted action.
Request retry, replan, resume, cancellation or vehicle removal from service. FMS checks conditions before acting.
Technical design defines API contracts. UI wireframes are refined during implementation.
96
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Proposed message names are contract semantics, not an implemented API. Common envelope should include run, request, mission, command/transfer IDs, configuration revision, sequence and timestamps with explicit clock basis, reason codes and acknowledgement status. Receivers reject stale or duplicate work and return a queryable outcome. UI wireframe and image remain next design deliverables. OEM provider integration must retain one command authority per vehicle.
Update 3 November 2026: This is the collaboration contract between extensions, not a new extension or finished UI mockup. Example: WMS requests CARTON_1001 from AutoStore to packing; FMS asks Stations for capacity, commands Vehicles to navigate and dock, requests transfer, then reports confirmed delivery. Simulator hosts the operator UI and supplies validated configuration and scene state. Alternate destinations still require WMS authorization.

<!-- Slide number: 97 -->
Movement and transfer completion contracts
Each action has a distinct success condition; the next action waits for the required confirmation.

| Action | Required evidence | What it does not confirm |
| --- | --- | --- |
| Navigate | Approach pose within tolerance; vehicle stopped | Final docking or load transfer |
| Dock | Pose and heading within tolerance; stopped and settled | Permission to attach or place a load |
| Lift / platform action | Requested handling state reached | Inventory ownership or transfer completion |
| Transfer | Stations authorizes; Simulator confirms the correct load attached or placed | Vehicle has departed or traffic zone is clear |
| Depart | Full vehicle and load clear the interface | Next mission is accepted or vehicle is dispatchable |

Docking poses come from saved Simulator setup. Stations checks readiness; FMS grants physical zone access.
97
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Position, heading, stopped-speed, settling and departure-clearance thresholds are configurable vehicle/station profiles to be specified and tested during technical implementation. Keep approach, vehicle dock pose, load placement and vehicle mount transforms distinct. A transfer confirmation is correlated to the request, station, slot, vehicle and load; apply once.

<!-- Slide number: 98 -->
Station state and availability
Readiness, occupancy, reservations and operation are independent; show them separately in the UI.

| State dimension | Values / recorded information | Rule |
| --- | --- | --- |
| Readiness | Ready • Disabled • Faulted • Recovery hold | Ready does not mean an empty slot exists. |
| Slot occupancy | Empty • Occupied • Unknown; load or vehicle ID | Unknown blocks reuse until reconciled. |
| Reservation | Unreserved or owned by request / mission | A reservation is not physical occupancy. |
| Operation | Idle • Awaiting docking • Transferring • Processing • Ready for pickup • Blocked • Unresolved | Retain phase, elapsed time and blocking reason. |
| Derived availability | Ready + suitable capacity + no conflicting reservation / operation | Only grant work when all prerequisites pass. |

Never clear occupancy or a reservation solely because a timer expires, a vehicle disconnects or a UI reloads.
98
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Readiness is station/interface state; occupancy and reservation are slot state; operational state belongs to the active request. Store correlation IDs and timestamps with transitions. State restoration must compare saved state against actual scene/load state before availability is restored.

<!-- Slide number: 99 -->
Station profiles and source policies
A shared station model exposes the behavior needed by each vehicle journey.

| Profile | Operational behavior | Load / stock rule |
| --- | --- | --- |
| Inbound / ASRS output | Receipt or retrieval delay, then ready for pickup | WMS authorizes source creation and identifies stock. |
| AutoStore output | Prepared open carton appears at the designated source | Create from WMS allocation; picking is assumed complete. |
| Stingray / return decanting | Emulate storage, return retrieval and decanting | Separate return stock. Credit accepted items only after target acceptance. |
| Packing | Timed processing and blocked-output handling | Same carton; secure output before internal handoff. |
| Pallet / trolley staging | Buffer slots; no processing timer | Preserve load identity and occupancy. |
| Shipping / charger | Shipping holds for dispatch; charger connects before charge | Explicit dispatch; confirmed connection gates energy. |

Fixed editable delays use simulation time. Seeded variability can follow after the deterministic baseline.
99
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Internal storage acceptance requires WMS logical inventory commit and confirmed removal of the external representation by Simulator before freeing the slot; preserve trace history. No timer alone deletes stock or a load. Shipping readiness is not shipment dispatch. Charging sequence: reserve, dock, connect, charge, disconnect, depart. Charger compatibility and energy scheduling remain FMS responsibility; Simulator models battery.
Revision 8 November 2026: Order-buffer Stingray provides distinct return receiving/output slots and non-orderable return inventory. Decanting emulates inspection/opening and transfer of accepted contents into AutoStore replenishment. Retire the emptied customer carton only after reconciliation. Detailed machinery and conveyor mechanics are emulated.

<!-- Slide number: 100 -->
Traffic control: openTCS pattern, project policies
Implement dispatcher, router and scheduler roles in our Python FMS; no Java openTCS deployment is implied.

| Policy | Required behavior | Acceptance scenario |
| --- | --- | --- |
| Claim vs allocation | A planned route announces intent; only an active committed grant permits entry. | Vehicle waits at an ungranted boundary. |
| Exclusive passage + exit | Check passage and required receiving / exit space together; use one narrow-aisle resource both ways. | Opposing AGVs never enter the same exclusive aisle. |
| Queue fairness | Bounded priority aging with FIFO ties; expose active requests and blocking reasons. | Lower-priority vehicle eventually receives service under the agreed scenario. |
| Deadlock handling | Track wait dependencies; use approved retreat / reroute or operator recovery when necessary. | Circular wait is detected and recovery preserves occupied resources. |
| Confirmed release | Keep allocation until full vehicle / load clearance is evidenced; timeout cannot establish clearance. | Disconnect or ambiguous position retains the occupied-zone hold. |

NetworkX is open source (BSD-3-Clause). Routing algorithms do not provide fleet reservation policy.
100
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
NetworkX can support graph storage and route search; reservation logic is project code. The openTCS architecture distinguishes claims from allocations and does not itself establish our deadlock-free policy. Our design must conservatively allocate passages and required exits, prevent circular waits where possible, detect remaining wait dependencies and recover only through validated actions. Fairness rules below are our implementation requirements.
Sources:
https://opentcs.org/docs/7/users-guide.html
https://opentcs.org/docs/7/api-base/org/opentcs/components/kernel/Scheduler.html
https://github.com/networkx/networkx/blob/main/LICENSE.txt

<!-- Slide number: 101 -->
Loads appear only at approved source points
Transport destinations receive the existing load. Their input positions remain empty until delivery.

| Access point | Role | New load |
| --- | --- | --- |
| INBOUND_OUT | Inbound release | Allowed |
| ASRS_OUT | Retrieval output | Allowed |
| AUTOSTORE_OUT | Order-carton output | Allowed |
| PACKING_IN | Vehicle delivery | Disabled |
| PACKING_OUT | Existing-load handoff | Disabled |
| STINGRAY_IN | Replenishment delivery | Disabled |
| SHIPPING_IN | Shipping staging | Disabled |

1  Reserve stock and source space
WMS allocates quantities. Stations authorize an available output position.
2  Create once and confirm
Simulator resolves the USD asset, uses the marker pose and returns the load binding.
3  Release to transport
WMS records the physical load and submits its movement request to FMS.
Retries reuse request and load IDs. Occupied sources wait for space before releasing another load.
101
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Representative point IDs match the UI reference. These are load access points, not a complete count of vehicle docking or approach markers. Marker coordinates are authored by the artist; load placement and vehicle docking use separate poses. Packing output is a handoff of the same load after an assumed internal packing operation, not permission to create a replacement carton. A source creation failure leaves the allocation pending and must not produce duplicate warehouse stock. Runtime transaction protocol and reconciliation are implementation details to design and test.

<!-- Slide number: 102 -->
Reservations and resource release
Reserve destination capacity before collection. Acquire traffic and docking permissions as execution advances.

| Resource | When acquired | When released |
| --- | --- | --- |
| Vehicle and load claim | Prepare and commit one mission | After reconciled completion or cancellation |
| Destination capacity | Before dispatch to collect | Converts to occupancy after placement |
| Pickup docking area | Before entry into station approach | After vehicle and carried load clear it |
| Traffic zone / narrow passage | Before entry, with available exit space | After full vehicle and load clearance |
| Delivery docking area | Before final alignment and transfer | After vehicle departure |
| Physical receiving slot | Occupied after confirmed placement | When the station confirms the slot is empty |

Stations owns slot capacity. FMS owns traffic and docking-zone grants. Release requires confirmed clearance.
102
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Preparation uses short provisional claims for vehicle, source load and destination capacity. Partial success rolls back before movement. WMS owns the load record; FMS binds its transport assignment. Destination reservation becomes occupancy after delivery and remains consumed until the station clears the slot. Consecutive constrained zones require enough resources to reach the next holding point. Reservation timeout alone does not prove clearance.

<!-- Slide number: 103 -->
Docking and the load-transfer handshake
The vehicle aligns and stops before Stations authorizes a simulated transfer of the same load.

| Pose / check | Meaning |
| --- | --- |
| Approach pose | Normal navigation ends and the final low-speed maneuver begins. |
| Dock pose | Required position and heading of the vehicle reference frame. |
| Load and mount poses | Station placement and vehicle carrying-platform bindings remain distinct. |
| Departure pose | Vehicle clears the interface, often by returning through its approach. |
| Docked confirmation | Position and heading tolerances, stopped condition, settling time and valid access. |
| Transfer confirmation | Correct load ID, station readiness, attachment or placement verified exactly once. |

Docking failure permits bounded retries. An uncertain transfer requires reconciliation before another attempt.
103
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Use approach, dock, load-placement and departure Xforms. The vehicle also has a load-mount pose. Reusable station–vehicle profiles minimize per-point configuration. Simulation checks ground-truth position, heading, stopped speed and settling time. This does not establish real-world docking accuracy. Vehicle movement is continuous, not teleported. Detailed conveyor/lift/contact physics is out of scope. Nav2 docking adapter choice and installed-version compatibility remain implementation checks.

<!-- Slide number: 104 -->
Order cancellation: eligibility and commitment boundaries
Whole-order cancellation remains eligible until any carton enters a trolley or any part of the order dispatches.

| Stage | Cancellation decision | Required action |
| --- | --- | --- |
| Queued / preparation pending | Allow | Cancel pending release and confirm it cannot execute later before freeing reservations. |
| Preparation active, no load released | Allow after reconciliation | Confirm whether source release occurred. A released load needs physical recovery. |
| At source, in transit or at packing | Allow | Resolve active transfers and recover the existing carton through the return flow. |
| Staged at shipping | Allow before dispatch commit | Block dispatch and reserve a compatible return destination. |
| Any order carton loaded into trolley | Reject | Return CANCELLATION_CUTOFF_REACHED. Continue the original order. |
| Any part already dispatched | Reject | Explain that dispatch committed. Post-dispatch returns are outside Phase 1. |

Cancellation accepted first blocks consolidation and dispatch. A committed cutoff rejects a later cancellation.
104
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Proposed POST /api/v1/orders/{order_id}/cancel with {"run_id":"RUN_001","cancellation_id":"CANCEL_1001","reason":"Customer requested cancellation"}. Repeated request returns the recorded result. Atomic coordination decides cancellation versus trolley consolidation or dispatch. If cancellation is accepted first, block new fulfillment/consolidation/dispatch and reconcile outstanding commands. If consolidation or dispatch commits first, reject cancellation without rejecting the order. Phase 1 prepared-trolley membership commit stands for confirmed physical loading. Any carton on trolley rejects whole-order cancellation. Partial-line/order cancellation and post-dispatch customer returns are deferred. Customer rejection text: Your order has been consolidated for dispatch and can no longer be cancelled.
Sources:

<!-- Slide number: 105 -->
Return inventory, cancellation progress and exceptions
Return handling uses separate slot roles and stock status within the order-buffer Stingray.

| Decision | Frozen rule | Completion evidence |
| --- | --- | --- |
| Return versus outbound stock | Dedicated return slot roles and non-orderable inventory status in the order buffer. | Returned cartons never release as new outbound orders. |
| Successful retail restock | Decant accepted quantities and emulate transfer to AutoStore. | Target acceptance recorded once before stock becomes available. |
| Rejected / uncertain contents | Hold in non-orderable quarantine for operator disposition. | Every quantity has a recorded destination or disposition. |
| Full station / vehicle fault | Keep confirmed ownership and required resources. Use approved holding or vehicle recovery. | Capacity or vehicle state reconciled before movement resumes. |
| Completion / retry / reload | Requested, then RecoveryInProgress, then Completed. Persist operations and results. | No duplicate mission, stock credit or load after retry/restart. |

Requested is not completed. WMS closes cancellation only after every affected load and quantity is reconciled.
105
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Cancellation states: Requested, RecoveryInProgress, Completed or Rejected. Blocking reason is separate from state. Order becomes Cancelled only when all associated loads and inventory allocations have confirmed disposition. Quarantine can be a final operator-confirmed disposition but never restores sellable availability; unresolved inspection holds cancellation open. Standard source-only spawning still applies: returning transported cartons are received as existing loads. Emulated Stingray internal representation can hide/store and re-expose one load ID without duplicates. Restocking retirement/stock credit is a durable recoverable transaction. Pause uses simulation time; reload restores and reconciles before action. Each returned carton retains order_id, cancellation_id and SKU quantities.
Sources:

<!-- Slide number: 106 -->
Bulk returns and replenishment abort
Pallets use compatible receiving interfaces. Replenishment abort closes when destination inventory acceptance commits.

| Stage / case | Required behavior | Inventory boundary |
| --- | --- | --- |
| Bulk pallet cancellation | Recover to an approved pallet return / ASRS receiving interface. | Restore availability only after confirmed receiving acceptance. |
| Replenishment queued | Cancel preparation and prevent later source release. | Release allocation after confirmed stop. |
| Released, not collected | Keep at source if supported, or request recovery transport. | WMS records the confirmed source or recovery location. |
| Pallet carried by AGV | Reserve compatible receiving capacity and redirect through FMS. | Keep the load and stock allocated during recovery. |
| Placement / acceptance pending | Resolve transfer and coordinate whether destination can still stop acceptance. | Do not return stock while destination ownership is uncertain. |
| Destination acceptance committed | Reject abort as too late. Any reversal is a new movement request. | Completed replenishment remains recorded. |

WMS approves the recovery destination. FMS chooses a feasible route and retains resources until confirmed clearance.
106
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Phase 1 functional baseline v1.0 frozen on 8 November 2026 from the agreed project discussions. Functional requirements do not establish implementation or measured performance. Protocol names and payload examples are technical design proposals where stated.
Bulk whole-order cancellation is allowed before any dispatch commit and routes pallets to compatible ASRS/pallet receiving, never carton Stingray unless a compatible interface is separately commissioned. For aborted replenishment, WMS chooses original source or another approved system according to load type and inventory ownership. Before release cancel pending preparation. Released/uncollected load may stay as usable source stock if its station supports that state, otherwise recover. Resolve active placement before deciding abort outcome. Atomic abort-versus-destination-acceptance decision blocks acceptance if abort wins, otherwise reject abort as too late. Reversal after acceptance is a new transfer. States: AbortRequested, RecoveryInProgress, Aborted, with direct Aborted possible when no transport required. Exact locations/capacities are commissioning configuration, not invented physical interfaces.
Sources:

<!-- Slide number: 107 -->
Appendix: transportation rules 01–12
Operational requirements for the initial fleet. Numerical limits follow commissioning validation.

| Rule | Subject | Required behavior |
| --- | --- | --- |
| TR-01 | Validated configuration | Block startup for disconnected required routes, unresolved interfaces or incompatible configuration. |
| TR-02 | Direction | Traverse a one-way segment only in its configured direction. |
| TR-03 | Compatibility | Check payload, loaded footprint, clearance and station interface before assignment. |
| TR-04 | Closures | Exclude closed segments and manage vehicles already inside through a controlled closure. |
| TR-05 | Movement limits | Apply the lowest applicable vehicle, load, segment, zone and temporary speed limit. |
| TR-06 | Entry permission | Stop upstream until FMS grants the controlled zone. |
| TR-07 | Zone capacity | Initially admit one vehicle at a time to controlled intersections and narrow corridors. |
| TR-08 | Exit space | Require enough free space to clear the intersection or constrained passage. |
| TR-09 | Two-way access | Either direction is permitted; narrow aisles still admit only one vehicle at a time. |
| TR-10 | Separation | Maintain configured following distance. Disable overtaking initially. |
| TR-11 | Active grants | A higher-priority mission cannot preempt a vehicle already using a traffic zone. |
| TR-12 | Fair queues | Apply bounded aging and FIFO ties without overriding physical limits or occupancy. |

107
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.

<!-- Slide number: 108 -->
Appendix: transportation rules 13–24
Operational requirements for the initial fleet. Numerical limits follow commissioning validation.

| Rule | Subject | Required behavior |
| --- | --- | --- |
| TR-13 | Holding positions | Wait only where the vehicle will not block an intersection, station approach or exit. |
| TR-14 | Full clearance | Release traffic resources after the whole vehicle and load have cleared. |
| TR-15 | Mixed fleet | AGVs and AMRs obey the same traffic authority. AMR replanning stays in permitted space. |
| TR-16 | Obstacles | AGVs wait or use approved alternatives. AMRs avoid only within permitted constraints. |
| TR-17 | Receiving capacity | Secure destination capacity before pickup. Full destinations retain work upstream. |
| TR-18 | Transfer evidence | Require the correct load ID and confirmed attachment or placement, beyond arrival. |
| TR-19 | Load ownership | Faults, retries and cancellation cannot duplicate, lose or silently reassign a carried load. |
| TR-20 | Energy | Check mission energy, travel to a compatible charger and reserve before dispatch. |
| TR-21 | Uncertain state | Timeout, lost feedback or reservation expiry cannot prove occupied space is clear. |
| TR-22 | Reversing | Use only permitted vehicle capabilities, route segments and validated recovery maneuvers. |
| TR-23 | Pause and restart | Retain occupancy and ownership. Reconcile vehicle, load and reservation state before resume. |
| TR-24 | Decision history | Record grants, assignments, waits, releases, overrides, faults and profile revisions. |

108
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.

<!-- Slide number: 109 -->
Appendix: editable parameters 1 of 2
Profiles store defaults and overrides. The UI shows the effective value and its configuration source.

| Group | Editable parameters | Level |
| --- | --- | --- |
| Scenario identity | Name, description, revision, layout and route versions, initial-state reference, seed, duration, warm-up. | Scenario |
| Vehicle compatibility | Class, load types, payload, dimensions, loaded footprint, turning radius, reverse capability, docking interfaces. | Vehicle type / vehicle |
| Route availability | Enabled/closed, start/end nodes, vehicle and load permissions, one-way/two-way, direction, allowed turns. | Route segment |
| Route geometry | Centerline, usable width, height clearance, lateral margin, connectivity, approach and departure poses. | Segment / interface |
| Movement limits | Travel, loaded, turning, docking and reverse speeds; acceleration and deceleration limits. | Vehicle / segment / zone |
| Shared-space capacity | Maximum occupancy, exclusive access, simultaneous opposing traffic, following and overtaking permissions. | Segment / zone |
| Separation and stopping | Following distance and time gap, obstacle slowdown/stop distances, stop-line and release-clearance margins. | Vehicle / zone |
| Traffic admission | Holding-point references and capacity, required exit space, zone groups, entry priority, stop dwell, crossing interlock. | Junction / zone |
| Dispatch | Automatic/manual mode, priority levels, eligibility filters, assignment policy, dispatch interval, reassignment conditions. | Fleet |

Geometry and capability values are validated setup inputs. Profiles cannot override physical incompatibility.
109
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Parameter catalogue covers all agreed rule groups. Use explicit units and valid ranges in the schema. Physical geometry changes require setup validation. Overtaking, opposing passage and automatic reversing remain locked until implemented and validated. Dock profiles also include load/mount bindings, departure pose, transfer duration and charging connection/disconnection time. Battery consumption includes empty/loaded travel, idle and handling. Charging faults include start timeout and no-progress timeout.

<!-- Slide number: 110 -->
Appendix: editable parameters 2 of 2
Profiles store defaults and overrides. The UI shows the effective value and its configuration source.

| Group | Editable parameters | Level |
| --- | --- | --- |
| Queue fairness | Priority ordering, FIFO tie-breaker, aging interval and maximum boost, long-wait alert threshold. | Fleet / zone |
| Route selection | Distance/time weights, congestion and turn/reverse penalties, alternate-route permission, reroute cooldown. | Fleet / vehicle class |
| Station access | Vehicle/load compatibility, point roles, buffer/queue capacity, approach zone, reservation timing, readiness timeout. | Station / access point |
| Docking and transfer | Position/heading tolerances, stopped-speed thresholds, settling time, approach direction/speed, timeouts and retries. | Vehicle–station profile |
| Battery and charging | Initial charge, consumption model, dispatch minimum, reserve, trigger/critical/target levels, rate, charger compatibility and queue. | Vehicle / charger |
| Faults and recovery | Feedback timeout, progress window/distance, blocked timeout, retry limits, deadlock interval, escalation and permitted actions. | Fleet / vehicle |
| Scenario events | Scheduled closure, station outage, vehicle failure, temporary obstacle or crossing; duration and restoration condition. | Scenario |
| Results and acceptance | Measurement interval, mission deadline, wait threshold, violation allowance, completion, throughput and utilization targets. | Scenario |

Thresholds remain configurable assumptions until calibrated. Persist profiles and record every run revision.
110
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. Parameter catalogue covers all agreed rule groups. Use explicit units and valid ranges in the schema. Physical geometry changes require setup validation. Overtaking, opposing passage and automatic reversing remain locked until implemented and validated. Dock profiles also include load/mount bindings, departure pose, transfer duration and charging connection/disconnection time. Battery consumption includes empty/loaded travel, idle and handling. Charging faults include start timeout and no-progress timeout.

<!-- Slide number: 111 -->
Common asset contract: explicit USD properties
warehouse:* is our project namespace. Use standard USD physics properties for physical quantities.

| Property / location | USD type | Required / example |
| --- | --- | --- |
| warehouse:schemaVersion | int | Required on asset root • 1 |
| warehouse:assetTypeId | token | Required on template root • nova_carter_carton |
| warehouse:assetRevision | string | Required on template root • 1.0 |
| warehouse:profileId | token | Required for operational assets • nova_carton_v1 |
| warehouse:instanceId | string | Required on placed robot / equipment • AMR_CT_01; never baked into a reusable template |
| defaultPrim; units; upAxis | USD metadata | Entry prim defined; project stage metre-based and Z-up; source conversions validated |

Each property has one authority. Do not duplicate standard mass, transforms or live stock as custom fields.
111
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Custom attributes created with Usd.Prim.CreateAttribute and custom=true; relationships with CreateRelationship. Schema version defines requiredness and validation. Relationships are USD relationships with target lists, not attribute type arrays. Root template identity inherited into instances; instance IDs authored only on placements. UsdGeom stage units/up-axis are stage metadata. Physical properties use standard schemas.
Sources:
https://openusd.org/release/api/class_usd_prim.html

<!-- Slide number: 112 -->
Robot contract: frames and joint bindings
Relationships point to verified prims. R = required; C = conditional on the robot profile.

| warehouse: property | Type / need | Target or example |
| --- | --- | --- |
| robotClass | token • R | carton_amr \| trolley_amr \| forklift_agv |
| referenceFrame | relationship • R | One Xform defining the vehicle reference frame (+X forward, +Y left, +Z up). |
| loadMount | relationship • R | One Xform defining the carried-load mount on the platform / forks. |
| driveJoints | relationship • R | Target list of actual driven wheel joints. |
| steeringJoints | relationship • C | Steering joint targets for a steered vehicle; absent for differential drive. |
| handlingJoints | relationship • C | Lift / handling joints when modeled; simplified attachment must be declared in the profile. |
| navigationSensors | relationship • C | Selected navigation sensors required by the profile; validate sensor-frame bindings. |

A valid prim path is insufficient: target type, axis, units, articulation and frame conversion must also match.
112
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
All property names on this slide use the warehouse: prefix. R means required; C means conditional on the declared robot profile. A multi-target USD relationship is not a typed relationship-array attribute. Robot reference convention is +X forward, +Y left, +Z up; fixed conversions preserve native frames.
Sources:
https://openusd.org/release/api/class_usd_prim.html

<!-- Slide number: 113 -->
Robot acceptance: measurable evidence per revision
Artist and robotics developer sign off the customized robot together.

| Gate | Pass condition / required evidence | Owner |
| --- | --- | --- |
| Discover + initialize | Exactly one unique instance; dependencies and required relationships resolve; articulation and joints initialize. | Simulator + robotics |
| Track + steer | Empty and loaded path error, steering angle / rate and minimum turn meet the commissioned profile. | Robotics |
| Stop + hold | Measured stopping envelope fits the reserved corridor; stop before every ungranted boundary. | Robotics + FMS |
| Carry + clear | Correct empty / loaded footprint; no unacceptable obstacle or floor penetration; swept clearance proven. | Robotics + artist |
| Dock + transfer | Docking tolerance and zero-motion hold confirmed; attachment / placement is a separate confirmation. | Vehicles + Stations |
| Reload + recover | Saved identity restored; no duplicate registration, stale command replay or unexplained load ownership. | Simulator + Vehicles |

Thresholds are mandatory profile inputs. Unassigned tolerances or missing test evidence block acceptance.
113
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Profile numeric values must be assigned before acceptance. Record the configured threshold, measured result, test scene, asset/controller versions and owner. Passing visual inspection does not prove navigation or traffic safety. Ground-truth pose feedback for guided AGVs is a declared simulation simplification.
Sources:

<!-- Slide number: 114 -->
Load and SKU contract: geometry is reusable
The catalog chooses a visual template; WMS owns the SKU contents and stock quantities.

| warehouse: property / record | Type / need | Meaning and example |
| --- | --- | --- |
| loadClass | token • required | carton \| pallet \| trolley |
| placementFrame | relationship • required | One Xform aligned with station LoadPose at source release / delivery. |
| attachmentFrame | relationship • required | One Xform aligned with robot LoadMount during carrying. |
| skuId | string • conditional | Only when geometry is SKU-specific; reusable generic loads omit this. |
| loadId | string • runtime only | Assigned once at release, e.g. CARTON_1001; preserve across all movements. |
| Catalog / inventory row | CSV record • WMS | SKU + pack type → assetTypeId / variant; quantity + location remain WMS data. |

Open carton → closed carton changes appearance; load ID, pose and WMS contents remain continuous.
114
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Property names carry warehouse: prefix. Load templates inherit common schemaVersion, assetTypeId, assetRevision and profileId. Runtime loadId is assigned by WMS and bound by Simulator at release; it is not authored by the artist. SKU ID is optional only for SKU-specific visuals. Catalog may map many SKUs to one carton/pallet template.
Sources:
https://openusd.org/release/api/class_usd_prim.html

<!-- Slide number: 115 -->
Load acceptance: one load through the whole journey
Source-only spawning and stable frames prevent duplicate inventory and placement errors.

| Asset class | Artist delivers | Acceptance evidence |
| --- | --- | --- |
| Carton | Open / closed variants; stable root and frames; support face and outer dimensions. | Same ID across packing; collision geometry valid in both states; no second carton at destination. |
| Pallet load | Fork-pocket geometry, entry direction, placement and attachment frames. | Actual fork approach fits; loaded height / turning envelope fits vehicle, route and station. |
| Loaded trolley | Underside lift interface, wheel and frame clearance, representative contents. | iw.hub fits and carries; no ground penetration; no towing or duplicated upstream cartons. |
| SKU visual | Reusable mesh / variant only when visual distinction is useful. | Catalog mapping resolves; stock quantities and active orders are absent from artist USD. |
| All movable loads | Standard collision / physical data plus declared handling profile. | Spawn → pickup → loaded travel → placement preserves one identity and one physical representation. |

AutoStore releases CARTON_1001 once. Packing receives that carton; it does not spawn another copy.
115
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
A load appearance variant may change geometry but must preserve its business identity and valid interface frames. Physical mass and dimensions are sourced or explicitly assumed. Loaded trolley is a single aggregate representation in Phase 1. Trolley contents must be reconciled before Phase 2 individual-carton aggregation.
Sources:

<!-- Slide number: 116 -->
Station and access-point contract
All fields below use warehouse:. R = required; C = conditional. Empty Xforms carry the poses.

| Property / authored on | Type / need | Binding rule |
| --- | --- | --- |
| stationId; stationType • station | string; token • R | Unique physical station identity and role, e.g. PACK_01 / packing. |
| accessPoints • station | relationship • R | Targets the station’s configured access-point roots. |
| accessPointId; slotId • point | string; string • R | Stable access interface and physical capacity slot. Shared slot IDs mean shared occupancy. |
| roles • point | token[] • R | Approved capabilities: source_release, pickup, delivery or charge. |
| station; trafficZone • point | relationships • R | Parent station plus controlled docking / traffic zone. |
| loadPose; approachPose; departurePose | relationships • C | Target non-rendering Xforms required by the operation profile. |
| dockPoses • point; connectionFrame • charger | relationships • R / C | Dock-pose records per supported vehicle profile; charging connection marker when applicable. |

The shared profileId supplies compatibility, operation timing, tolerances and charging parameters.
116
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Names use warehouse: prefix. Stations own readiness, capacity and current slot state; FMS owns shared-zone permissions. Station bindings are scene-specific in the warehouse layer. R means required; C means conditional. Charging relationship identifies a connection marker, not proof of electrical contact.
Sources:
https://openusd.org/release/api/class_usd_prim.html

<!-- Slide number: 117 -->
Station and charger acceptance
Pose correctness is necessary; capacity, transfer authorization and clearance still require Stations.

| Gate | Pass condition | Evidence / owner |
| --- | --- | --- |
| Marker + binding integrity | Unique IDs; all required Xforms and profiles resolve; guide visuals absent from obstacle maps. | Validator report • Simulator |
| Pose fit for each profile | Actual customized robot aligns to load interface; approach, dock and departure sweep remain feasible. | Scene views + maneuver test • artist / robotics |
| Capacity + source policy | One owner per physical slot; spawn only at approved source roles; occupied output queues release. | Competing request test • Stations |
| Transfer continuity | Docked / stopped → authorized transfer → confirmed attach / place; no copy created. | Event trace + scene state • Stations / Simulator |
| Clearance + fault hold | Release only after full vehicle / load clearance; ambiguous state blocks reuse. | Interrupted transfer + recovery test • FMS / Stations |
| Charging | Compatible connection confirmed before charge state; disconnect / fault halts simulated charging. | Charge / interrupt / depart test • Stations / Vehicles |

Translation and rotation describe the interface. They do not replace occupancy or operation management.
117
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Marker guides are non-colliding and excluded from map generation. FMS zone grant and Stations slot reservation are distinct. Receiving capacity is reserved before collection. A station timeout is not evidence of transfer or clearance. Charging is emulated only after a confirmed connection, with power / rate behavior in the approved profile.
Sources:

<!-- Slide number: 118 -->
Route contract: one source drives graph and guides
Draw / import routes in warehouse.simulator; FMS consumes the validated graph. Fields below use warehouse:.

| Authored record | Explicit project fields | Validation / acceptance |
| --- | --- | --- |
| Network / node | routeRevision: string; nodeId: string; node Xform pose | Stable IDs; snap connectivity; station approaches reachable. |
| Edge connectivity | edgeId: string; fromNode / toNode: relationships | No dangling endpoints; permitted turns considered in route search. |
| Edge behavior | direction: token; profileId: token; geometry: relationship | One-way / two-way, compatible vehicles, width and limits resolve from profile. |
| Zone / resource | zoneId: string; profileId: token; edge resources: relationship | Intersecting passages share conflict resources; narrow aisle uses one resource in both directions. |
| Helper visuals | Generated guide mesh + arrows from authoritative route data | Direction and color agree; guide mesh is non-colliding and excluded from occupancy maps. |

Publish only after loaded swept-clearance, steering, exit-space and station-reachability checks pass.
118
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Project custom route schema baseline. Route root carries warehouse:routeRevision string. Node prims have nodeId string and Xform pose. Edge prims carry edgeId string, fromNode / toNode relationships, direction token, profileId token, geometry relationship to a curve, and resources relationship to zone prims. Zone prims carry zoneId string and profileId token. Width/speed and vehicle compatibility live in profiles, avoiding duplicate fields. Helpers generate colored meshes; meshes are not graph authority.
Sources:

<!-- Slide number: 119 -->
Environment acceptance: the map must match the world
Commission with actual loaded envelopes. Project fields below use warehouse:; units and axes use USD metadata.

| Deliverable | Explicit convention / binding | Acceptance evidence |
| --- | --- | --- |
| Layout identity | layoutId: string; layoutRevision: string; mapProfileId: token | USD layout and generated map cite the same reviewed revision. |
| Coordinates | Metres, Z-up project stage; origin and floor elevation defined | Known landmarks align in USD and occupancy map after frame conversion. |
| Collision geometry | Separate visual meshes and useful obstacle proxies | Floors, racks and protrusions constrain vehicles as intended; guide geometry excluded. |
| Loaded clearance | Overhead, side and under-load clearances considered | Worst supported footprint and height pass required station / route maneuvers. |
| Package portability | Stable default prim, relative / resolvable dependencies and preserved upstream source | Clean receiving workstation opens USD with all textures and references. |
| Performance inputs | Record mesh / texture budgets, physics and selected sensor costs | Representative full scene measured before numeric budgets are accepted. |

A 2D occupancy map supports route authoring; it cannot prove overhead clearance or vehicle turning feasibility.
119
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Environment root uses project warehouse:layoutId string, warehouse:layoutRevision string and warehouse:mapProfileId token. Stage units and up-axis remain standard USD metadata. Map profile records map URI, resolution, origin and frame transform. Robot physical dimensions are measured after composition. Nonuniform scaling of articulated robots is not an acceptable substitute for revalidation.
Sources:

<!-- Slide number: 120 -->
FMS acceptance and implementation handover
Technical design is specified. Acceptance requires execution evidence from the five-vehicle fleet.
01  Assignment and energy
05  Fault and cancellation
Only eligible vehicles accept work. One active transport per vehicle. Energy-infeasible missions remain queued.
Exercise blocked routes, docking failure, lost feedback, destination failure and cancellation during transfer.
02  Traffic and docking
06  Restart and stale events
No conflicting zone grants or unauthorized entry. Confirm alignment and transfer separately.
Restore a consistent run or hold recovery. Reject obsolete commands and duplicate transfer events.
03  Load and resource consistency
07  Scenario comparison
No duplicate pickup, delivery or inventory effect. Clear full vehicle/load before releasing occupied zones.
Replay equal demand and initial state across rule profiles. Record waits, outcomes and decision reasons.
04  Charging and availability
08  Implementation and calibration
One vehicle per charging position. Charge only after confirmation and return to service after departure.
Implement contracts, refine UI wireframes, calibrate limits and controller adapters; test on agreed hardware.
Recommended build order: one mission, shared traffic, charging, exception recovery, then full-fleet qualification.
120
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 2 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending. All statements are acceptance targets, not measured results. Initial performance limits depend on final vehicle assets, hardware and workload. Handover includes interface schemas, scenario/profile schemas, docking adapter selection, UI wireframes, numerical limits, checkpoint transaction protocol, tests and operating guide. Capture throughput, completion time, distance, queue/blocked time, utilization, charging and recovery events. Existing 11 setup prototype checks do not validate FMS.

<!-- Slide number: 121 -->
Vehicles: acceptance contract
Pass with traceable movement, control authority and load state across all three vehicle types.

| Test | Pass condition |
| --- | --- |
| Empty and loaded motion | All fleet types respect capability limits, permitted routes and loaded clearances. |
| Obstacles and restricted zones | Obstacle reaction is observable; no ungranted or prohibited zone entry. |
| Dock, transfer and depart | Separate confirmations; same load ID; zone released only after full clearance. |
| Localization, communications and restart | Controlled hold; stale commands never restart; scene and controller state reconcile. |
| Retries and competing controllers | Duplicate commands do not re-execute; only one controller can own the vehicle. |
| Commissioning and reset | Handover resolves active work; reset restores matching pose, controller and load state. |

Evidence: command traces, pose records, controller authority, traffic grants and before/after load bindings.
121
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  Functional scope is frozen. Exact numerical tolerances, timeouts, stopping limits, hardware requirements and measured performance are not approved by this slide; define and prove them in technical design and implementation.

<!-- Slide number: 122 -->
Stations: acceptance contract
Prove capacity, load identity and operation state remain correct across normal and interrupted work.

| Test | Pass condition |
| --- | --- |
| Contended slot or shared dock | Only the valid owner proceeds; competing work queues without double occupancy. |
| Wrong identity or duplicate confirmation | Wrong vehicle/load rejected; repeated confirmation causes no second state change. |
| Blocked packing output | Carton stays at its current location; no duplicate asset or inventory transaction. |
| Storage acceptance and shipping dispatch | Stock/order and scene state agree before the slot is freed. |
| Fault, transfer interruption and reload | Elapsed timer and ownership persist; unknown occupancy requires reconciliation. |
| Charging and saved configuration | No charge without connection; departure clears bay; bindings reload without setup repetition. |

Evidence: slot/reservation history, transfer IDs, load bindings, stock transactions, timers and charger state.
122
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
Source: agreed project discussion through 3 November 2026. Functional design baseline for a five-vehicle simulated fleet. Implementation and measured validation remain pending.  This acceptance contract is the functional baseline, not evidence of an implemented station controller. Exercise faults both before and after physical attachment/placement to detect duplicate or missing commits.

<!-- Slide number: 123 -->
Handover evidence and final acceptance gates
Record Pass, Fail or Not applicable with an owner and evidence for every asset revision.

| Gate | Evidence attached to the asset revision | Sign-off |
| --- | --- | --- |
| Package + geometry | Source / usage record, entry USD, dependency list, thumbnail and dimension views. | Artist |
| Bindings + physics | Schema report; marker, joint, collision and sensor-frame review. | Simulator + robotics |
| Operational maneuver | Drive, stop, loaded turn, dock, attach, place and depart recordings with thresholds and results. | Robotics + Stations |
| Journey + traffic | Stable load identity; conflicting-zone and blocked-destination tests; interrupted-transfer recovery. | WMS + FMS + Stations |
| Persistence | Reload and duplication tests; saved setup and runtime reconciliation trace. | Simulator + domain owners |
| Five-vehicle performance | Target hardware, scene / asset versions, sensor rates, physics timing, CPU/GPU/VRAM and agreed KPI results. | Technical lead |

Requirements are frozen here. Each asset remains Pending until its evidence and profile thresholds are complete.
123
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
Freeze the requirements, not untested results. Handover record includes asset type/revision, source URI and usage terms, upstream version, entry USD, dependencies/layers/variants, units/axes, dimensions, frame/joint bindings, supported profiles, known limitations, test scene and validation report. Numeric KPI targets and hardware specification must be agreed before fleet-performance acceptance.
Sources:

<!-- Slide number: 124 -->
Reference: functional delivery milestones
These functional milestones are verified within the four implementation phases shown in the main walkthrough.

| Milestone | Demonstrable outcome |
| --- | --- |
| 1 Environment and source release | Validated routes and access points, CSV stock, prepared USD mapping and one load created at its source. |
| 2 One complete retail journey | AutoStore output, AMR navigation, confirmed docking and transfer, emulated packing, then shipping delivery. |
| 3 Customer ordering and bulk | Retail / bulk storefront checkout, persisted WMS orders and compatible-load transport. |
| 4 Concurrent warehouse operation | Five-vehicle traffic, station queues, charging and concurrent retail, bulk, replenishment and trolley movements. |
| 5 Recovery and handover | Reload / fault tests, inventory reconciliation, performance qualification and operating guidance. |

Existing prototype evidence
Next engineering deliverable
11 checks covered earlier discovery and inventory persistence. They do not validate the newly frozen source-spawning journeys.
Update the working example to create its carton at an approved source, then demonstrate transport of that same load.
124
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
User-approved functional freeze on 1 November 2026. This is a proposed build sequence, not a dated delivery commitment. Existing Warehouse_Setup_Working_Example.zip had 11 successful standalone OpenUSD/SQLite checks but used a pre-existing carton and a reservation-only demonstration. It must be revised for source-driven spawning; its native Isaac Sim UI was not executed in the build environment. Full storefront, WMS, stations, fleet transport and recovery remain to be implemented and tested. These limitations are intentionally visible so the receiving team does not mistake design references for production software.
Update 3 November 2026: The five rows are implementation milestones inside the current Phase 1 scope, not five additional project phases and not an FMS-only roadmap. FMS build sequence and qualification are summarized on slide 106.

<!-- Slide number: 125 -->
Phase 2 boundary: Unbox carton-to-trolley transfer
Phase 1 starts with a prepared loaded trolley; the future sorter is a separate commissioning workstream.
Confirm before modeling
Define before implementation
Exact Unbox robot and approved asset / CAD source.

Parcel envelope, transfer mechanism and operating height.

Order-buffer induction and destination trolley geometry.

Control interface, sensor requirements and traffic interaction.
Carton ownership from buffer to trolley.

Per-carton placement and trolley capacity confirmation.

Reconcile individual cartons before aggregate trolley representation.

Recovery for blocked trolley, failed transfer and ambiguous placement.
Phase 1 fleet remains 2 carton AMRs + 1 trolley AMR + 2 forklift AGVs.
125
Warehouse Simulator   /   Technical reference   /   Phase 1 baseline v1.0

### Notes:
AMR Navigation Sim. Agreed asset-preparation design baseline. These are acceptance requirements, not evidence of a tested implementation. All tables and diagrams on this slide are editable PowerPoint objects.
The published UnboxSort description is not proof of a compatible trolley transfer mechanism or an available simulation-ready USD asset. Do not assume OEM integration or asset access. Phase 2 adds carton-level handoff and aggregation requirements before replacing the prepared-trolley assumption.
Sources:
https://unboxrobotics.com/solutions-unbox-sort
