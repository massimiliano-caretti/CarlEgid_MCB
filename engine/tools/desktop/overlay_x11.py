"""
The desktop agent's ink on an X11 screen (DESK-05): a STANDALONE program (overlay_window.py starts it with a system
Python; it never imports the engine and the engine never imports it). Needs libX11, libXext and pycairo; GTK 3 through
PyGObject (the bar) and AyatanaAppIndicator3 (the tray icon) are used when present.

  ink window   one override-redirect window over the whole screen with a 32-bit ARGB visual and an EMPTY input shape
               (X Shape extension): the X server hands every click, wheel and key to the window under it, as if the ink
               were not there; no window manager ever sees it, it never takes the focus. The ink (virtual pointer,
               arrows, boxes, circles, highlights, notes) is drawn by cairo into an image in memory and only the
               changed rectangle is sent (XPutImage). No animation: idle, it costs no CPU
  bar          (GTK 3) a small undecorated window kept above the others, movable by dragging, that never takes the
               focus: the mode, listening / capturing, the target and the next action, Clear and Stop
  tray         an AppIndicator icon (StatusNotifierItem) with Stop / Clear / Show the bar, where the desktop shows one
  shortcuts    the configured key combinations grabbed on the X root window (X11: whatever has the focus; XWayland:
               only while an X window has it), each one reported to the engine, which decides
  hide / show  the frames' fence: the ink and the bar are unmapped and the X server synchronised BEFORE the ack, so a
               frame grabbed after the ack holds none of them. On a plain X server with no compositing manager (rare
               today) the window's own shape is the ink (its transparent pixels would show black there) and the
               top-level windows are redirected automatically (Composite) while this program runs, so the server keeps
               the pixels under the ink and puts them back the moment it is unmapped, with no repaint by the programs
               under it (a compositing manager, Mutter or XWayland already keep them)

Protocol, one JSON object per line. In (stdin): {"op": "draw", "seq", "items", "bar"}, {"op": "hide" | "show" | "ping",
"seq"}, {"op": "quit"}. Out (stdout): {"ready": 1, ...} first, {"ack": seq, "op", "ms"}, {"event": "stop" | "clear" |
"bar" | "key", "name"}. The end of stdin ends the program: it never outlives the engine.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import select
import sys
import time

try:
    import cairo                          # pycairo of the system Python that runs this program
except ImportError:                       # main() says so: the engine falls back to the interface's ink
    cairo = None

INK = (1.0, 0.62, 0.11)                   # amber outlined in near-black: readable on light and dark screens
OUTLINE = (0.07, 0.07, 0.09)
NOTE_BG = (0.09, 0.09, 0.12, 0.88)
MARGIN = 40                               # around an item's box: its outline, its label
MODIFIERS = {"ctrl": 1 << 2, "control": 1 << 2, "shift": 1 << 0, "alt": 1 << 3, "super": 1 << 6, "win": 1 << 6}
LOCKS = (0, 1 << 1, 1 << 4, (1 << 1) | (1 << 4))      # CapsLock, NumLock: a shortcut works with either on
EXPOSE, KEY_PRESS = 12, 2


def _out(message: dict) -> None:
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()


# --------------------------------------------------------------------------- #
# Xlib through ctypes
# --------------------------------------------------------------------------- #

class _VisualInfo(ctypes.Structure):
    _fields_ = [("visual", ctypes.c_void_p), ("visualid", ctypes.c_ulong), ("screen", ctypes.c_int),
                ("depth", ctypes.c_int), ("class_", ctypes.c_int), ("red_mask", ctypes.c_ulong),
                ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong), ("colormap_size", ctypes.c_int),
                ("bits_per_rgb", ctypes.c_int)]


class _WindowAttributes(ctypes.Structure):
    _fields_ = [("background_pixmap", ctypes.c_ulong), ("background_pixel", ctypes.c_ulong),
                ("border_pixmap", ctypes.c_ulong), ("border_pixel", ctypes.c_ulong), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("event_mask", ctypes.c_long),
                ("do_not_propagate_mask", ctypes.c_long), ("override_redirect", ctypes.c_int),
                ("colormap", ctypes.c_ulong), ("cursor", ctypes.c_ulong)]


def _typed(x11, xext) -> None:
    v, ul, i, ui = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_uint
    for name, restype, argtypes in (
            ("XOpenDisplay", v, [ctypes.c_char_p]), ("XDefaultRootWindow", ul, [v]), ("XDefaultScreen", i, [v]),
            ("XDisplayWidth", i, [v, i]), ("XDisplayHeight", i, [v, i]), ("XSync", i, [v, i]), ("XFlush", i, [v]),
            ("XInternAtom", ul, [v, ctypes.c_char_p, i]), ("XGetSelectionOwner", ul, [v, ul]),
            ("XMatchVisualInfo", i, [v, i, i, i, ctypes.POINTER(_VisualInfo)]),
            ("XCreateColormap", ul, [v, ul, v, i]),
            ("XCreateWindow", ul, [v, ul, i, i, ui, ui, ui, i, ui, v, ul, ctypes.POINTER(_WindowAttributes)]),
            ("XMapRaised", i, [v, ul]), ("XUnmapWindow", i, [v, ul]), ("XCreateGC", v, [v, ul, ul, v]),
            ("XCreateImage", v, [v, v, ui, i, i, ctypes.c_char_p, ui, ui, i, i]),
            ("XPutImage", i, [v, ul, v, v, i, i, i, i, ui, ui]), ("XFree", i, [v]),
            ("XConnectionNumber", i, [v]), ("XPending", i, [v]), ("XNextEvent", i, [v, v]),
            ("XStringToKeysym", ul, [ctypes.c_char_p]), ("XKeysymToKeycode", ctypes.c_ubyte, [v, ul]),
            ("XGrabKey", i, [v, i, ui, ul, i, i, i]), ("XStoreName", i, [v, ul, ctypes.c_char_p]),
            ("XCreateBitmapFromData", ul, [v, ul, v, ui, ui]), ("XFreePixmap", i, [v, ul])):
        function = getattr(x11, name)
        function.restype, function.argtypes = restype, argtypes
    xext.XShapeCombineRectangles.argtypes = [v, ul, i, i, i, v, i, i, i]
    xext.XShapeCombineMask.argtypes = [v, ul, i, i, i, ul, i]


class Ink:
    """The override-redirect ARGB window, its cairo image, the key grabs: one X connection."""

    def __init__(self):
        self.x11, self.xext = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXext.so.6")
        _typed(self.x11, self.xext)
        self.x11.XSetErrorHandler.restype = ctypes.c_void_p
        self._errors = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda _d, _e: 0)
        self.x11.XSetErrorHandler(self._errors)          # a key another program already grabbed is not fatal
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError("no X display")
        self.root = self.x11.XDefaultRootWindow(self.display)
        screen = self.x11.XDefaultScreen(self.display)
        self.size = (self.x11.XDisplayWidth(self.display, screen), self.x11.XDisplayHeight(self.display, screen))
        info = _VisualInfo()
        if not self.x11.XMatchVisualInfo(self.display, screen, 32, 4, ctypes.byref(info)):   # TrueColor
            raise RuntimeError("no 32-bit ARGB visual: the X server cannot show a transparent window")
        self.visual = info.visual
        attributes = _WindowAttributes(background_pixel=0, border_pixel=0, override_redirect=1,
                                       event_mask=1 << 15,                                  # ExposureMask
                                       colormap=self.x11.XCreateColormap(self.display, self.root, info.visual, 0))
        mask = (1 << 1) | (1 << 3) | (1 << 9) | (1 << 11) | (1 << 13)  # BackPixel BorderPixel OverrideRedirect EventMask Colormap
        self.window = self.x11.XCreateWindow(self.display, self.root, 0, 0, self.size[0], self.size[1], 0, 32, 1,
                                             info.visual, mask, ctypes.byref(attributes))
        self.x11.XStoreName(self.display, self.window, b"CarlEgid ink")
        # ShapeInput (2), no rectangle, ShapeSet: the window takes no pointer input anywhere
        self.xext.XShapeCombineRectangles(self.display, self.window, 2, 0, 0, None, 0, 0, 0)
        self.gc = self.x11.XCreateGC(self.display, self.window, 0, None)
        self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *self.size)    # premultiplied ARGB: the X visual's own
        self.data = self.surface.get_data()
        self.buffer = (ctypes.c_char * len(self.data)).from_buffer(self.data)
        self.items: list[dict] = []
        self.drawn = None                                     # the box holding the ink drawn now
        self.mapped = False
        self.composited = bool(self.x11.XGetSelectionOwner(self.display,
                                                           self.x11.XInternAtom(self.display, b"_NET_WM_CM_S0", 0)))
        self.redirected = False
        # No compositing manager: the server shows an ARGB window's pixels as they are, its transparent ones black.
        # The window's own shape is then the ink (its bounding shape, cut from the image's alpha): around the ink the
        # windows below show as they are (a highlight's tint is left out: its outline stays)
        self.shaped = not self.composited and sys.byteorder == "little"
        self.grabbed: dict[tuple[int, int], str] = {}

    # ---- the frames' pixels under the ink
    def redirect_automatic(self) -> bool:
        try:
            composite = ctypes.CDLL("libXcomposite.so.1")
        except OSError:
            return False
        composite.XCompositeRedirectSubwindows.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
        composite.XCompositeRedirectSubwindows(self.display, self.root, 0)    # CompositeRedirectAutomatic
        self.x11.XSync(self.display, 0)
        self.redirected = True
        return True

    # ---- drawing
    def set_items(self, items: list[dict]) -> None:
        box = _union(self.drawn, _bounds(items, self.size))
        self.items = items
        if box is None:
            return
        cr = cairo.Context(self.surface)
        cr.rectangle(*box)
        cr.clip()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        for item in items:
            draw_item(cr, item)
        self.surface.flush()
        self.drawn = _bounds(items, self.size)
        if self.shaped and self.drawn is not None:
            self._shape(self.drawn)
        self.show(bool(items), box)

    def _shape(self, box) -> None:
        """The window's bounding shape = the opaque pixels of the ink in `box` (an A1 mask; outside it, nothing).
        A1 rows of a multiple of 32 pixels are, on a little-endian machine, exactly an X bitmap's bytes."""
        x, y, width, height = box
        width = (width + 31) // 32 * 32
        mask = cairo.ImageSurface(cairo.FORMAT_A1, width, height)
        cr = cairo.Context(mask)
        cr.set_source_surface(self.surface, -x, -y)
        cr.paint()
        mask.flush()
        bits = mask.get_data()
        pixmap = self.x11.XCreateBitmapFromData(self.display, self.window,
                                                (ctypes.c_char * len(bits)).from_buffer(bits), width, height)
        self.xext.XShapeCombineMask(self.display, self.window, 0, x, y, pixmap, 0)   # ShapeBounding, ShapeSet
        self.x11.XFreePixmap(self.display, pixmap)

    def _put(self, box) -> None:
        x, y, width, height = box
        stride = self.surface.get_stride()
        image = self.x11.XCreateImage(self.display, self.visual, 32, 2, 0, ctypes.cast(self.buffer, ctypes.c_char_p),
                                      self.size[0], self.size[1], 32, stride)
        self.x11.XPutImage(self.display, self.window, self.gc, image, x, y, x, y, width, height)
        self.x11.XFree(image)                                 # the struct only: the pixels are cairo's

    def show(self, wanted: bool, box=None) -> None:
        if wanted and not self.mapped:
            self.x11.XMapRaised(self.display, self.window)
            self.mapped = True
            box = self.drawn                                  # its Expose repaints the rest
        elif not wanted and self.mapped:
            self.x11.XUnmapWindow(self.display, self.window)
            self.mapped = False
        if self.mapped and box is not None:
            self._put(box)

    def expose(self) -> None:
        if self.mapped and self.drawn is not None:
            self._put(self.drawn)

    def sync(self) -> None:
        self.x11.XSync(self.display, 0)

    # ---- shortcuts
    def grab(self, combos: dict[str, str]) -> None:
        for name, combo in combos.items():
            parts = [part.strip().lower() for part in str(combo or "").split("+") if part.strip()]
            if not parts or any(part not in MODIFIERS for part in parts[:-1]):
                continue
            mask = 0
            for part in parts[:-1]:
                mask |= MODIFIERS[part]
            keysym = self.x11.XStringToKeysym(parts[-1].encode())
            code = self.x11.XKeysymToKeycode(self.display, keysym) if keysym else 0
            if not code:
                continue
            for lock in LOCKS:
                self.x11.XGrabKey(self.display, code, mask | lock, self.root, 0, 1, 1)   # GrabModeAsync
            self.grabbed[(code, mask)] = name
        self.sync()

    def events(self) -> list[str]:
        """The X events waiting: Expose repainted, the grabbed keys' names returned."""
        names = []
        event = (ctypes.c_long * 24)()
        while self.x11.XPending(self.display):
            self.x11.XNextEvent(self.display, event)
            raw = bytes(event)
            kind = int.from_bytes(raw[0:4], sys.byteorder)
            if kind == EXPOSE:
                self.expose()
            elif kind == KEY_PRESS:                           # XKeyEvent (LP64): state at 80, keycode at 84
                state = int.from_bytes(raw[80:84], sys.byteorder) & ~LOCKS[3] & 0xFF
                name = self.grabbed.get((int.from_bytes(raw[84:88], sys.byteorder), state))
                if name:
                    names.append(name)
        self.x11.XFlush(self.display)
        return names


