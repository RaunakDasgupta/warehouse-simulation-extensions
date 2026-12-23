"""Kit layer of the WMS page (shared warehouse_ui widgets), drawn as a tab of the Simulator window. Data comes from `viewmodel` and
`observation`; this file only lays it out. Imported lazily by the extension, never by tests."""
import omni.ui as ui

from warehouse_ui import widgets as w
from warehouse_ui.theme import COLORS as C

from . import viewmodel as vm
from .observation import SECTIONS, transport_text

TABS = ("Orders", "Inventory", "Product catalog", "Transport requests", "Diagnostics")


def build_page(ext):
    """Draw the WMS page into the current container (a tab of the Simulator window); `ext` keeps the buttons, pill and frames it updates later."""
    ext._csv_button = w.IconButton("Inventory CSV", "doc", ext._toggle_csv)
    ext._validate_button = w.IconButton("Validate import", "check", ext._validate_import)
    ext._history_button = w.IconButton("Order history", "clock", ext._toggle_history)
    ext._pill = w.StatusPill("WMS not connected", False)
    ext._refresh_button = w.IconButton("Refresh from WMS", "reset", ext._refresh, primary=True)
    with ui.VStack(spacing=6):
        w.toolbar([ext._csv_button, ext._validate_button, ext._history_button, ext._refresh_button, ext._pill], "Warehouse Management (WMS)")
        ext._tab_frame = ui.Frame(height=44)
        ext._tab_frame.set_build_fn(lambda: w.TabBar(TABS, ext._view, ext._tab).build())
        ext._message_label = w.StatusLabel("Not refreshed")
        ext._body = ui.ScrollingFrame(horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF)
        ext._body.set_build_fn(ext._build)
        ext._footer_frame = ui.Frame(height=30)
        ext._footer_frame.set_build_fn(lambda: footer(ext))


def footer(ext):
    snapshot = ext._snapshot
    ok, text = vm.integrity(snapshot) if snapshot is not None else (True, "No data read yet")
    balanced, balance_text = vm.reconciliation_text(snapshot) if snapshot is not None else (True, "")
    with ui.HStack(height=30, spacing=16):
        w.label("Picking and packing completion are emulated. Vehicles execute the transport legs.", "muted", height=30)
        ui.Spacer()
        w.check_chip(f"{text}" + (f"; {balance_text}" if balance_text else ""), ok and balanced)


def refresh_chrome(ext):
    """Update the connection pill and the message line after a read."""
    ok, text = vm.connection(ext._snapshot)
    ext._pill.set(text, ok)
    ext._message_label.text = ext._message
    ext._tab_frame.rebuild()
    ext._footer_frame.rebuild()
    ext._history_button.text = "Hide history" if ext._history else "Order history"


def content(ext):
    snapshot = ext._snapshot
    if snapshot is None:
        w.label("Waiting for the first read from the storefront.", "muted")
        return
    {"Orders": orders_tab, "Inventory": inventory_tab, "Product catalog": catalog_tab,
     "Transport requests": transport_tab}.get(ext._view, diagnostics_tab)(ext, snapshot)


def baseline_strip(ext, snapshot):
    title, state, kind = vm.import_summary(ext._import_result, ext._csv_name())
    ok, text = vm.reconciliation_text(snapshot)
    orders, active, ready = vm.counts(snapshot)
    with w.panel(None, height=84):
        with ui.HStack(spacing=16, height=52):
            w.label(title, "section", width=ui.Pixel(len(title) * 9 + 10), height=52)
            with ui.VStack(width=ui.Pixel(w.chip_width(state) + 30)):
                ui.Spacer()
                w.check_chip(state, kind == "ok")
                ui.Spacer()
            with ui.VStack(width=ui.Pixel(len(text) * 7 + 60)):
                ui.Spacer()
                w.check_chip("Live inventory reconciles" if ok else text, ok)
                ui.Spacer()
            ui.Spacer()
            for number, caption in ((orders, "customer orders"), (active, "active transport"), (ready, "ready for dispatch")):
                with ui.VStack(width=ui.Pixel(130)):
                    w.label(number, "number", alignment=ui.Alignment.CENTER)
                    w.label(caption, "small", alignment=ui.Alignment.CENTER)


def history_tab(ext, snapshot):
    """Order history: every order the storefront reports, newest first, with its date and total."""
    table = {row[0]: row for row in vm.order_table(snapshot)}
    rows = [[o["id"], table[o["id"]][1], str(o.get("date", "not reported")), str(o.get("total", "not reported")), ("dot", table[o["id"]][3], table[o["id"]][2])]
            for o in snapshot.orders]
    with w.panel("Order history", height=w.table_height(len(rows) or 1, 32)):
        w.table([("Order", 150), ("Type", 140), ("Placed", 160), ("Total", 140), ("Status", 0)], rows or [["no orders", "", "", "", ""]], row_height=32)


