# Warehouse simulation, Version 8: slide text (owner photos)

Transcribed from the owner's photos of the "Warehouse simulation / Version 8" deck, received 2026-12-21 (slides 02–27; 02 and 03 sent last).
The owner made these slides part of the primary source of truth together with `architecture_deck_text.md`. Diagrams are described in
words; read positions are approximate (the photos are taken at an angle). Coordinates: X east along the south wall (0–230 m), Y north
(0–140 m), all dock faces at Y = 0.

<!-- Slide number: 02 -->
Phase 1: AGV and AMR simulation
The complete warehouse remains the target. Vehicle behaviour is the first working release.
First demonstration: one pallet AGV, one carton AMR, one trolley AMR.
Pickup, navigate, deliver and return. Then add mixed-fleet coordination, charging and disruptions.
Equipment provides meaningful work: timed material sources and destinations; finite buffers and inventory counters; ready, busy and
fault states; transfer requests and acknowledgements.
A full destination blocks delivery. An unavailable load blocks pickup.
Candidate scale for later testing: 12 pallet AGVs, 10 carton AMRs and 3 trolley AMRs. Fleet sizing follows validation.

<!-- Slide number: 03 -->
Design basis and current status
Functional flows are agreed. Numerical values remain traceable simulation assumptions.
| Agreed concept | Design baseline 1 | To validate during implementation |
| --- | --- | --- |
| South-facing inbound and outbound docks | 230 × 140 m interior, 32,200 m² | Loaded swept paths and approach poses |
| Storage Stingray before decanting | 600 order cartons/hour | SKU mix, process variation and sustained throughput |
| ASRS supplies replenishment and bulk dispatch | 6 decanting, 12 picking, 6 packing positions | Actual asset geometry and transfer timing |
| Human picking with empty-carton conveyor | 12 AGVs, 10 carton AMRs, 3 trolley AMRs | Fleet size and mission cycle times |
| Maintenance access to every system | 3 + 3 + 1 charging positions | Battery runtime, charging queues and route conflicts |
Modular building, docks and trailers are fixed simulation assets. Building engineering and electrical simulation stay outside scope.

<!-- Slide number: 04 -->
Warehouse master layout: Version 8
Six equipment footprints remain. Larger operating areas preserve the transport and service networks.
230 × 140 m. 32,200 m² interior. All dock faces at Y = 0.
Legend: blue AGV forklifts; purple Carton AMRs; orange Trolley AMRs; green Conveyors; red Footpaths.
6 m AGV main spines · 4 m AMR corridors · 3 m handoff spurs · 2 m footpaths.
Solid blocks retain equipment footprints. Dashed blocks show proposed allowances. Routes and service access remain editable.

Diagram, west to east, south to north:
- Truck docks on the south wall: D1, D2, D3 (west, X ≈ 20–40, below Z01 Inbound), D4 (X ≈ 150), D5 (X ≈ 205, trolley dispatch).
- West: Z01 Inbound (south-west, dashed), Z03 Pallet processing 70 × 36 m (solid, above Z01), Z15 (dashed strip above Z03 with junction
  J2 at its west end and holding H2 at its east end), Z02 ASRS (solid, north-west).
- Middle: Z18 Stingray (storage, solid, north, east of ASRS), Z05 (small dashed, below Z18) with conveyor point C1 at the north-east
  corner of Z03, Z06 Decanting (solid, east of Z03), Z19 and Z20 (dashed, south, east of Z01), junction J1 (near Z19 on the south spine).
- North centre: Z07 AutoStore (solid), Z22 (dashed, west of Z07), Z08 (dashed, south of Z07; the picking area) with conveyor point C2 at
  its west end, Z16 (dashed, east of Z07), Z21 (dashed, below Z16), Z09 (dashed, east of Z21), holding H1 (below Z21).