def _bounds(items: list[dict], size) -> tuple[int, int, int, int] | None:
    box = None
    for item in items:
        x, y = float(item.get("x", 0)), float(item.get("y", 0))
        if item.get("kind") == "arrow":
            x2, y2 = float(item.get("x2", x)), float(item.get("y2", y))
            part = (min(x, x2), min(y, y2), abs(x2 - x), abs(y2 - y))
        elif item.get("kind") == "circle":
            r = float(item.get("r", 24))
            part = (x - r, y - r, 2 * r, 2 * r)
        elif item.get("kind") in ("box", "highlight"):
            part = (x, y, float(item.get("w", 0)), float(item.get("h", 0)))
        else:
            part = (x, y, 0, 0)
        extra = 420 if item.get("label") or item.get("kind") == "note" else 0     # the label to the right
        part = (part[0] - MARGIN, part[1] - MARGIN, part[2] + 2 * MARGIN + extra, part[3] + 2 * MARGIN + 30)
        box = _union(box, part)
    if box is None:
        return None
    left, top = max(0, int(box[0])), max(0, int(box[1]))
    right, bottom = min(size[0], int(math.ceil(box[0] + box[2]))), min(size[1], int(math.ceil(box[1] + box[3])))
    return (left, top, right - left, bottom - top) if right > left and bottom > top else None


