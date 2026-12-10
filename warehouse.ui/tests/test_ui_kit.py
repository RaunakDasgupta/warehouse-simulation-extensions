import importlib.util
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "warehouse_ui"


def load():
    import types

    package = types.ModuleType("warehouse_ui_test")
    package.__path__ = [str(PACKAGE)]
    sys.modules["warehouse_ui_test"] = package
    import importlib

    return importlib.import_module("warehouse_ui_test.theme"), importlib.import_module("warehouse_ui_test.icons")


theme, icons = load()


def test_the_hub_gives_the_simulator_the_pages_other_extensions_register():
    import importlib

    hub = importlib.import_module("warehouse_ui_test.hub")
    wms, newer = object(), object()
    hub.register("WMS", wms)
    assert hub.get("WMS") is wms and "WMS" in hub.names()
    hub.unregister("WMS", newer)  # a stale owner cannot remove the current page
    assert hub.get("WMS") is wms
    hub.unregister("WMS", wms)
    assert hub.get("WMS") is None


def test_colours_convert_to_omni_ui_byte_order():
    assert theme.rgb("#76B900") == 0xFF00B976  # alpha, blue, green, red
    assert theme.rgb("#102030", 128) == 0x80302010
    with pytest.raises(ValueError):
        theme.rgb("76B900")


def test_status_wording_maps_to_the_reference_colours():
    kinds = {text: theme.status_kind(text) for text in ("Ready for dispatch", "To packing", "Queued", "Unknown: reconcile", "Allowed", "Disabled", "Released", "Reserved / empty")}
    assert kinds == {"Ready for dispatch": "ok", "To packing": "warn", "Queued": "off", "Unknown: reconcile": "bad",
                     "Allowed": "ok", "Disabled": "off", "Released": "ok", "Reserved / empty": "warn"}
    assert theme.chip_colors("ok")[0] == theme.COLORS["green_chip"] and theme.dot_color("warn") == theme.COLORS["amber"]


@pytest.mark.parametrize("name", icons.names())
def test_every_icon_is_well_formed_svg(name):
    root = ET.fromstring(icons.svg(name, "#FFFFFF"))
    assert root.tag.endswith("svg") and root.attrib["viewBox"] and len(list(root)) >= 1


def test_icon_files_are_cached_and_colour_specific(tmp_path, monkeypatch):
    monkeypatch.setattr(icons.tempfile, "gettempdir", lambda: str(tmp_path))
    first, again = icons.icon_path("play", "#FFFFFF"), icons.icon_path("play", "#FFFFFF")
    other = icons.icon_path("play", "#000000")
    assert first == again != other and Path(first).read_text().startswith("<svg") and "\\" not in first
    with pytest.raises(KeyError):
        icons.svg("nope")