- East: Z10 Order Stingray (solid), Z11 (dashed, below Z10), Z12 (dashed, south centre), Z13 (dashed, south, with junction J3 at
  X ≈ 140), Z14 (dashed, south-east, inside the orange trolley loop), Z17 (dashed, north-east corner).
- Blue AGV network: a south spine just inside the south wall from the west wall to about X = 180, with branches down to D1, D2, D3 and
  D4; a loop around Z03; a spine along Z15 from J2 to H2 with a spur up to the ASRS south face; spurs into Z01; at J3 a branch north to
  Z13 and Z12.
- Purple carton-AMR corridor: along the south face of Z07/Z08 from C2 east to Z09, with spurs up to the pick ports and to Z16, Z21, H1.
- Orange trolley-AMR network: a loop around Z14 connected to D5, Z11 and north along the east wall to Z17.
- Green conveyors: from Z18 Stingray via Z05/C1 to Z06 Decanting; from C2 (Z08) south and east to Z12 and to Z10 Order Stingray; Z10
  to Z09.
- Red footpaths: perimeter walkway and internal service spines, with circles (service gates) at equipment faces.

<!-- Slide (unnumbered, Version 8): layout with asset views -->
The slide 04 layout beside a dark panel of five equipment models seen from above (rack and conveyor blocks).

<!-- Slide number: 05 -->
Equipment footprint and height schedule
Six main equipment footprints total 6,947.75 m² before operating and circulation space.
| System | Placed footprint (m) | Height basis (m) | Area (m²) |
| --- | --- | --- | --- |
| Pallet ASRS | 50 × 19.5 | 18.5 supplied | 975 |
| Combined pallet processing | 70 × 36 | 3.5 supplied | 2,520 |
| Decanting | 42.5 × 19.5 | 2 supplied | 828.75 |
| AutoStore | 32 × 25 | ~5.5 grid, 7.8 allowance* | 800 |
| Storage Stingray | 32 × 28.5 | 17 supplied | 912 |
| Order-buffer Stingray | 32 × 28.5 | 17 supplied | 912 |
*AutoStore vertical scale replaces 20 m. The 7.8 m envelope is a planning assumption, subject to the chosen bin and robot configuration.

<!-- Slide number: 06 -->
Proposed 3D asset changes
The operating areas change most. The six main equipment footprints remain intact.
| Area | Version 8 change | Phase 1 representation |
| --- | --- | --- |
| AutoStore and picking | 12 picking + 4 replenishment ports | Port faces, stop poses and carton queues |
| Decanting and pallet processing | 6 decant stations, 2 depalletizers, 1 rebuild cell | Static geometry with timed process logic |
| Packing | 6 stations within 24 × 12 m | Accept, process and release cartons |
| Storage and order Stingrays | Lower conveyors and 2 lift interfaces each | Entry/exit buffers and timed inventory |
| Outbound staging | 22 pallets, 30 staged trolleys, 12 sort positions | Visible loads and reserved transfer slots |
| Charging and holding | 3 AGV + 3 carton-AMR + 1 trolley charger | Occupancy, charging and return-to-work logic |
| All interfaces | Sensors, finite queues and service access | Load IDs, ready states and transfer acknowledgements |
Internal operator aisles, individual buffer slots and docking envelopes are detailed during Step 1A.

<!-- Slide number: 07 -->
Pallet-AGV route network
Guided routes connect receiving, storage, processing and pallet dispatch.
- 6 m main spines: south frontage and ASRS approach.
- 4 m circulation: processing loop with 3 m handoff spurs.
- Shared route controls: reserve intersections and truck-entry zones before movement.
- Off-route waiting: use H2, buffer slots and the three Z15 chargers.
Core transport includes ASRS replenishment and direct bulk dispatch. Loaded footprints determine the final route permissions.
Diagram: the blue network of slide 04 alone (south spine with D1–D4 branches, loop around Z03, Z15 spine J2–H2 with the ASRS spur,
Z01 spurs, J1, the J3 branch north to Z13 and Z12). D5 has no AGV route.

