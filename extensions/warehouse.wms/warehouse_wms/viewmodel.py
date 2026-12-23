"""What the WMS screens show, computed from the storefront's reported data. No omni imports, so pytest can run it."""

PACKED = ("Confirmed", "Preparing", "Packed", "Ready for dispatch")
PICKED = ("carton_ready", "nav2_arrived", "pickup_complete")
NOT_REPORTED = "not reported"


def _loads_of(order):
    return order.get("loads") or []


def display_step(order):
    """The order's step, but never 'Ready for dispatch' while one of its loads has not reached shipping."""
    step = order.get("step")
    if type(step) is not int or not 0 <= step < len(PACKED):
        return None
    if step == 3 and any(load.get("state") != "at_shipping" for load in _loads_of(order)):
        return 2
    return step


def order_status(order):
    commitment = order.get("commitment")
    if commitment == "cancelling":
        return "Cancelling: waiting for the warehouse"
    if commitment == "cancelled":
        return "Cancelled"
    step = display_step(order)
    return PACKED[step] if step is not None else "Not reported"


def order_rows(snapshot):
    return [(o["id"], str(o.get("channel", "—")).title(), order_status(o)) for o in snapshot.orders]


def load_for(snapshot, order_id):
    return next((load for load in getattr(snapshot, "loads", []) if load.get("orderId") == order_id), None)


def _marked(reached):
    current_seen = False
    result = []
    for label, done in reached:
        if done:
            result.append((label, "done"))
        elif not current_seen:
            current_seen = True
            result.append((label, "current"))
        else:
            result.append((label, "pending"))
    return result


def fulfillment_steps(order, load):
    """[(label, 'done' | 'current' | 'pending')]; the first step not yet reached is the current one."""
    commitment = order.get("commitment")
    if commitment in ("cancelling", "cancelled"):
        # never 'Cancelled' until the warehouse has discarded the load
        return _marked([("Order accepted", True), ("Cancellation requested", True),
                        ("Load discarded", (load or {}).get("state") == "cancelled" or commitment == "cancelled"),
                        ("Stock released", commitment == "cancelled")])
    step = display_step(order) or 0
    if load is None and not _loads_of(order):
        reached = [("Order accepted", True), ("Packing complete", step >= 2), ("Ready for dispatch", step >= 3)]
    elif str((load or (_loads_of(order) or [{}])[0]).get("id", "")).startswith("PALLET_"):
        state = (load or {}).get("state")
        reached = [("Order accepted", True), ("Pallet at source", state in ("placed", "in_transit", "at_shipping")),
                   ("Pallet at outbound", state == "at_shipping"), ("Ready for dispatch", step >= 3 and state == "at_shipping")]
    else:
        mission = (load or {}).get("missionStatus")
        shipped = bool(load) and load.get("state") == "at_shipping"
        reached = [("Order accepted", True), ("Carton ready", mission in PICKED), ("To packing", mission == "pickup_complete"),
                   ("Packing complete", step >= 2), ("Ready for dispatch", step >= 3 and shipped)]
    return _marked(reached)


def stock_rows(snapshot):
    return [(r["sku"], r["name"], r["total"], r["reserved"], r["available"], r.get("quarantined", 0)) for r in snapshot.stock]


STATUS_FROM_STEP = {"Carton ready": "Queued", "To packing": "To packing", "Packing complete": "Packing", "Ready for dispatch": "Packed",
                    "Pallet at source": "Queued", "Pallet at outbound": "To outbound"}
STATUS_KIND = {"Queued": "off", "To packing": "warn", "Packing": "warn", "Packed": "warn", "To outbound": "warn", "Ready for dispatch": "ok",
               "Cancelling": "warn", "Cancelled": "bad", "Not reported": "off"}


