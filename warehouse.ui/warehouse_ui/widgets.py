"""omni.ui widgets in the look of the Simulator and WMS design references. Needs Kit; keep logic out of here (see the view-models)."""
from contextlib import contextmanager
import textwrap

import omni.ui as ui

from . import icons
from .theme import COLORS as C, SIZES as S, chip_colors, dot_color, status_kind

ICON = "#E8EBED"

STYLE = {
    "Label": {"color": C["text"], "font_size": S["body"]},
    "Label::muted": {"color": C["muted"], "font_size": S["body"]},
    "Label::small": {"color": C["muted"], "font_size": S["small"]},
    "Label::title": {"color": C["text"], "font_size": S["title"]},
    "Label::section": {"color": C["text"], "font_size": S["section"]},
    "Label::number": {"color": C["text"], "font_size": S["big_number"]},
    "Label::green": {"color": C["green_text"], "font_size": S["body"]},
    "Label::amber": {"color": C["amber"], "font_size": S["body"]},
    "Label::off": {"color": C["faint"], "font_size": S["body"]},
    "Rectangle::window": {"background_color": C["window"]},
    "ScrollingFrame": {"background_color": C["window"]},
    "StringField": {"background_color": C["panel_alt"], "color": C["text"], "border_radius": 4, "padding": 6},
    "IntField": {"background_color": C["panel_alt"], "color": C["text"], "border_radius": 4, "padding": 6},
    "ComboBox": {"background_color": C["panel_alt"], "color": C["text"], "border_radius": 4, "padding": 6, "secondary_color": C["panel_alt"]},
    "Rectangle::panel": {"background_color": C["panel"], "border_color": C["border"], "border_width": 1, "border_radius": S["radius"]},
    "Rectangle::header": {"background_color": C["panel_alt"], "border_radius": 4},
    "Rectangle::row": {"background_color": 0x00000000},
    "Rectangle::row:hovered": {"background_color": C["panel_alt"]},
    "Rectangle::selected": {"background_color": C["green_select"], "border_color": C["green"], "border_width": 1},
    "Rectangle::input": {"background_color": C["panel_alt"], "border_color": C["border"], "border_width": 1, "border_radius": 4},
    "Rectangle::button": {"background_color": C["button"], "border_color": C["border"], "border_width": 1, "border_radius": 6},
    "Rectangle::button:hovered": {"background_color": C["button_hover"]},
    "Rectangle::primary": {"background_color": C["primary"], "border_radius": 6},
    "Rectangle::primary:hovered": {"background_color": C["primary_hover"]},
    "Rectangle::button_off": {"background_color": C["button_off"], "border_color": C["border"], "border_width": 1, "border_radius": 6},
    "Rectangle::tab_on": {"background_color": C["green"]},
    "Rectangle::tab_off": {"background_color": 0x00000000},
    "Rectangle::rule": {"background_color": C["border"]},
    "Rectangle::line_done": {"background_color": C["green"]},
    "Rectangle::line_current": {"background_color": C["amber"]},
    "Rectangle::line_pending": {"background_color": C["faint"]},
    "Rectangle::line_blue": {"background_color": C["info"]},
}


def apply_style(window):
    window.frame.style = STYLE


def _icon(name, size=16, color=ICON):
    return ui.Image(icons.icon_path(name, color), width=size, height=size, fill_policy=ui.FillPolicy.PRESERVE_ASPECT_FIT)


def _clicked(widget, fn):
    widget.set_mouse_pressed_fn(lambda x, y, button, mod: fn() if button == 0 and fn else None)


GLYPHS = {"—": "-", "–": "-", "→": "->", "…": "...", "×": "x", "●": "o", "○": "o", "✔": "ok", "✖": "x", "’": "'", "“": '"', "”": '"', "·": "|"}


def clean(text):
    """The Kit font has no em dash, arrows or bullet glyphs (they show as '?'), so swap them for plain characters."""
    text = str(text)
    for glyph, plain in GLYPHS.items():
        text = text.replace(glyph, plain)
    return text