<!-- Slide number: 08 -->
Carton-AMR routes and station interfaces
Four-carton batches connect 12 picking positions to six packing stations.
- 4 m main corridor: 3 m spurs serve batch pickup and holding.
- Four-carton carriers: 150 batch deliveries/hour at 600 cartons/hour.
- Pickup and delivery: reserve packing capacity before dispatch.
- Charging and access: three Z16 bays. Controlled footpath crossings.
Shown station modules are proposed geometry. Batch consolidation and per-port access remain Step 1A details.
Diagram: AutoStore with replenishment ports R1–R4 on its west face and 12 pick ports along its south face; "3 chargers" (Z16) and
"Empty cartons" (Z21) east of AutoStore; "6 packing stations" K1–K6 further east (Z09); "H1 holding" south. The purple corridor runs
west–east below the pick ports from C2 to the packing stations, with a spur to each pick-port group, a branch north to the chargers and
a branch south to H1. Red footpaths cross it at controlled crossings.

<!-- Slide number: 09 -->
Trolley-AMR route network
The east-side loop serves destination sorting, trolley staging, loading and charging.
- 4 m circulation: dedicated dispatch loop and east charging route.
- 3 m handoff spurs: exclusive access to sorting, buffer and truck.
- 18 service cycles/hour: each cycle includes staged delivery, loading and empty return.
- 42 physical trolleys: 12 sort positions, 18 full staging and 12 empty spares.
Three AMRs and one charger are candidate resources. The complete coupled footprint determines turning and stopping behaviour.
Diagram: Z11 "12 destinations, 24 × 12 m" above Z14 "30 trolleys, 20 × 16 m"; an orange loop around Z14 with spurs to Z11, to D5 below,
and a route north along the east side to the Z17 charger.

<!-- Slide number: 10 -->
Pedestrian and maintenance access
A continuous 2 m network connects every operating zone, charger and support area.
- Connected access: perimeter walkways and internal service spines.
- Service gates: circles identify designated access points at equipment faces.
- Controlled crossings: vehicle or conveyor motion pauses before pedestrian entry.
- Maintenance scenario: close the affected zone, perform the visit, then release after checks.
Footpath widths and gates are simulation allowances. Internal service clearance and individual station access remain to be detailed.

<!-- Slide number: 11 -->
Phase 1 technical architecture
Isaac Sim supplies the physical environment. Fleet logic coordinates transport and timed equipment.
- Scenario source (loads and events) → Fleet and execution manager (missions, reservations, charging) → Timed equipment (inventory and
  finite buffers).
- Fleet and execution manager → Guided AGV controller (route graph and docking) and AMR navigation (ROS 2 Nav2 and docking).
- Both exchange ROS 2 messages (commands and feedback) with NVIDIA Isaac Sim and the OpenUSD warehouse (robots, colliders, sensors,
  loads and the ROS 2 bridge).
- Monitoring and event log: vehicle state, missions, queues, throughput, delays and SOC.
- One namespace per robot. Shared clock, TF and odometry. Sensor feedback and loaded footprint.

<!-- Slide number: 12 -->
Phase 1 implementation sequence
Each step has a completion check before fleet scale increases.
| Step | Working capability | Completion check |
| --- | --- | --- |
| 1A Environment and interfaces | Colliders, map, route graph, poses, holding bays and chargers | Every required source and destination is reachable |
| 1B One vehicle of each type | Pickup, guided/autonomous travel, drop-off and return | All three vehicle types complete a full transport cycle |
| 1C Small mixed fleet | Assignment, reservations, finite buffers and coordinated traffic | Conflicting missions finish without collision or unresolved deadlock |
| 1D Charging and disruptions | SOC, charger queues, blocked routes and pedestrian crossings | Vehicles wait, reroute, recover or charge from known states |
| 1E Fleet sizing | 50%, 100% and 150% demand with candidate fleet counts | Compare throughput, delay, congestion and charger demand |
Begin with three vehicles total. Detailed equipment mechanics and individual-item physics enter later phases.