def orders_tab(ext, snapshot):
    if "orders" in snapshot.errors:
        w.TextBlock("Orders unavailable: " + snapshot.errors["orders"], "amber", 125)
        return
    if ext._history:
        history_tab(ext, snapshot)
        return
    rows = vm.order_table(snapshot)
    if not rows:
        w.label("No customer orders.", "muted")
        return
    index = next((i for i, row in enumerate(rows) if row[0] == ext._selected), 0)
    order = snapshot.orders[index]
    load = vm.load_for(snapshot, order["id"])
    with ui.VStack(spacing=10, height=0):
        baseline_strip(ext, snapshot)
        contents, note = vm.contents_rows(snapshot, order)
        orders_height = w.table_height(len(rows), 32) + 30
        contents_height = w.table_height(len(contents) or 1, 32) + 26
        with ui.HStack(spacing=10, height=orders_height + contents_height + 10):
            with ui.VStack(spacing=10):
                with w.panel("Customer orders", height=orders_height):
                    w.table([("Order", 150), ("Type", 150), ("Status", 0)],
                            [[oid, kind, ("dot", skind, text)] for oid, kind, text, skind in rows], selected=index,
                            on_select=lambda i: ext._select_index(i), row_height=32)
                with w.panel("Selected order contents", height=contents_height):
                    w.table([("SKU", 150), ("Product", 0), ("Qty", 80)], [[sku, name, str(qty)] for sku, name, qty in contents] or [["no lines", "", ""]], row_height=32)
                    w.label(note, "muted")
            with ui.HStack(width=ui.Pixel(470)):
                load_panel(ext, snapshot, order, load, orders_height + contents_height + 10)
        with w.panel(f"{'Pallet' if str((load or {}).get('id', '')).startswith('PALLET_') else 'Retail'} fulfillment", height=124):
            w.stepper(vm.fulfillment_steps(order, load))
        stock_and_handoff(ext, snapshot, order)


def load_panel(ext, snapshot, order, load, height):
    card = vm.load_card(snapshot, order["id"])
    with w.panel("Load and transport", height=height):
        if not card:
            w.label("This order has no load yet.", "muted")
            w.TextBlock(transport_text(snapshot, order["id"]))
            return
        w.label(card["Load"], "number", height=40, style={"font_size": 32})
        for key in ("Origin", "Destination", "Vehicle"):
            w.form_row(key, card[key], 110)
        status = card["Mission status"]
        with ui.HStack(height=34, spacing=10):
            w.label("Status", "muted", width=ui.Pixel(110), height=34)
            w.label(status, "green" if status in ("pickup_complete", "nav2_arrived") else "amber", height=34)
        with ui.HStack(height=34, spacing=8):
            w.IconButton("Open carton", "cube", lambda: ext._toggle_carton()).build()
            w.IconButton("Select load in scene", "target", lambda code=card["Load"]: ext._select_load(code)).build()
            w.IconButton("View transport", "arrow_down", lambda: ext._tab("Transport requests")).build()
        if ext._show_carton and load:
            lines = [f"{item['carton'] + ': ' if item.get('carton') else ''}{item.get('qty', '?')} x {item.get('sku', '?')} {item.get('name') or ''}" for item in load.get("contents") or []]
            for line in lines or ["No contents reported."]:
                w.label(line, "muted")
        w.label("The same cartons continue to shipping after packing." if str(load.get("id", "")).startswith("CARTON_") else "", "green")


def stock_and_handoff(ext, snapshot, order):
    stock = vm.stock_rows(snapshot)
    visible = stock[:6]
    stock_height = w.table_height(len(visible) or 1, 32) + 20
    items = vm.handoff_items(snapshot, order["id"])
    note = vm.handoff_note(snapshot, order["id"])
    with ui.HStack(spacing=10, height=stock_height):
        with w.panel("Warehouse stock summary", height=stock_height, subtitle=vm.stock_message(snapshot)):
            w.table([("SKU", 150), ("Total", 110), ("Reserved", 110), ("Available", 110), ("Quarantined", 0)],
                    [[sku, str(total), str(reserved), str(available), str(q)] for sku, _, total, reserved, available, q in visible]
                    or [["no stock rows", "", "", "", ""]], row_height=32)
        with ui.HStack(width=ui.Pixel(470)):
            with w.panel("Station handoff", height=stock_height):
                if not items:
                    w.label("This load holds no station slot.", "muted")
                for port, text, kind in items:
                    with ui.HStack(height=30, spacing=10):
                        w.dot(kind, 16)
                        w.label(port, "", width=ui.Pixel(170), height=30)
                        w.label(text, "green" if kind == "ok" else "amber", height=30)
                if note:
                    w.info_line(note)