LABEL_HEIGHT = {"title": 30, "section": 24, "number": 28, "small": 18}


def label(text, name=None, **kw):
    kw.setdefault("alignment", ui.Alignment.LEFT_CENTER)
    kw.setdefault("height", LABEL_HEIGHT.get(name, 20))  # a Label with no explicit height stretches to fill its stack
    return ui.Label(clean(text), name=name or "", **kw)


@contextmanager
def inset(left=14, top=10, right=14, spacing=8):
    """Padding without style margins (an omni.ui margin set on a container cascades to every child)."""
    with ui.HStack(spacing=0):
        ui.Spacer(width=left)
        with ui.VStack(spacing=spacing):
            if top:
                ui.Spacer(height=top)
            yield
        ui.Spacer(width=right)


@contextmanager
def panel(title=None, height=0, subtitle=None, margin=14):
    """A rounded card. Put the contents in the `with` block."""
    with ui.ZStack(height=height):
        ui.Rectangle(name="panel")
        with inset(margin, 10, margin):
            if title:
                with ui.HStack(height=24, spacing=12):
                    label(title, "section", width=ui.Pixel(len(title) * 9 + 12))
                    if subtitle:
                        label(subtitle, "small")
            yield


def header(title, subtitle, buttons=()):
    """Logo, title and subtitle on the left, the action buttons on the right. Returns the title and subtitle labels."""
    with ui.HStack(height=64, spacing=12):
        ui.Spacer(width=6)
        with ui.VStack(width=46):
            ui.Spacer()
            _icon("logo", 46, "#76B900")
            ui.Spacer()
        with ui.VStack(spacing=0, width=ui.Pixel(330)):
            ui.Spacer()
            heading = label(title, "title", height=30, width=ui.Pixel(320))
            sub = label(subtitle, "muted", height=18)
            ui.Spacer()
        ui.Spacer()
        for button in buttons:
            button.build(center=True)
    return heading, sub


def toolbar(buttons=(), title=None):
    """The action row at the top of a page that lives inside another window: an optional section title on the left, buttons on the right."""
    with ui.HStack(height=44, spacing=10):
        if title:
            label(title, "section", width=ui.Pixel(len(title) * 9 + 20), height=44)
        ui.Spacer()
        for button in buttons:
            button.build(center=True)


class IconButton:
    """A rounded button with an optional icon. `enabled`, `text` and `visible` can be changed after it is built."""

    def __init__(self, text, icon=None, on_click=None, primary=False, width=0, height=34):
        self._text, self._icon, self._on_click = text, icon, on_click
        self._primary, self._width, self._height = primary, width, height
        self._enabled = True
        self._visible = True
        self._outer = self._rect = self._label = self._image = None

    def build(self, center=False):
        """Create the button in the current layout. center=True wraps it in a column that centres it vertically (for headers)."""
        height = self._height
        self._outer = ui.VStack(width=ui.Pixel(self.width_px), height=0 if not center else ui.Fraction(1), visible=self._visible)
        with self._outer:
            if center:
                ui.Spacer()
            with ui.ZStack(width=ui.Pixel(self.width_px), height=height):
                self._rect = ui.Rectangle(name=self._style_name())
                with ui.HStack(spacing=8):
                    ui.Spacer()
                    if self._icon:
                        with ui.VStack(width=16):
                            ui.Spacer()
                            self._image = ui.Image(icons.icon_path(self._icon, self._icon_color()), width=16, height=16)
                            ui.Spacer()
                    self._label = ui.Label(self._text, alignment=ui.Alignment.CENTER, width=ui.Pixel(len(self._text) * 7 + 6),
                                           style={"color": self._text_color(), "font_size": S["body"]})
                    ui.Spacer()
            if center:
                ui.Spacer()
        _clicked(self._rect, self._fire)
        return self

    @property
    def width_px(self):
        return self._width or max(84, len(self._text) * 7 + (46 if self._icon else 30))

    def _style_name(self):
        return "button_off" if not self._enabled else "primary" if self._primary else "button"

    def _text_color(self):
        return C["faint"] if not self._enabled else 0xFFFFFFFF if self._primary else C["text"]

    def _icon_color(self):
        return "#5F6972" if not self._enabled else "#FFFFFF" if self._primary else "#E8EBED"

    def _fire(self):
        if self._enabled and self._on_click:
            self._on_click()

    def _refresh(self):
        if self._rect is None:
            return
        self._rect.name = self._style_name()
        self._label.text = self._text
        self._label.style = {"color": self._text_color(), "font_size": S["body"]}
        if self._image is not None:
            self._image.source_url = icons.icon_path(self._icon, self._icon_color())

    @property
    def enabled(self):
        return self._enabled

    @enabled.setter
    def enabled(self, value):
        self._enabled = bool(value)
        self._refresh()

    @property
    def text(self):
        return self._text

    @text.setter
    def text(self, value):
        self._text = value
        self._refresh()

    @property
    def visible(self):
        return self._visible

    @visible.setter
    def visible(self, value):
        self._visible = bool(value)
        if self._outer is not None:
            self._outer.visible = self._visible


