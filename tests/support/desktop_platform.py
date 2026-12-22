"""
The desktop tests' platform (DESK-15): background and direct are offered only where the platform's capability matrix
confirms them, so a test that drives a fake desktop installs a fake platform too, and its result never depends on
what this machine has (an X server, xdotool, the AT-SPI binding).

    with fake_platform("linux-x11"):      # every capability "simulated": all four modes offered
        ...
"""

from __future__ import annotations

import contextlib

from engine.tools.desktop.platforms import choose, fakes


@contextlib.contextmanager
def fake_platform(name: str = "linux-x11"):
    previous = choose.HOST
    host = fakes.PLATFORMS[name].make()
    choose.install(host)
    try:
        yield host
    finally:
        choose.install(previous)