<!-- Slide number: 13 -->
Phase 1 equipment behaviour
Timed models preserve real constraints while internal mechanisms remain simplified.
| System | Initial representation | Constraint retained |
| --- | --- | --- |
| ASRS and pallet processing | Pallet counters, ready signals and timed retrieval/processing | Finite entry/exit queues and destination reservation |
| Storage Stingray and decanting | Replenishment delay and material counters | Available carton, bin and downstream slot |
| AutoStore and picking | Timed completed-carton production | Order/SKU allocation and 8-carton output queue per port |
| Packing and order Stingray | Acceptance delay, order queue and release rules | 120-carton input, 60 output and buffer limit |
| Palletizer and destination sorting | Accumulate 40 cartons/pallet or 20/trolley | Correct destination, free pallet/trolley and removal request |
| Trucks and charging | Scheduled dock availability and SOC update | Load positions, exclusive entry and charger occupancy |
Backpressure is mandatory: a full receiver blocks delivery and a missing source load blocks pickup.

<!-- Slide number: 14 -->
Common transfer handshake
A destination reservation precedes motion and a receipt confirmation closes the transfer.
1 Request (load and destination) → 2 Reserve (destination + route) → 3 Dispatch (vehicle or conveyor) → 4 Arrive (align + interlock)
→ 5 Transfer (confirm receipt) → 6 Commit (location + release).
Transfer ID + load ID + source + destination + status + event time.
Timeout or mismatch holds the mission for reconciliation. A repeated message must not create a second physical transfer.

<!-- Slide number: 15 -->
Fleet assignment and traffic rules
Dispatch decisions use compatibility, readiness and the cost of blocking downstream flow.
1. Filter eligible vehicles: match payload, load interface, route permissions and energy required to finish the mission.
2. Rank feasible missions: test dispatch cutoff urgency, threatened buffer overflow, station starvation and travel time.
3. Reserve resources: reserve destination capacity, intersections and constrained aisle or truck-entry zones.
4. Prevent gridlock: hold outside busy stations. Use a consistent reservation order and reconcile occupancy before releasing expired
   reservations.
5. Manage charging: reserve chargers, stagger charge starts and maintain energy for completion plus recovery.
6. Recover explicitly: stop affected missions, reconcile load position and resume only from a known transfer state.

<!-- Slide number: 16 -->
Candidate fleet and motion settings
These counts are arithmetic starting points for Step 1E, before route and congestion validation.
| Fleet | Load / demand | Complete cycle | Candidate | Arithmetic capacity |
| --- | --- | --- | --- | --- |
| Pallet AGV | 1 pallet, 91 core missions/h | 4 min | 12 | 135 missions/h |
| Carton AMR | 4 cartons, 150 batches/h | 2.5 min | 10 | 180 batches/h |
| Trolley AMR | 1 trolley, 18 service cycles/h | 5 min | 3 | 27 service cycles/h |
| Motion setting | Pallet AGV | Carton AMR | Trolley AMR |
| --- | --- | --- | --- |
| Loaded / unloaded speed | 1.2 / 1.5 m/s | 1.2 / 1.5 m/s | 1.0 / 1.2 m/s |
| Acceleration | 0.3 m/s² | 0.5 m/s² | 0.3 m/s² |
| Docking approach | 0.2 m/s | 0.2 m/s | 0.2 m/s |
Cycle estimates include travel, docking, handling, waiting and empty repositioning. Additional empty-pallet missions remain to be sized.