def chip_width(text):
    return len(text) * 8 + 24


def chip(text, kind=None, width=None):
    """A small rounded status pill; the colour follows `kind` (ok / warn / off / bad), or the wording when kind is None."""
    background, color = chip_colors(kind or status_kind(text))
    with ui.ZStack(width=width or ui.Pixel(chip_width(text)), height=22):
        ui.Rectangle(style={"background_color": background, "border_radius": 5})
        ui.Label(clean(text), alignment=ui.Alignment.CENTER, style={"color": color, "font_size": S["small"] + 1})


def dot(kind, size=14):
    with ui.VStack(width=size + 4):
        ui.Spacer()
        ui.Circle(radius=size / 2, size_policy=ui.CircleSizePolicy.FIXED, style={"background_color": dot_color(kind)})
        ui.Spacer()


def check_chip(text, ok=True):
    """Footer item: a green check (or amber warning) circle followed by text (long text is cut so it cannot widen the window)."""
    text = clean(text)
    text = text if len(text) <= 90 else text[:87] + "..."
    with ui.HStack(width=ui.Pixel(len(text) * 7 + 40), spacing=8):
        _icon("ok_circle" if ok else "bad_circle", 20)
        label(text, "" if ok else "amber")


def tile(icon, number, caption, width_px=150):
    """Summary tile: icon, big number, caption."""
    with ui.ZStack(width=ui.Pixel(width_px), height=78):
        ui.Rectangle(name="panel")
        with ui.HStack(spacing=10):
            ui.Spacer(width=8)
            with ui.VStack(width=44):
                ui.Spacer()
                _icon(icon, 36, "#98A2AB")
                ui.Spacer()
            with ui.VStack(spacing=0, width=ui.Pixel(max(60, width_px - 90))):
                ui.Spacer()
                label(str(number), "number", height=28)
                label(caption, "small", height=18)
                ui.Spacer()


class TabBar:
    """A row of tabs with a green underline on the selected one."""

    def __init__(self, names, selected, on_select):
        self.names, self.selected, self.on_select = list(names), selected, on_select
        self._rects = {}
        self.row = None

    def build(self):
        with ui.VStack(height=44, spacing=0):
            self.row = ui.HStack(height=40, spacing=0)
            with self.row:
                for name in self.names:
                    with ui.ZStack(width=ui.Pixel(len(name) * 9 + 44)):
                        hit = ui.Rectangle(name="row")
                        with ui.VStack(spacing=0):
                            ui.Label(name, alignment=ui.Alignment.CENTER,
                                     style={"color": C["text"] if name == self.selected else C["muted"], "font_size": S["body"] + 1})
                            self._rects[name] = ui.Rectangle(height=3, name="tab_on" if name == self.selected else "tab_off")
                    _clicked(hit, lambda n=name: self.on_select(n))
            ui.Rectangle(height=1, name="rule")
        return self


