"""Colours and text sizes taken from the Simulator and WMS design references. Pure Python (no omni imports).

omni.ui colours are 0xAABBGGRR integers, so `rgb` converts from the usual #RRGGBB.
"""


def rgb(hex_color: str, alpha: int = 255) -> int:
    if not hex_color.startswith("#") or len(hex_color) != 7:
        raise ValueError(f"Expected #RRGGBB, got {hex_color!r}")
    text = hex_color[1:]
    r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    return (alpha << 24) | (b << 16) | (g << 8) | r


HEX = {
    "window": "#16191C",
    "panel": "#1E2226",
    "panel_alt": "#252A2F",
    "border": "#2F363C",
    "text": "#E8EBED",
    "muted": "#98A2AB",
    "faint": "#5F6972",
    "green": "#76B900",
    "green_text": "#9AE02B",
    "green_chip": "#4B9418",
    "green_select": "#2D3A15",
    "amber": "#F2B705",
    "red": "#E5484D",
    "grey_dot": "#8A9199",
    "chip_off": "#353B42",
    "button": "#2A3036",
    "button_hover": "#343B42",
    "button_off": "#202428",
    "primary": "#6AA812",
    "primary_hover": "#7BC014",
    "info": "#4DA3E8",
}
COLORS = {name: rgb(value) for name, value in HEX.items()}

SIZES = {"title": 24, "section": 17, "body": 14, "small": 12, "big_number": 22, "row": 34, "radius": 8}

CHIP_KINDS = {  # kind -> (background, text)
    "ok": ("green_chip", "text"), "off": ("chip_off", "muted"), "warn": ("amber", "window"), "bad": ("red", "text"),
}
DOT_KINDS = {"ok": "green", "warn": "amber", "off": "grey_dot", "bad": "red", "info": "info"}


def chip_colors(kind: str) -> tuple[int, int]:
    background, text = CHIP_KINDS.get(kind, CHIP_KINDS["off"])
    return COLORS[background], COLORS[text]


def dot_color(kind: str) -> int:
    return COLORS[DOT_KINDS.get(kind, "grey_dot")]


def status_kind(text: str) -> str:
    """Map a status wording to a chip/dot kind, so tables colour themselves from the data they show."""
    lowered = (text or "").lower()
    if any(word in lowered for word in ("ready", "released", "done", "allowed", "connected", "valid", "ok", "at_shipping", "placed", "accepted")):
        return "ok"
    if any(word in lowered for word in ("packing", "transit", "reserved", "cancelling", "pending", "waiting", "planned", "requested")):
        return "warn"
    if any(word in lowered for word in ("fail", "error", "blocked", "unknown", "rejected", "cancelled", "disabled invalid")):
        return "bad"
    return "off"