<!-- Slide number: 17 -->
Charging and battery behaviour
Seven bays support the candidate fleets through a configurable SOC model.
| Fleet | Bays | Runtime assumption | Recharge 20–80% |
| --- | --- | --- | --- |
| Pallet AGV at Z15 | 3 | 8 h across charge window | 90 min |
| Carton AMR at Z16 | 3 | 6 h across charge window | 90 min |
| Trolley AMR at Z17 | 1 | 6 h across charge window | 90 min |
- Charge request: idle vehicles request a charger below 30% SOC.
- Return to work: normally release the vehicle at 80% SOC.
- Mission eligibility: below 20% SOC, assign no new transport work.
- Energy reserve: require enough energy for the task and charger travel.
Each charger accepts one compatible vehicle. Track occupancy, waiting time and charging availability.

<!-- Slide number: 18 -->
Failure propagation and recovery
Control rules localize faults and preserve a trustworthy load location.
| Event | Immediate response | Upstream effect | Recovery condition |
| --- | --- | --- | --- |
| Packing unavailable | Hold pickup releases or use reserved H1 capacity | Picking waits when H1 is full | Packing ready, carton IDs reconciled |
| Order buffer full | Stop further packing discharge | Packing and picking release slow down | Free slot confirmed before restart |
| Trolley absent / full | Close affected destination at Unbox | Hold relevant cartons in Z10 | Correct empty trolley accepted |
| Truck / dock unavailable | Stop entry, retain loads in assigned staging | Throttle branch when staging fills | Dock and trailer ready, load plan valid |
| Robot fault / lost link | Hold resources and affected traffic safely | Dependent missions wait or reroute | Vehicle and load location reconciled |
| Transfer ID mismatch | Quarantine the transfer state for review | No inventory commit or blind retry | Source, receiver and physical load agree |
Exception staging, fault-recovery access and manual intervention procedures still need physical allocation.

<!-- Slide number: 19 -->
Scenario tests and acceptance evidence
Validate correctness first, then measure performance over an 8-hour operating period.
| Scenario | Test condition | Evidence |
| --- | --- | --- |
| Normal / low / peak demand | 50%, 100%, 150% of 600 cartons/hour | Throughput, backlog, average and P95 completion time |
| Inbound burst / outbound wave | Truck batches and dispatch release peaks | Buffer occupancy, mission waits and missed cutoffs |
| Blocked route / crossing | Obstacle or maintenance pedestrian entry | Stop, reroute, crossing delay and eventual recovery |
| Equipment or dock unavailable | Timed outage and full destination buffer | Backpressure, lost work and recovery duration |
| Vehicle / charger unavailable | Robot fault or one charger disabled | Rescheduled missions, SOC and charging queues |
| Repeated / delayed messages | Duplicate and delayed transfer acknowledgements | No duplicate moves, orphan loads or inconsistent inventory |
Required invariants: no collision, buffer overflow, conflicting reservation, duplicate transfer or unresolved deadlock in the test run.

<!-- Slide number: 20 -->
Phased implementation roadmap
The master design stays intact while model detail increases.
| Phase | Scope | Outcome |
| --- | --- | --- |
| 1 Navigation and fleet management | AGVs, AMRs, missions, traffic, logical loads, charging and timed equipment | Working mixed-fleet transport demonstration |
| 2 Material-flow simulation | Individual pallets/cartons/trolleys, conveyors, inventory and replenishment | End-to-end material balance and release logic |
| 3 Equipment and workforce behaviour | ASRS and Stingray mechanisms, AutoStore, operators and station timing | Resource contention, staffing and internal process effects |
| 4 Integrated optimization | Demand variation, faults, maintenance, layout and resource comparisons | Evidence for fleet, buffer, staffing and layout choices |
Detailed fork mechanics, item physics and internal shuttle motion enter only where they change the decision being tested.