def table(columns, rows, selected=None, on_select=None, row_height=None):
    """columns: [(title, width_px or 0 for stretch)]. A cell is text, ('chip', text[, kind]) or ('dot', kind, text).

    Rows are clickable when on_select is given; the selected row gets the green highlight from the reference.
    """
    height = row_height or S["row"]
    with ui.VStack(spacing=2):
        with ui.ZStack(height=30):
            ui.Rectangle(name="header")
            with ui.HStack():
                ui.Spacer(width=10)
                for title, width in columns:
                    label(title, "muted", width=ui.Pixel(width) if width else ui.Fraction(1), height=30)
        for index, cells in enumerate(rows):
            with ui.ZStack(height=height):
                rect = ui.Rectangle(name="selected" if index == selected else "row")
                with ui.HStack(spacing=0):
                    ui.Spacer(width=10)
                    for (title, width), cell in zip(columns, cells):
                        w = ui.Pixel(width) if width else ui.Fraction(1)
                        with ui.HStack(width=w):
                            _cell(cell, height)
            if on_select:
                _clicked(rect, lambda i=index: on_select(i))


def _cell(cell, height):
    if isinstance(cell, tuple) and cell[0] == "chip":
        with ui.VStack(width=ui.Pixel(chip_width(cell[1]))):
            ui.Spacer()
            chip(cell[1], cell[2] if len(cell) > 2 else None)
            ui.Spacer()
        ui.Spacer()
    elif isinstance(cell, tuple) and cell[0] == "dot":
        dot(cell[1])
        label(cell[2], "green" if cell[1] == "ok" else "amber" if cell[1] == "warn" else "", height=height)
    else:
        label(cell, height=height)


def form_row(name, value, name_width=120):
    with ui.HStack(height=34, spacing=10):
        label(name, "muted", width=ui.Pixel(name_width), height=34)
        with ui.ZStack():
            ui.Rectangle(name="input")
            with ui.HStack():
                ui.Spacer(width=10)
                label(value, height=34)


def stepper(steps):
    """steps: [(label, 'done' | 'current' | 'pending')]. Circles joined by a line that turns grey after the current step."""
    count = len(steps)
    with ui.ZStack(height=70):
        with ui.HStack():
            ui.Spacer(width=ui.Fraction(0.5))
            for index in range(count - 1):
                state = steps[index + 1][1] if steps[index][1] == "done" else "pending"
                with ui.VStack(width=ui.Fraction(1)):
                    ui.Spacer(height=15)
                    ui.Rectangle(height=3, name="line_" + ("done" if state == "done" else "current" if state == "current" else "pending"))
            ui.Spacer(width=ui.Fraction(0.5))
        with ui.HStack():
            for text, state in steps:
                with ui.VStack(width=ui.Fraction(1), spacing=4):
                    with ui.HStack(height=32):
                        ui.Spacer()
                        _icon({"done": "step_done", "current": "step_current"}.get(state, "step_pending"), 32)
                        ui.Spacer()
                    label(text, "" if state != "pending" else "muted", alignment=ui.Alignment.CENTER, height=22)


def field(kind="string", **kw):
    """A text or integer entry with the dark input box behind it (the field's own background is not visible on the dark panels)."""
    with ui.ZStack(**({"width": kw.pop("width")} if "width" in kw else {}), height=34):
        ui.Rectangle(name="input")
        widget = (ui.IntField if kind == "int" else ui.StringField)(height=34, style={"background_color": 0x00000000})
    return widget


def rule(height=1):
    ui.Rectangle(height=height, name="rule")


def icon_image(name, size=16, color=ICON):
    return _icon(name, size, color)


def thumb_card(thumb, caption, subs=(), width_px=220):
    with ui.ZStack(width=ui.Pixel(width_px), height=96):
        ui.Rectangle(name="panel")
        with ui.HStack(spacing=10):
            ui.Spacer(width=8)
            ui.Image(icons.icon_path(thumb), width=96, height=80, fill_policy=ui.FillPolicy.PRESERVE_ASPECT_FIT)
            with ui.VStack(spacing=0, width=ui.Pixel(max(60, width_px - 124))):
                ui.Spacer()
                label(caption, "", height=22)
                for sub in subs:
                    label(sub, "small", height=18)
                ui.Spacer()