def inventory_tab(ext, snapshot):
    rows = vm.stock_rows(snapshot)
    with ui.VStack(spacing=10, height=0):
        with w.panel("Inventory CSV", height=130):
            with ui.HStack(height=34, spacing=10):
                w.label("CSV path", "muted", width=ui.Pixel(90), height=34)
                ext._csv_field = w.field()
                ext._csv_field.model.set_value(ext._csv_path)
                ext._csv_field.model.add_end_edit_fn(lambda model: ext._set_csv(model.get_value_as_string()))
            title, state, kind = vm.import_summary(ext._import_result, ext._csv_name())
            with ui.HStack(spacing=16, height=24):
                w.label(title, "muted", width=ui.Pixel(len(title) * 8), height=24)
                w.check_chip(state, kind == "ok")
        with w.panel("Warehouse stock summary", height=w.table_height(len(rows) or 1, 32), subtitle=vm.stock_message(snapshot)):
            w.table([("SKU", 150), ("Product", 0), ("Total", 100), ("Reserved", 100), ("Available", 110), ("Quarantined", 130)],
                    [[sku, name, str(t), str(r), str(a), str(q)] for sku, name, t, r, a, q in rows] or [["no stock rows", "", "", "", "", ""]], row_height=32)


def catalog_tab(ext, snapshot):
    if "products" in snapshot.errors:
        w.TextBlock("Catalog unavailable: " + snapshot.errors["products"], "amber", 125)
    rows = [[p.get("sku", p["id"]), p.get("name", "-"), str(p.get("price", "not reported")), str(p.get("stock", "not reported"))]
            for p in snapshot.products.values()]
    with w.panel("Product catalog", height=w.table_height(len(rows) or 1, 32)):
        w.table([("SKU", 170), ("Product", 0), ("Price", 120), ("Available", 120)], rows or [["no products", "", "", ""]], row_height=32)


def transport_tab(ext, snapshot):
    loads = [[a, b, ("chip", c, None), d] for a, b, c, d in vm.transport_rows(snapshot)]
    moves = [[code, kind, ("chip", state, None), text] for code, kind, state, text in vm.movement_rows(snapshot)]
    returns = vm.return_rows(snapshot)
    with ui.VStack(spacing=10, height=0):
        if "loads" in snapshot.errors:
            w.TextBlock("Loads unavailable: " + snapshot.errors["loads"], "amber", 125)
        with w.panel("Loads (movement is executed by the FMS)", height=w.table_height(len(loads) or 1, 32)):
            w.table([("Load", 160), ("Order", 140), ("State", 170), ("Mission status", 0)], loads or [["no loads", "", "", ""]], row_height=32)
        waiting = vm.trolley_orders(snapshot)
        with w.panel("Trolley", height=84):
            with ui.HStack(height=34, spacing=10):
                button = w.IconButton("Send a trolley", "play", lambda codes=waiting: ext._send_trolley(codes), primary=True)
                button.enabled = bool(waiting)
                button.build()
                w.label("AMR_03 takes one trolley with " + ", ".join(waiting) + " from sorting to the truck dock and brings an empty one back." if waiting else
                        "No open retail order to put on a trolley: place one in the shop. An order a vehicle has picked up already goes by itself.",
                        "muted", height=34, word_wrap=True)
        with w.panel("Replenishment and trolley runs", height=w.table_height(len(moves) or 1, 32)):
            w.table([("Code", 140), ("Kind", 150), ("State", 150), ("Movement", 0)], moves or [["none", "", "", ""]], row_height=32)
        with w.panel("Returns (stock again only after acceptance)", height=w.table_height(len(returns) or 1, 40)):
            if not returns:
                w.label("No returns.", "muted")
            for code, order_id, state, text in returns:
                with ui.HStack(height=38, spacing=10):
                    w.label(code, "", width=ui.Pixel(110), height=38)
                    w.label(order_id, "", width=ui.Pixel(110), height=38)
                    w.label(state, "green" if state.startswith("Back") else "amber", width=ui.Pixel(260), height=38)
                    w.label(text, "muted", height=38)
                    if state.startswith("Awaiting"):
                        for outcome in ("accepted", "rejected", "uncertain"):
                            w.IconButton(outcome.title(), None, lambda c=code, o=outcome: ext._decide(c, o), width=100).build()
        w.label("Latest mission reported by WMS (not a fleet queue)", "muted")
        w.TextBlock(transport_text(snapshot))


def diagnostics_tab(ext, snapshot):
    rows = [[section, snapshot.errors.get(section, "read successful")] for section in SECTIONS]
    with w.panel("Diagnostics", height=w.table_height(len(rows), 32)):
        w.table([("Read", 220), ("Result", 0)], rows, row_height=32)
