"""
A keyboard map that stays the same for a whole typing (DESK-08), imported only when xdotool types a character the
keyboard does not have, never at start-up.

`xdotool type` gives such a character (à è é ì ò ù ç ñ ß...) a spare keycode, sends the key, and takes the keycode
back, once per character. A program reads the keyboard map lazily: it learns that the map changed, and fetches the
map from the X server only when it translates its next key, so a program a few milliseconds behind fetches the map
of a LATER moment, where the keycode means another character or nothing: the character is lost or another one is
typed. Measured on the DESK-00 task E8 under load (a GTK 4 program with its accessibility bus on).

Here every such character of the text is bound BEFORE xdotool starts (xdotool then finds it on the map and never
changes it); the keycodes are given back GRACE_S after the last typing that used them ended, so a program that is
behind still reads the map they were typed with. Only keycodes with no symbol at all are used, the map is asked again
at every typing (an X server restarted under the same display name gets them bound again: measured, the bench's next
private Xvfb reuses the number), and a keycode is given back only where it still carries the pair bound here.
"""

from __future__ import annotations

import os
import threading

GRACE_S = 2.0

_LOCK = threading.Lock()
_BOUND: dict[int, tuple[int, int]] = {}   # keycode -> the (lower, upper) keysyms bound to it here
_DISPLAY = [""]                           # the display they were bound on (another one: never given back there)
_USERS = 0
_TIMER: threading.Timer | None = None


def _pairs(text: str) -> list[tuple[int, int]]:
    from engine.tools.desktop import x11

    pairs: dict[int, tuple[int, int]] = {}
    for char in sorted(set(text)):
        if char.isascii() or not char.isprintable():
            continue
        lower, upper = char.lower(), char.upper()
        if len(lower) != 1 or len(upper) != 1:            # ß has no one-character capital
            lower = upper = char
        pairs.setdefault(x11.keysym_for(lower), (x11.keysym_for(lower), x11.keysym_for(upper)))
    return list(pairs.values())


def hold(text: str) -> int:
    """Blocking: binds what the text needs and counts one more typing in progress; the number of keysyms bound by
    this call. Pair it with let_go(). Never raises: on any failure xdotool works as before."""
    global _USERS, _TIMER
    with _LOCK:
        _USERS += 1
        if _TIMER is not None:
            _TIMER.cancel()
            _TIMER = None
        display = os.environ.get("DISPLAY", "")
        if display != _DISPLAY[0]:                        # another X server: what was bound there is not here
            _BOUND.clear()
            _DISPLAY[0] = display
        pairs = _pairs(text)                              # one already on the map is left alone by bind_keysyms:
        if not pairs or not display:                      # an X server restarted under the same name binds again
            return 0
        try:
            from engine.tools.desktop import x11

            bound = x11.bind_keysyms(pairs)
        except Exception:
            return 0
        _BOUND.update(bound)
        return sum(len(set(pair)) for pair in bound.values())


def let_go() -> None:
    """One typing ended: the keycodes go back GRACE_S after the last one."""
    global _USERS, _TIMER
    with _LOCK:
        _USERS = max(0, _USERS - 1)
        if _USERS or not _BOUND:
            return
        _TIMER = threading.Timer(GRACE_S, release)
        _TIMER.daemon = True
        _TIMER.start()


def release() -> None:
    """Gives every keycode bound here back (also when the process ends a session)."""
    global _TIMER
    with _LOCK:
        if _USERS:
            return
        bound = dict(_BOUND)
        _BOUND.clear()
        _TIMER = None
        if os.environ.get("DISPLAY", "") != _DISPLAY[0]:
            return                                        # the display changed meanwhile: nothing of ours is here
    try:
        from engine.tools.desktop import x11

        x11.unbind_keycodes(bound)                        # only where our pair is still there
    except Exception:                                     # the display is gone: nothing left to give back
        pass
