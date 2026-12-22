"""Vector icons and load thumbnails drawn for the warehouse windows (SVG text; colours are baked in). Pure Python.

omni.ui draws SVG files, so `icon_path` writes the SVG once into a cache folder and returns the file path to give `ui.Image`.
These are simple stand-ins drawn for this project; swap the files for rendered art without changing any caller.
"""
import hashlib
import tempfile
from pathlib import Path

from .theme import HEX

STROKE = 'fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'


def _wrap(body: str, box: str = "0 0 24 24") -> str:
    width, height = (int(float(v) * (4 if box == "0 0 24 24" else 1)) for v in box.split()[2:])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="{box}">{body}</svg>')


def _line_icons(c: str) -> dict:
    s = STROKE.format(c=c)
    return {
        "play": f'<path d="M7 4.5l13 7.5-13 7.5z" fill="{c}"/>',
        "pause": f'<rect x="6" y="5" width="4.5" height="14" rx="1" fill="{c}"/><rect x="13.5" y="5" width="4.5" height="14" rx="1" fill="{c}"/>',
        "stop": f'<rect x="6" y="6" width="12" height="12" rx="1.5" fill="{c}"/>',
        "reset": f'<path d="M19.5 12a7.5 7.5 0 1 1-2.4-5.5" {s}/><path d="M19.5 3.5v5h-5" {s}/>',
        "gear": f'<circle cx="12" cy="12" r="3.2" {s}/><circle cx="12" cy="12" r="7.6" fill="none" stroke="{c}" stroke-width="3.6" stroke-dasharray="3.1 2.07"/><circle cx="12" cy="12" r="6" {s}/>',
        "folder": f'<path d="M3 6.5h6l2 2.5h10v10.5H3z" {s}/>',
        "target": f'<circle cx="12" cy="12" r="6.5" {s}/><path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4" {s}/><circle cx="12" cy="12" r="1.6" fill="{c}"/>',
        "info": f'<circle cx="12" cy="12" r="9" {s}/><path d="M12 11v6" {s}/><circle cx="12" cy="7.6" r="1.2" fill="{c}"/>',
        "doc": f'<path d="M6 3h8l5 5v13H6z" {s}/><path d="M14 3v5h5M9 13h7M9 17h7" {s}/>',
        "clock": f'<circle cx="12" cy="12" r="9" {s}/><path d="M12 7v5.5l3.5 2" {s}/>',
        "check": f'<path d="M5 12.5l4.5 4.5L19 7" {s}/>',
        "pin": f'<path d="M12 21.5s-6.5-5.7-6.5-11a6.5 6.5 0 0 1 13 0c0 5.3-6.5 11-6.5 11z" {s}/><circle cx="12" cy="10.5" r="2.4" {s}/>',
        "cube": f'<path d="M12 2.8l8 4.2v10l-8 4.2-8-4.2V7z" {s}/><path d="M4 7l8 4.2L20 7M12 11.2v10" {s}/>',
        "forklift": f'<path d="M5 20V4M9 4v12h8" {s}/><path d="M3 16h14v-5h3.5l1.5 5" {s}/><circle cx="8" cy="19.5" r="1.6" {s}/><circle cx="17" cy="19.5" r="1.6" {s}/>',
        "file": f'<path d="M6 3h8l5 5v13H6z" {s}/><path d="M14 3v5h5" {s}/>',
        "filter": f'<path d="M4 5h16l-6 7.5V19l-4-2v-4.5z" {s}/>',
        "arrow_down": f'<path d="M6 9l6 6 6-6" {s}/>',
    }


def _circle_icons() -> dict:
    g, a, grey, text = HEX["green"], HEX["amber"], HEX["faint"], HEX["text"]
    check = '<path d="M7.3 12.4l3.2 3.2 6.2-6.7" fill="none" stroke="#0E1114" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>'
    return {
        "step_done": f'<circle cx="12" cy="12" r="11" fill="{g}"/>' + check,
        "step_current": f'<circle cx="12" cy="12" r="9.5" fill="#1E2226" stroke="{a}" stroke-width="3"/>',
        "step_pending": f'<circle cx="12" cy="12" r="9.5" fill="#1E2226" stroke="{grey}" stroke-width="2.5"/>',
        "ok_circle": f'<circle cx="12" cy="12" r="11" fill="{g}"/>' + check,
        "bad_circle": '<circle cx="12" cy="12" r="11" fill="#F2B705"/><path d="M12 6.5v7M12 16.5v1.5" fill="none" stroke="#0E1114" stroke-width="2.6" stroke-linecap="round"/>',
        "logo": f'<circle cx="12" cy="12" r="8.2" fill="none" stroke="{g}" stroke-width="4" stroke-dasharray="40 11.5" transform="rotate(-30 12 12)"/><circle cx="12" cy="12" r="2.6" fill="{g}"/>',
        "dot_text": f'<circle cx="12" cy="12" r="3" fill="{text}"/>',
    }