<!-- Slide number: 21 -->
Step 1A deliverables
The immediate milestone is a reachable, measurable environment with explicit vehicle interfaces.
| Deliverable | Definition | Completion evidence |
| --- | --- | --- |
| Version 8 scene | 230 × 140 m envelope, static assets, colliders and service access | Geometry and loaded-clearance review |
| AGV route graph | Nodes, edges, directions, stops and conflict zones | Path exists for every pallet mission |
| AMR navigation map | Occupancy map, robot frames, localization and loaded footprints | Each AMR reaches required source and destination |
| Interface register | Named pickup/drop-off poses, queues, load types and handshakes | All required transfers have valid approach and departure paths |
| Resources and telemetry | Holding bays, seven chargers, battery states and event IDs | Occupancy, state and mission events record correctly |
Vehicle selection, load geometry and final docking offsets are the next implementation choices. Missing values use documented assumptions.

<!-- Slide number: 22 -->
Full warehouse material flow
Target process for later phases, retained behind the Phase 1 timed interfaces.
Truck and inbound buffer → ASRS and pallet processing → Depalletize and singulate → Storage Stingray → Decant into inventory bins →
AutoStore and human picking → Four-carton AMR batch → Packing and labelling → Order-buffer Stingray → Palletizing or destination
sorting → Pallet / trolley staging and truck loading.
Empty order-carton conveyor supplies human picking.
Direct ASRS bulk pallets bypass item fulfilment and feed pallet dispatch. Single-SKU rebuilt pallets return to ASRS.

<!-- Slide number: 23 -->
Conveyor and fixed-transfer interfaces
The revised flow includes the storage Stingray loop and empty-carton supply.
| Interface | Purpose | Release requirement |
| --- | --- | --- |
| Z03 to Z05, crossing C1 | Depalletized cartons to singulation | Receiving space and crossing clearance |
| Z05 to Z18 and Z18 to Z06 | Storage / retrieval loop before decanting | Exclusive shared junction M1 and free decant slot |
| Z06 to Z22 / Z07, crossing C2 | Inventory bins to AutoStore goods-in | Port availability, bin identity and clearance |
| Z21 to Z08 | Open empty order cartons to picking | Carton-ready position and no occupied receiver |
| Z09 to Z10 | Packed cartons to order buffer | Verified identity and reserved storage slot |
| Z10 to Z12 or Z11 | Release to palletizer or destination sort | Dispatch eligibility and destination capacity |
C1 and C2 retain elevated transfer allowances. Conveyor elevations and support geometry remain configurable scene details.

<!-- Slide number: 24 -->
Appendix: equipment and process coordinates
Version 8 origin is the southwest corner. X east, Y north. All dimensions are in metres.
| Zone / system | SW corner X, Y | W × D | Height |
| --- | --- | --- | --- |
| Z01 Inbound pallet buffer | 8, 10 | 40 × 14 | TBD |
| Z02 Pallet ASRS | 8, 94 | 50 × 19.5 | 18.5 |
| Z03 Combined pallet processing | 8, 34 | 70 × 36 | 3.5 |
| Z05 Singulation allowance | 86, 72 | 10 × 8 | TBD |
| Z06 Decanting station | 86, 42 | 42.5 × 19.5 | 2 |
| Z07 AutoStore | 120, 100 | 32 × 25 | ~5.5 grid |
| Z08 AutoStore picking ports | 120, 92 | 32 × 8 | TBD |
| Z09 Packing + labelling | 180, 92 | 24 × 12 | TBD |
| Z10 Order-buffer Stingray | 180, 44 | 32 × 28.5 | 17 |
| Z18 Storage Stingray shuttle | 64, 84 | 32 × 28.5 | 17 |
| Z21 Empty order-carton supply | 156, 94 | 12 × 10 | TBD |
| Z22 AutoStore replenishment ports | 112, 100 | 8 × 25 | TBD |
AutoStore uses a 7.8 m overall planning envelope. Z04 is absorbed into combined processing. Z08 and Z22 are separate port allowances.

