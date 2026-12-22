"""Isaac Sim extension entry point for warehouse stations."""

import carb
import omni.ext


class WarehouseStationsExtension(omni.ext.IExt):
    def on_startup(self, ext_id: str) -> None:
        from warehouse_ui import hub

        hub.register("Stations", self)
        carb.log_info("[warehouse.stations] Station services ready")

    def on_shutdown(self) -> None:
        from warehouse_ui import hub

        hub.unregister("Stations", self)
        carb.log_info("[warehouse.stations] Station services stopped")