def _thumbs() -> dict:
    box = "0 0 120 90"
    wood, wood_dark = "#B7792B", "#8D5A1E"
    pallet = (f'<rect x="14" y="68" width="92" height="6" fill="{wood}"/>'
              f'<rect x="14" y="74" width="12" height="8" fill="{wood_dark}"/><rect x="54" y="74" width="12" height="8" fill="{wood_dark}"/><rect x="94" y="74" width="12" height="8" fill="{wood_dark}"/>'
              '<polygon points="18,28 88,28 88,68 18,68" fill="#D9DCDF"/><polygon points="18,28 34,18 104,18 88,28" fill="#EEF0F2"/><polygon points="88,28 104,18 104,58 88,68" fill="#B2B7BC"/>'
              '<path d="M35 28v40M53 28v40M70 28v40M18 41h70M18 54h70" stroke="#9AA0A6" stroke-width="1.2" fill="none"/>')
    open_carton = ('<polygon points="30,40 24,18 58,12 60,40" fill="#E2AA66"/><polygon points="60,40 58,12 96,16 90,40" fill="#D49A52"/>'
                   '<polygon points="30,40 90,40 90,78 30,78" fill="#C98F4A"/><polygon points="30,40 60,34 90,40 60,46" fill="#7A5226"/>'
                   '<path d="M30 40h60" stroke="#A8743A" stroke-width="1.5"/>')
    closed = ('<polygon points="30,40 48,26 106,26 88,40" fill="#E2AA66"/><polygon points="88,40 106,26 106,64 88,78" fill="#A9733A"/>'
              '<polygon points="30,40 88,40 88,78 30,78" fill="#C98F4A"/><polygon points="55,40 63,40 81,26 73,26" fill="#EADBB4"/><rect x="55" y="40" width="8" height="38" fill="#EADBB4"/>')
    trolley = ('<rect x="28" y="14" width="64" height="50" fill="none" stroke="#B8BEC4" stroke-width="2"/>'
               '<path d="M28 26h64M28 38h64M28 50h64M44 14v50M60 14v50M76 14v50" stroke="#B8BEC4" stroke-width="1.4" fill="none"/>'
               '<path d="M92 14l16-6" stroke="#B8BEC4" stroke-width="2.4" fill="none" stroke-linecap="round"/>'
               '<rect x="24" y="64" width="72" height="6" fill="#8B949B"/>'
               '<circle cx="34" cy="78" r="6" fill="#2B2F33" stroke="#9AA3AB" stroke-width="2"/><circle cx="86" cy="78" r="6" fill="#2B2F33" stroke="#9AA3AB" stroke-width="2"/>')
    return {name: _wrap(body, box) for name, body in
            (("thumb_sku_pallet", pallet), ("thumb_open_carton", open_carton), ("thumb_closed_carton", closed), ("thumb_carried_trolley", trolley),
             ("thumb_empty_trolley", trolley))}


def names() -> list:
    return sorted({*_line_icons("#000000"), *_circle_icons(), *_thumbs()})


def svg(name: str, color: str = "#E8EBED") -> str:
    if name in _thumbs():
        return _thumbs()[name]
    body = {**_line_icons(color), **_circle_icons()}.get(name)
    if body is None:
        raise KeyError(f"No icon named {name!r}")
    return _wrap(body)


def icon_path(name: str, color: str = "#E8EBED") -> str:
    """Write the SVG to a cache folder (once) and return its path with forward slashes, ready for ui.Image."""
    text = svg(name, color)
    digest = hashlib.sha1(text.encode()).hexdigest()[:8]
    folder = Path(tempfile.gettempdir()) / "warehouse_ui_icons"
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}_{digest}.svg"
    if not path.exists():
        path.write_text(text, encoding="utf-8")
    return path.as_posix()