def table_status(snapshot, order):
    """(text, kind) for the orders table: where the order is in its journey, never 'Ready for dispatch' before every load is at its hand-off."""
    commitment = order.get("commitment")
    if commitment == "cancelling":
        return "Cancelling", "warn"
    if commitment == "cancelled":
        return "Cancelled", "bad"
    if display_step(order) is None:
        return "Not reported", "off"
    steps = fulfillment_steps(order, load_for(snapshot, order["id"]))
    current = next((label for label, state in steps if state == "current"), None)
    text = "Ready for dispatch" if current is None else STATUS_FROM_STEP.get(current, current)
    return text, STATUS_KIND.get(text, "warn")


def order_table(snapshot):
    """[(order id, type, status text, status kind)]"""
    return [(o["id"], str(o.get("channel", "-")).title(), *table_status(snapshot, o)) for o in snapshot.orders]


def counts(snapshot):
    """(customer orders, active transports, ready for dispatch)"""
    active = sum(1 for load in snapshot.loads if load.get("state") in ("placed", "in_transit"))
    ready = sum(1 for o in snapshot.orders if table_status(snapshot, o)[0] == "Ready for dispatch")
    return len(snapshot.orders), active, ready


def contents_rows(snapshot, order):
    """([(SKU, product, qty)], note) for the selected order's lines."""
    rows = []
    for item in order.get("items") or []:
        product = snapshot.products.get(item["id"], {})
        rows.append((product.get("sku", item["id"]), item.get("name", "-"), item["qty"]))
    load = load_for(snapshot, order["id"])
    units = sum(qty for _, _, qty in rows)
    noun = "unit" if units == 1 else "units"
    note = f"{units} {noun} allocated to {load['id']}." if load else f"{units} {noun} on this order (no load yet)."
    return rows, note


def handoff_items(snapshot, order_id):
    """[(port, text, kind)] for the slots this order's load holds or has reserved."""
    texts = {"occupied": ("Released", "ok"), "reserved": ("Reserved / empty", "warn"), "unknown": ("Unknown: reconcile", "bad")}
    _, owned = _owned_slots(snapshot, order_id)
    return [(s["port"], *texts.get(s.get("state"), (NOT_REPORTED, "off"))) for s in owned]


def connection(snapshot):
    """(connected, text) for the header chip: the storefront answered every read."""
    if snapshot is None:
        return False, "WMS not connected"
    failed = [section for section in snapshot.errors if section in ("orders", "products", "stock", "loads")]
    return (False, "WMS unreachable") if failed else (True, "WMS connected")


def import_summary(result, name):
    """(text, kind) for the baseline strip after Validate import."""
    if result is None:
        return f"Inventory baseline: {name or 'not chosen'}", "Not validated", "off"
    issues = result.get("issues") or []
    if result.get("fatal"):
        return f"Inventory baseline: {name}", "Invalid: " + str(result["fatal"])[:60], "bad"
    if issues:
        return f"Inventory baseline: {name}", f"{len(issues)} problem rows", "bad"
    return f"Inventory baseline: {name}", f"Validated ({len(result.get('rows') or [])} rows)", "ok"


def stock_message(snapshot):
    if "stock" in snapshot.errors:
        return f"Stock unavailable: {snapshot.errors['stock']}"
    return "Across all locations; includes allocated loads."


def load_card(snapshot, order_id):
    load = load_for(snapshot, order_id)
    if load is None:
        return None
    mission = snapshot.latest if (snapshot.latest or {}).get("orderId") == order_id else {}
    return {
        "Load": load["id"], "State": load.get("state", NOT_REPORTED),
        "Mission status": mission.get("status") or load.get("missionStatus") or NOT_REPORTED,
        "Origin": mission.get("origin", NOT_REPORTED), "Destination": mission.get("destination", NOT_REPORTED),
        "Vehicle": mission.get("vehicle", NOT_REPORTED),
    }


def transport_rows(snapshot):
    return [(l["id"], l["orderId"], l.get("state", NOT_REPORTED), l.get("missionStatus", NOT_REPORTED)) for l in snapshot.loads]


