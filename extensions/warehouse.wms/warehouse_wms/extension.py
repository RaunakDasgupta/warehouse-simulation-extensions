"""Warehouse operator view. Panels only read, except the return decisions, the trolley request and the inventory-sheet check; no
action claims or updates missions."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import carb
import omni.ext

from . import service
from .client import WmsClient
from .observation import observe

SYNC_SECONDS = 2.0  # how often the order sync reads the shop (or scenario) and delivers the ledger's outbox


class WarehouseWmsExtension(omni.ext.IExt):
    """Holds the WMS state and reads. It opens no window: the Simulator window draws `build_page` as its WMS tab."""

    def on_startup(self, ext_id: str) -> None:
        from warehouse_ui import hub

        from . import window

        self._view_module = window
        self._snapshot = None
        self._task = None
        self._selected = None
        self._view = "Orders"
        self._message = "Not refreshed"
        self._csv_path = carb.settings.get_settings().get_as_string("/exts/warehouse.wms/inventoryCsv") or ""
        self._import_result = None
        self._show_carton = False
        self._history = False
        self._built = False
        hub.register("WMS", self)
        # the order sync (ledger mode only): one pass at a time on its own thread, never on the Kit thread
        self._sync_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="warehouse-order-sync")
        self._sync_future, self._sync_at, self._sync_problems = None, 0.0, 0
        import omni.kit.app

        self._sync_sub = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(self._sync_tick, name="warehouse order sync")
        self._refresh()

    def _api(self, url):
        return service.require(lambda: url)

    def _sync_tick(self, _event):
        now = time.monotonic()
        if now < self._sync_at or (self._sync_future is not None and not self._sync_future.done()):
            return
        self._sync_at = now + SYNC_SECONDS
        if self._sync_future is not None:
            try:
                result = self._sync_future.result()
                for problem in result["problems"][self._sync_problems:]:
                    carb.log_warn(f"[warehouse.wms] order sync: {problem}")
                self._sync_problems = len(result["problems"])
            except Exception as error:  # the shop or the ledger database is unreachable: try again next pass
                carb.log_warn(f"[warehouse.wms] order sync failed: {error}")
            self._sync_future = None
        warehouse = service.get(lambda: self._url())
        if warehouse is not None:
            import omni.timeline

            self._sync_future = self._sync_pool.submit(warehouse.step, omni.timeline.get_timeline_interface().get_current_time())

    def build_page(self):
        self._view_module.build_page(self)
        self._built = True
        self._redraw()

    def _url(self):
        return carb.settings.get_settings().get_as_string("/exts/warehouse.wms/apiUrl")

    def _csv_name(self):
        return Path(self._csv_path).name if self._csv_path else ""

    def _redraw(self):
        if self._built:
            self._body.rebuild()
            self._view_module.refresh_chrome(self)

    def _refresh(self):
        if self._task is not None and not self._task.done():
            return
        self._message = "Reading storefront..."
        self._task = asyncio.ensure_future(self._read(self._url()))
        self._redraw()

    async def _read(self, url):
        try:
            snapshot = await asyncio.get_running_loop().run_in_executor(None, lambda: observe(url, service.get(lambda: url)))
        except Exception as error:
            self._snapshot = None
            self._message = f"Storefront read failed: {error}"
        else:
            self._snapshot = snapshot
            ids = [row["id"] for row in snapshot.orders]
            if self._selected not in ids:
                self._selected = ids[0] if ids else None
            self._message = ("Read errors" if snapshot.errors else "Storefront responded") + datetime.now().strftime(" at %H:%M:%S")
        self._redraw()

    def _tab(self, view):
        self._view = view
        self._redraw()

    def _select_index(self, index):
        if self._snapshot is not None and 0 <= index < len(self._snapshot.orders):
            self._selected = self._snapshot.orders[index]["id"]
            self._show_carton = False
            self._redraw()

    def _toggle_carton(self):
        self._show_carton = not self._show_carton
        self._redraw()

    def _toggle_csv(self):
        self._tab("Inventory")

    def _toggle_history(self):
        self._history = not self._history
        self._view = "Orders"
        self._redraw()

    def _set_csv(self, path):
        self._csv_path = path.strip()
        carb.settings.get_settings().set("/exts/warehouse.wms/inventoryCsv", self._csv_path)  # Initialize checks this sheet too
        self._import_result = None
        self._redraw()

    def _validate_import(self):
        """Send the chosen inventory sheet to the storefront's check endpoint (nothing is saved) and show the outcome."""
        if not self._csv_path:
            self._message = "Choose an inventory CSV on the Inventory tab first."
            self._tab("Inventory")
            return
        path, url = self._csv_path, self._url()

        async def run():
            try:
                result = await asyncio.get_running_loop().run_in_executor(None, lambda: WmsClient(lambda: url).validate_inventory_file(path))
            except (OSError, ValueError, RuntimeError) as error:
                self._import_result = {"fatal": str(error), "issues": [], "rows": []}
            else:
                self._import_result = result
            self._message = f"Checked {Path(path).name}"
            self._redraw()

        asyncio.ensure_future(run())

    def _decide(self, code, outcome):
        """The warehouse's decision on a return; the storefront refuses a changed decision."""
        url = self._url()

        async def run():
            try:
                await asyncio.get_running_loop().run_in_executor(None, lambda: self._api(url).decide_return(code, outcome))
                self._message = f"{code}: {outcome}"
            except (OSError, ValueError, RuntimeError) as error:
                self._message = f"{code}: {error}"
            self._refresh()

        asyncio.ensure_future(run())

    def _send_trolley(self, codes):
        """Ask the ledger for one trolley with these orders, all or none. The FMS sends the trolley AMR; the shop hears of it at the pick-up."""
        url = self._url()

        async def run():
            try:
                made = await asyncio.get_running_loop().run_in_executor(None, lambda: self._api(url).request_trolley(codes))
                self._message = f"{made['id']} asked for: {', '.join(codes)}"
            except (OSError, ValueError, RuntimeError) as error:
                self._message = f"No trolley: {error}"
            self._refresh()

        asyncio.ensure_future(run())

    def _select_load(self, load_id):
        import omni.usd

        context = omni.usd.get_context()
        stage, path = context.get_stage(), f"/World/Loads/{load_id}"
        if stage and stage.GetPrimAtPath(path):
            context.get_selection().set_selected_prim_paths([path], True)
            self._message = f"Selected {load_id} in the scene"
        else:
            self._message = f"{load_id} has no object in the open scene yet"
        self._redraw()

    def _build(self):
        self._view_module.content(self)

    def on_shutdown(self) -> None:
        from warehouse_ui import hub

        hub.unregister("WMS", self)
        self._sync_sub = None
        self._sync_pool.shutdown(wait=False, cancel_futures=True)
        service.reset()
        if self._task:
            self._task.cancel()
        self._built = False
        self._task = None