def _union(a, b):
    if a is None or b is None:
        return a or b
    left, top = min(a[0], b[0]), min(a[1], b[1])
    return (left, top, max(a[0] + a[2], b[0] + b[2]) - left, max(a[1] + a[3], b[1] + b[3]) - top)


def _stroke(cr, width: float = 3.0) -> None:
    cr.set_source_rgba(*OUTLINE, 0.9)
    cr.set_line_width(width + 3)
    cr.stroke_preserve()
    cr.set_source_rgb(*INK)
    cr.set_line_width(width)
    cr.stroke()


def _note(cr, x: float, y: float, text: str) -> None:
    text = text[:80]
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(15)
    extents = cr.text_extents(text)
    width, height = min(400.0, extents.x_advance + 20), 28
    cr.rectangle(x, y, width, height)
    cr.set_source_rgba(*NOTE_BG)
    cr.fill_preserve()
    cr.set_source_rgb(*INK)
    cr.set_line_width(1.5)
    cr.stroke()
    cr.set_source_rgb(1, 1, 1)
    cr.move_to(x + 10, y + height / 2 - extents.height / 2 - extents.y_bearing)
    cr.show_text(text)


def draw_item(cr, item: dict) -> None:
    kind = item.get("kind")
    x, y = float(item.get("x", 0)), float(item.get("y", 0))
    if kind == "pointer":
        cr.arc(x, y, 18, 0, 2 * math.pi)
        _stroke(cr, 2.5)
        cr.move_to(x, y)                                      # an arrow cursor, its tip on the point
        for dx, dy in ((0, 24), (6, 18), (11, 28), (15, 26), (10, 16), (18, 16)):
            cr.line_to(x + dx, y + dy)
        cr.close_path()
        cr.set_source_rgb(*INK)
        cr.fill_preserve()
        cr.set_source_rgb(*OUTLINE)
        cr.set_line_width(1.5)
        cr.stroke()
    elif kind == "arrow":
        x2, y2 = float(item.get("x2", x)), float(item.get("y2", y))
        angle = math.atan2(y2 - y, x2 - x)
        cr.move_to(x, y)
        cr.line_to(x2, y2)
        for side in (-0.45, 0.45):
            cr.move_to(x2, y2)
            cr.line_to(x2 - 16 * math.cos(angle + side), y2 - 16 * math.sin(angle + side))
        _stroke(cr, 3.5)
    elif kind in ("box", "highlight"):
        cr.rectangle(x, y, float(item.get("w", 0)), float(item.get("h", 0)))
        if kind == "highlight":
            cr.set_source_rgba(*INK, 0.22)
            cr.fill_preserve()
        _stroke(cr, 3.0)
    elif kind == "circle":
        cr.arc(x, y, max(4.0, float(item.get("r", 24))), 0, 2 * math.pi)
        _stroke(cr, 3.0)
    if kind == "note":
        _note(cr, x, y, str(item.get("text") or ""))
    elif item.get("label"):
        _note(cr, x + 24, y + 24, str(item["label"]))