def movement_rows(snapshot):
    """[(code, kind, state, text)] for replenishments and trolley runs the storefront has recorded."""
    rows = []
    for t in getattr(snapshot, "transports", []):
        what = (f"{t.get('qty', '?')} × {t['sku']}" if t.get("sku") else ", ".join(t.get("orderIds") or [])
                or ("no load" if t["kind"] == "empty_trolley" else NOT_REPORTED))
        rows.append((t["id"], str(t["kind"]).replace("_", " ").capitalize(), t["state"], f"{t.get('source', '?')} → {t.get('destination', '?')}: {what}"))
    return rows


def trolley_orders(snapshot):
    """The orders a trolley can take now: open retail orders that are on none yet. The ledger has the last word."""
    taken = {code for t in getattr(snapshot, "transports", []) if t["kind"] == "trolley" for code in t.get("orderIds") or []}
    return [o["id"] for o in snapshot.orders if o.get("channel") == "retail" and o.get("commitment", "open") == "open" and o["id"] not in taken]


def return_rows(snapshot):
    """[(code, order, state, text)]; quarantined states are spelled out so they are never read as stock."""
    texts = {"requested": "Awaiting the warehouse's decision", "accepted": "Back in stock",
             "rejected": "Quarantined (rejected)", "uncertain": "Quarantined (uncertain)"}
    return [(r["id"], r["orderId"], texts.get(r["state"], NOT_REPORTED),
             ", ".join(f"{line['qty']} × {line['sku']}" for line in r.get("lines", []))) for r in getattr(snapshot, "returns", [])]


def reconciliation_text(snapshot):
    if "reconciliation" in getattr(snapshot, "errors", {}):
        return False, f"Inventory reconciliation unavailable: {snapshot.errors['reconciliation']}"
    result = getattr(snapshot, "reconciliation", None)
    if not result:
        return False, "Inventory reconciliation not read"
    if result["ok"]:
        return True, "Inventory reconciles"
    return False, "Inventory does not reconcile: " + "; ".join(f"{i['subject']} ({i['kind']})" for i in result["issues"])


def stepper_text(steps):
    marks = {"done": "✔", "current": "●", "pending": "○"}
    return "   →   ".join(f"{marks[state]} {label}" for label, state in steps)


def _owned_slots(snapshot, order_id):
    load = load_for(snapshot, order_id)
    if load is None:
        return None, []
    return load, [s for s in getattr(snapshot, "slots", []) if s.get("loadId") == load["id"]]


def handoff_rows(snapshot, order_id):
    """[(port, state text)] for the station slots this order's load holds or has reserved."""
    _, owned = _owned_slots(snapshot, order_id)
    texts = {"occupied": "Occupied", "reserved": "Reserved / empty", "unknown": "Unknown: reconcile"}
    return [(s["port"], texts.get(s.get("state"), NOT_REPORTED) + (" (blocked)" if s.get("blocked") else "")) for s in owned]


def handoff_note(snapshot, order_id):
    load, owned = _owned_slots(snapshot, order_id)
    waiting = next((s for s in owned if s.get("state") == "reserved"), None)
    if waiting is None:
        return None
    return f"{waiting['port']} stays empty until {waiting.get('vehicle') or 'the vehicle'} delivers {load['id']}."


def integrity(snapshot):
    """(ok, text) for the footer: the ledger must not place one load in two slots."""
    if "slots" in snapshot.errors:
        return False, f"Cannot check duplicates: slots unavailable ({snapshot.errors['slots']})"
    seen, doubled = set(), set()
    for slot in snapshot.slots:
        code = slot.get("loadId")
        if code and slot.get("state") == "occupied" and code in seen:
            doubled.add(code)
        if code and slot.get("state") == "occupied":
            seen.add(code)
    ids = [load["id"] for load in snapshot.loads]
    doubled |= {i for i in ids if ids.count(i) > 1}
    if doubled:
        return False, "Duplicate loads in the ledger: " + ", ".join(sorted(doubled))
    return True, "No duplicate loads"
