import omni.ext
import omni.kit.app

# The Simulator first: its manifest depends on the other five, so enabling it starts them all.
EXTENSIONS = ("warehouse.simulator", "warehouse.fms", "warehouse.vehicles", "warehouse.wms", "warehouse.stations", "warehouse.ui")


class WarehousePackExtension(omni.ext.IExt):
    """Kit looks only one folder deep, so the six extensions in this folder stay hidden until it is a search path itself."""

    def on_startup(self, ext_id):
        manager = omni.kit.app.get_app().get_extension_manager()
        # COLLECTION_USER is what the Extensions window's "+" uses: Kit remembers it after a restart.
        manager.add_path(manager.get_extension_path(ext_id), omni.ext.ExtensionPathType.COLLECTION_USER)
        manager.set_extension_enabled(EXTENSIONS[0], True)

    def on_shutdown(self):
        manager = omni.kit.app.get_app().get_extension_manager()
        for name in EXTENSIONS:
            manager.set_extension_enabled(name, False)
