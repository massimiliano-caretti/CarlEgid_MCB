"""
One rectangle of the X11 screen as an image held in memory (DESK-16's visual check, visual_run.py), through the
system's own libX11 (XGetImage on the root window, ZPixmap) with ctypes, on x11.py's short private connections: no
program started, nothing written, no input of any kind. Imported on use only, never at start-up.

  grab(x, y, width, height)   a PIL RGB image of that rectangle, clipped to the screen; X11Unavailable when the
                              screen cannot be read (no X server, a depth this reader does not decode)
"""

from __future__ import annotations

import ctypes
import sys

from engine.tools.desktop.x11 import X11Unavailable, _Connection

ALL_PLANES, Z_PIXMAP = ctypes.c_ulong(-1).value, 2


class _XImage(ctypes.Structure):
    _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int),
                ("format", ctypes.c_int), ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int),
                ("bitmap_unit", ctypes.c_int), ("bitmap_bit_order", ctypes.c_int), ("bitmap_pad", ctypes.c_int),
                ("depth", ctypes.c_int), ("bytes_per_line", ctypes.c_int), ("bits_per_pixel", ctypes.c_int),
                ("red_mask", ctypes.c_ulong), ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong)]


def _typed(lib) -> None:
    if getattr(lib, "_carlegid_image_typed", False):
        return
    lib.XGetImage.restype = ctypes.POINTER(_XImage)
    lib.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                              ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
    lib.XDestroyImage.argtypes = [ctypes.POINTER(_XImage)]
    lib.XDisplayWidth.argtypes = lib.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
    lib._carlegid_image_typed = True


def screen_size() -> tuple[int, int]:
    with _Connection() as connection:
        lib = connection.x11
        _typed(lib)
        number = lib.XDefaultScreen(connection.display)
        return int(lib.XDisplayWidth(connection.display, number)), int(lib.XDisplayHeight(connection.display, number))


def grab(x: int, y: int, width: int, height: int):
    """The rectangle (screen coordinates) as a PIL RGB image, clipped to the screen (None when nothing is left)."""
    ink = sys.modules.get("engine.tools.desktop.overlay")          # DESK-05: the frame never holds the ink
    return ink.fenced_sync(lambda: raw_grab(x, y, width, height)) if ink is not None else raw_grab(x, y, width, height)


def raw_grab(x: int, y: int, width: int, height: int):
    """grab() as the screen shows it now (the overlay's ink included, if any)."""
    from PIL import Image

    with _Connection() as connection:
        lib = connection.x11
        _typed(lib)
        number = lib.XDefaultScreen(connection.display)
        right = min(x + width, int(lib.XDisplayWidth(connection.display, number)))
        bottom = min(y + height, int(lib.XDisplayHeight(connection.display, number)))
        left, top = max(0, x), max(0, y)
        if right <= left or bottom <= top:
            return None
        image = lib.XGetImage(connection.display, connection.root, left, top, right - left, bottom - top,
                              ALL_PLANES, Z_PIXMAP)
        if not image:
            raise X11Unavailable("XGetImage refused the rectangle")
        try:
            info = image.contents
            if info.bits_per_pixel != 32 or info.depth not in (24, 32):
                raise X11Unavailable(f"a screen of depth {info.depth} ({info.bits_per_pixel} bits) is not decoded")
            data = ctypes.string_at(info.data, info.bytes_per_line * info.height)
            order = "BGRX" if info.byte_order == 0 else "XRGB"
            return Image.frombuffer("RGB", (info.width, info.height), data, "raw", order, info.bytes_per_line, 1)
        finally:
            lib.XDestroyImage(image)
