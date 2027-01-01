"""
lib/keep_on_top.py of the VS Code extension (CarlEgid's companion window kept over the others through X11): without
an X server it says so (exit 2) at once and never waits; the EWMH request it sends is the standard one (a client
message _NET_WM_STATE add _NET_WM_STATE_ABOVE to the root window). The real window manager's answer was measured by
hand on GNOME 50 (Wayland + XWayland): the state became _NET_WM_STATE_ABOVE.
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "integrations" / "vscode-carlegid" / "lib" / "keep_on_top.py"


def _module():
    spec = importlib.util.spec_from_file_location("keep_on_top", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_without_an_x_server_it_says_so_at_once():
    env = {key: value for key, value in os.environ.items() if key not in ("DISPLAY", "XAUTHORITY")}
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--wait", "10"], env=env, capture_output=True, timeout=20)
    assert done.returncode == 2
    assert time.monotonic() - started < 5


def test_the_request_is_the_standard_ewmh_one():
    module = _module()
    sent = []

    class X:
        def XInternAtom(self, display, name, only):
            return {b"_NET_WM_STATE": 1, b"_NET_WM_STATE_ABOVE": 2, b"_NET_ACTIVE_WINDOW": 3}[name]

        def XSendEvent(self, display, root, propagate, mask, event):
            client = ctypes.cast(event, ctypes.POINTER(module.Event)).contents.client
            sent.append((root, mask, client.type, client.window, client.message_type, client.format, list(client.data)))

        def XFlush(self, display):
            sent.append("flush")

    module.keep_on_top(X(), None, 7, 42)
    assert sent[0] == (7, module.SUBSTRUCTURE, module.CLIENT_MESSAGE, 42, 1, 32, [1, 2, 0, 1, 0])
    assert sent[1][4] == 3 and sent[-1] == "flush"