<!-- Slide number: 25 -->
Appendix: dispatch and support coordinates
All listed footprints are proposed allowances. Heights depend on the final selected assets.
| Zone / system | SW corner X, Y | W × D | Provision |
| --- | --- | --- | --- |
| Z11 Unbox Robotics sorting | 196, 30 | 24 × 12 | 12 destination positions |
| Z12 Outbound palletizing | 146, 30 | 14 × 10 | 1 palletizer |
| Z13 Pallet outbound buffer | 146, 10 | 18 × 12 | 22 pallet positions |
| Z14 Trolley outbound buffer | 200, 8 | 20 × 16 | 18 full + 12 empty trolleys |
| Z15 AGV charging | 8, 80 | 22 × 6 | 3 charging bays |
| Z16 Carton AMR charging | 156, 112 | 14 × 8 | 3 charging bays |
| Z17 Trolley AMR charging | 216, 112 | 10 × 6 | 1 charging bay |
| Z19 Maintenance / control | 54, 14 | 20 × 10 | Control and maintenance |
| Z20 Future reserve | 86, 12 | 14 × 12 | Future reserve |
| H1 Carton AMR holding | 156, 78 | 12 × 6 | 3 AMR waiting positions |
| H2 Pallet holding / overflow | 44, 80 | 14 × 6 | Pallet waiting / overflow |

<!-- Slide number: 26 -->
Appendix: vehicle handoff anchors
Map coordinates identify route endpoints. Vehicle-centre docking offsets and yaw follow asset selection.
| Interface | Planning anchor X, Y (m) | Next refinement |
| --- | --- | --- |
| Inbound dock / buffer | X = 16, 28, 40; Y = −8 / 10 / 24 | Truck stop, placement and pickup offsets |
| ASRS / processing | 32, 94; 8, 44 and 8, 60 | Separate entry/exit slots and turning sweep |
| Palletizer / pallet buffer / D4 | 146, 34; 146, 16; 154, −8 | Load pickup, staging slot and truck pose |
| Picking batch handoffs | X = 124, 132, 140, 148; Y = 92 | Link 12 picking ports to 4 batch-transfer faces |
| Packing / H1 holding | 180, 98; 162, 84 | Six-station acceptance and three holding slots |
| Trolley sort / buffer / D5 | 208, 30; 210, 24; 210, −8 | Coupled footprint and return-trolley path |
| Charger approach anchors | AGV: 8, 83; carton: 170, 116; trolley: 221, 112 | Expand approach into individual bay docking poses |
A route endpoint on an equipment face is an interface marker. It must be offset for the chosen robot and load geometry.

<!-- Slide number: 27 -->
Parameter control and validation status
Keep one master baseline so later phases can replace assumptions without changing the process logic.
| Basis | Examples in this deck | How it changes |
| --- | --- | --- |
| User-supplied / agreed | Six footprints, functional flows, south docks, Phase 1 priority | Change only with a deliberate design revision |
| Derived | 6,000 items/h, 11 pallets/h, 18 trolleys/h, +80 ASRS pallets/shift | Recalculate when demand or packing quantities change |
| Simulation assumption | Rates, fleets, buffers, SOC, staffing, truck schedule and widths | Use low/base/high ranges and log each revision |
| Manufacturer reference | AutoStore height options and port mechanical rate | Use the selected product/configuration specification |
| To validate | Loaded geometry, actual cycle time, congestion and charger demand | Measure during 1A–1E and update the baseline |
Record: parameter, unit, baseline, range, source, confidence, owner, validation status and implementation phase.

## Scene check (2026-12-21, pxr on the composed scene, read-only)
The scene is the Version 8 layout turned −88.5° (V8 X east → scene −Y, V8 Y north → scene +X), shifted to about (−96.5, −49.0).
All six equipment footprints exist; their centres sit this far from the slide 24 positions under that one transform:
Z03 0.7 m, Z06 1.5 m, Z10 3.3 m, Z07 3.7 m, Z18 4.7 m, Z02 7.8 m (scene ASRS is 57 m long, the slide says 50), Z01 9.4 m.
The floor plane is 154 × 229 m (slide: 140 × 230). The AutoStore block is 20.6 × 30.7 m (slide: 25 × 32).