def table_height(row_count, row_height=None, extra=0):
    """Height of a panel that holds a titled table with this many rows."""
    return 10 + 24 + 8 + 30 + row_count * ((row_height or S["row"]) + 2) + 14 + extra


def info_line(text, icon="info", color="#98A2AB", height=22):
    with ui.HStack(height=height, spacing=8):
        with ui.VStack(width=18):
            ui.Spacer()
            _icon(icon, 16, color)
            ui.Spacer()
        label(text, "muted", height=height)


class StatusPill:
    """Header pill with a status dot and text (for example 'WMS connected'); `set` changes it after it is built."""

    def __init__(self, text="", ok=False):
        self._text, self._ok = text, ok
        self._label = self._dot = self._outer = None

    @property
    def width_px(self):
        return max(150, len(self._text) * 8 + 50)

    def build(self, center=True):
        self._outer = ui.VStack(width=ui.Pixel(self.width_px))
        with self._outer:
            ui.Spacer()
            with ui.ZStack(height=34):
                ui.Rectangle(name="button")
                with ui.HStack(spacing=8):
                    ui.Spacer(width=10)
                    self._dot = ui.VStack(width=14)
                    with self._dot:
                        ui.Spacer()
                        self._circle = ui.Circle(radius=6, size_policy=ui.CircleSizePolicy.FIXED, style={"background_color": dot_color("ok" if self._ok else "warn")})
                        ui.Spacer()
                    self._label = ui.Label(clean(self._text), style={"color": C["green_text"] if self._ok else C["amber"], "font_size": S["body"]})
            ui.Spacer()
        return self

    def set(self, text, ok):
        self._text, self._ok = text, ok
        if self._label is not None:
            self._label.text = clean(text)
            self._label.style = {"color": C["green_text"] if ok else C["amber"], "font_size": S["body"]}
            self._circle.style = {"background_color": dot_color("ok" if ok else "warn")}


class StatusLabel:
    """A single-line status Label whose text is cleaned for the Kit font; a leading ● / ○ marker is dropped (colour carries it)."""

    def __init__(self, text="", width=None, alignment=None, **kw):
        extra = {"width": width} if width is not None else {}
        self._label = ui.Label("", height=24, alignment=alignment or ui.Alignment.LEFT_CENTER, **extra, **kw)
        self.text = text

    @property
    def text(self):
        return self._text

    @text.setter
    def text(self, value):
        self._text = str(value)
        shown = clean(self._text.lstrip("●○ ") if self._text[:1] in "●○" else self._text)
        self._label.text = shown if len(shown) <= 150 else shown[:147] + "..."

    @property
    def style(self):
        return self._label.style

    @style.setter
    def style(self, value):
        self._label.style = value

    @property
    def visible(self):
        return self._label.visible

    @visible.setter
    def visible(self, value):
        self._label.visible = bool(value)


class TextBlock:
    """Several lines of text with a height that follows the line count; assign `.text` to change it."""

    LINE = 20

    def __init__(self, text="", name="", width_chars=110):
        self._name, self._width_chars = name, width_chars
        self._label = ui.Label("", name=name, height=self.LINE, alignment=ui.Alignment.LEFT_TOP)
        self.text = text

    @property
    def text(self):
        return self._text

    @text.setter
    def text(self, value):
        self._text = str(value)
        lines = []
        for raw in clean(self._text).split("\n") or [""]:
            lines += textwrap.wrap(raw, self._width_chars, subsequent_indent="  " if raw.startswith("  ") else "") or [""]
        self._label.text = "\n".join(lines)
        self._label.height = ui.Pixel(max(1, len(lines)) * self.LINE)

    @property
    def visible(self):
        return self._label.visible

    @visible.setter
    def visible(self, value):
        self._label.visible = bool(value)
