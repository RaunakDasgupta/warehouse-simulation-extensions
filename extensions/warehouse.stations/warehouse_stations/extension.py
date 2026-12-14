"""Isaac Sim extension entry point for warehouse stations."""

import carb
import omni.ext


class WarehouseStationsExtension(omni.ext.IExt):
    def on_startup(self, ext_id: str) -> None:
        carb.log_info("[warehouse.stations] Station services ready")

    def on_shutdown(self) -> None:
        carb.log_info("[warehouse.stations] Station services stopped")