# --------------------------------------------------------------------------- #
# The bar and the tray (GTK 3, when present)
# --------------------------------------------------------------------------- #

BAR_CSS = b"""
#carlegid-bar { background: rgba(24, 26, 33, 0.94); border-radius: 12px; }
#carlegid-bar label { color: #e8eaf0; }
#carlegid-head { font-weight: 700; color: #9ecbff; }
#carlegid-bar button { padding: 4px 12px; border-radius: 8px; background: #2c303b; background-image: none; color: #e8eaf0;
                       border: 1px solid #454b59; box-shadow: none; text-shadow: none; }
#carlegid-bar button:hover { background: #3a3f4d; }
#carlegid-stop { background: #b3261e; border-color: #d0453c; font-weight: 700; }
#carlegid-stop:hover { background: #d0453c; }
"""


class Bar:
    def __init__(self, size, tray: bool):
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk

        self.Gtk = Gtk
        self.lines: list[str] = []
        self.labels: dict[str, str] = {}
        self.wanted = True
        window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL, title="CarlEgid Desktop")
        for setter, value in (("set_decorated", False), ("set_keep_above", True), ("set_accept_focus", False),
                              ("set_focus_on_map", False), ("set_skip_taskbar_hint", True),
                              ("set_skip_pager_hint", True)):
            getattr(window, setter)(value)
        window.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        window.set_resizable(False)
        window.set_name("carlegid-bar")
        style = Gtk.CssProvider()
        style.load_from_data(BAR_CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), style,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, margin_start=14, margin_end=10,
                      margin_top=8, margin_bottom=8)
        handle = Gtk.EventBox()                               # the whole text is the grip: drag the bar anywhere
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.head = Gtk.Label(xalign=0, name="carlegid-head")
        self.text = Gtk.Label(xalign=0, name="carlegid-lines")
        for label in (self.head, self.text):
            label.set_max_width_chars(64)
            label.set_line_wrap(True)
            column.pack_start(label, False, False, 0)
        handle.add(column)
        handle.connect("button-press-event", self._drag)
        self.clear = Gtk.Button(label="Clear")
        self.clear.connect("clicked", lambda _b: _out({"event": "clear"}))
        self.stop = Gtk.Button(label="Stop", name="carlegid-stop")
        self.stop.connect("clicked", lambda _b: _out({"event": "stop"}))
        for widget in (handle, self.clear, self.stop):
            widget.set_valign(Gtk.Align.CENTER)
            box.pack_start(widget, widget is handle, True, 0)
        window.add(box)
        window.move(max(0, size[0] // 2 - 300), 8)
        window.realize()
        self.window = window
        self.tray_items: dict = {}
        self.tray = self._tray() if tray else None

    def _drag(self, _widget, event) -> bool:
        if event.button == 1:
            self.window.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
        return True

    def _tray(self):
        try:
            import gi

            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as indicator

            tray = indicator.Indicator.new("carlegid-desktop", "input-mouse",
                                           indicator.IndicatorCategory.APPLICATION_STATUS)
            tray.set_status(indicator.IndicatorStatus.ACTIVE)
            menu = self.Gtk.Menu()
            for name in ("stop", "clear", "bar"):
                entry = self.Gtk.MenuItem(label=name)
                entry.connect("activate", lambda _e, which=name: _out({"event": which}))
                menu.append(entry)
                self.tray_items[name] = entry
            menu.show_all()
            tray.set_menu(menu)
            return tray
        except Exception:                                     # no AppIndicator, no tray host: no icon
            return None

    def update(self, bar: dict, hidden: bool) -> None:
        self.lines = [str(line) for line in bar.get("lines") or [] if line]
        self.labels = dict(bar.get("labels") or {})
        self.wanted = bool(bar.get("show", self.wanted))
        self.render(hidden)

    def render(self, hidden: bool) -> None:
        self.head.set_text(self.lines[0] if self.lines else "")
        self.text.set_text("\n".join(self.lines[1:]))
        self.text.set_visible(len(self.lines) > 1)
        self.clear.set_label(self.labels.get("clear", "Clear"))
        self.stop.set_label(self.labels.get("stop", "Stop"))
        for name, entry in self.tray_items.items():
            entry.set_label(self.labels.get(f"tray_{name}", name))
        if not hidden and self.wanted and self.lines:
            self.window.show_all()
            self.text.set_visible(len(self.lines) > 1)
            self.window.resize(1, 1)                          # as small as its text: never a stale size
            if self.window.get_window() is not None:
                self.window.get_window().raise_()             # above the ink: its words always readable
        else:
            self.window.hide()

    def xid(self) -> int:
        window = self.window.get_window()
        return int(window.get_xid()) if window is not None and hasattr(window, "get_xid") else 0


# --------------------------------------------------------------------------- #
# The program
# --------------------------------------------------------------------------- #

class Program:
    def __init__(self, options: dict):
        self.ink = Ink()
        redirect = str(options.get("redirect") or "auto")
        if redirect == "always" or (redirect == "auto" and not self.ink.composited):
            self.ink.redirect_automatic()
        self.ink.grab(dict(options.get("keys") or {}))
        self.hidden = False
        self.bar = None
        if options.get("bar", True):
            try:
                self.bar = Bar(self.ink.size, bool(options.get("tray", True)))
            except Exception:                                 # no GTK 3 here: the ink alone
                self.bar = None
        self._buffer = b""

    def handle(self, command: dict) -> bool:
        op, seq, started = command.get("op"), command.get("seq"), time.perf_counter()
        if op == "quit":
            return False
        if op == "draw":
            if self.hidden:
                self.ink.items = list(command.get("items") or [])
                self.ink.drawn = None
                self.ink.set_items(self.ink.items)
                self.ink.show(False)
            else:
                self.ink.set_items(list(command.get("items") or []))
            if self.bar is not None:
                self.bar.update(command.get("bar") or {}, self.hidden)
        elif op == "hide":
            self.hidden = True
            self.ink.show(False)
            if self.bar is not None:
                self.bar.render(True)
        elif op == "show":
            self.hidden = False
            self.ink.show(bool(self.ink.items))
            if self.bar is not None:
                self.bar.render(False)
        self._flush_bar()
        self.ink.sync()                                       # the server has done it before the ack
        _out({"ack": seq, "op": op, "ms": round((time.perf_counter() - started) * 1000, 3)})
        return True

    def _flush_bar(self) -> None:
        if self.bar is None:
            return
        Gtk = self.bar.Gtk
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        from gi.repository import Gdk

        display = Gdk.Display.get_default()
        display.flush()
        display.sync()

    def stdin(self) -> bool:
        chunk = os.read(sys.stdin.fileno(), 65536)
        if not chunk:
            return False
        self._buffer += chunk
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            try:
                command = json.loads(line)
            except ValueError:
                continue
            if isinstance(command, dict) and not self.handle(command):
                return False
        return True

    def x_events(self) -> None:
        for name in self.ink.events():
            _out({"event": "key", "name": name})

    def run(self) -> None:
        if self.bar is None:                                  # no GTK: a plain select loop on stdin and X
            x_fd = self.ink.x11.XConnectionNumber(self.ink.display)
            while True:
                ready, _, _ = select.select([sys.stdin.fileno(), x_fd], [], [])
                if x_fd in ready:
                    self.x_events()
                if sys.stdin.fileno() in ready and not self.stdin():
                    return
        from gi.repository import GLib

        Gtk = self.bar.Gtk
        GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                          lambda *_a: self.stdin() or Gtk.main_quit())
        GLib.io_add_watch(self.ink.x11.XConnectionNumber(self.ink.display), GLib.IO_IN,
                          lambda *_a: self.x_events() or True)
        Gtk.main()


def main(argv: list[str]) -> int:
    if cairo is None:
        _out({"ready": 0, "error": f"no pycairo in {sys.executable}"})
        return 1
    try:
        program = Program(json.loads(argv[1]) if len(argv) > 1 else {})
    except Exception as exc:                                  # no display, no ARGB visual: the engine falls back
        _out({"ready": 0, "error": f"{type(exc).__name__}: {exc}"[:300]})
        return 1
    _out({"ready": 1, "screen": list(program.ink.size), "window": program.ink.window,
          "bar_window": program.bar.xid() if program.bar is not None else 0, "bar": program.bar is not None,
          "composited": program.ink.composited, "redirected": program.ink.redirected, "shaped": program.ink.shaped,
          "tray": bool(program.bar is not None and program.bar.tray is not None),
          "keys": sorted(set(program.ink.grabbed.values())), "pid": os.getpid()})
    program.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
