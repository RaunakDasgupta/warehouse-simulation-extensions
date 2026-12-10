# Warehouse Stations

Stations owns the AutoStore retrieval, carton presentation, conveyor/packing
handoff, and station-side scene updates. `StationWorkflow` computes the
retrieval and transfer poses; `StationRuntime` applies them to authored USD
instances without expanding the heavy AutoStore assets.

The simulator calls these services during its mission update loop. The
existing storefront remains external and is accessed through `warehouse.wms`.
