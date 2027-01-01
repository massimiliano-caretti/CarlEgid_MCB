"""
The two reading sources of target selection (DESK-07), split from targets.py: the AT-SPI reading program
(ReaderClient, atspi_reader.py) and local OCR (tesseract on a crop kept in memory). Imported by targets.py only, on
use, never at start-up.
"""

from __future__ import annotations

import io
import json
import os
import select
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SYSTEM_PYTHONS = ("/usr/bin/python3",)
READER_SCRIPT = Path(__file__).with_name("atspi_reader.py")
READER_IDLE_S = 60.0                     # the reading program ends by itself after this long unused
READ_TIMEOUT_S = 5.0
ENV_KEYS = ("DISPLAY", "WAYLAND_DISPLAY", "AT_SPI_BUS_ADDRESS", "DBUS_SESSION_BUS_ADDRESS")
OCR_SCALE = 2                            # small interface fonts read far better twice as large
OCR_MIN_CONFIDENCE = 60.0
OCR_MARGIN = 3                           # pixels around a word that still count as the word
OCR_TIMEOUT_S = 15.0


# --------------------------------------------------------------------------- #
# The AT-SPI reader, kept alive for a session
# --------------------------------------------------------------------------- #

_PYTHONS: dict[str, bool] = {}


def _python_has_atspi(python: str) -> bool:
    if python not in _PYTHONS:
        ok = False
        if os.path.isfile(python):
            try:
                ok = subprocess.run([python, "-I", "-c", "import gi; gi.require_version('Atspi', '2.0'); "
                                     "from gi.repository import Atspi"], capture_output=True, timeout=20).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        _PYTHONS[python] = ok
    return _PYTHONS[python]


class ReaderClient:
    """atspi_reader requests from a worker thread (never on the event loop): in this Python when it has the binding,
    else one `--serve` program of this computer's Python. A program started for another display or bus is ended and
    a new one started; it ends by itself after READER_IDLE_S unused, and with the engine (its input closes)."""

    def __init__(self, python: str | None = None, idle_s: float = READER_IDLE_S, atspi=None):
        self.python, self.idle_s = python, idle_s
        self._atspi = atspi
        self._process: subprocess.Popen | None = None
        self._key: tuple = ()
        self._lock = threading.Lock()
        self.calls = 0

    def where(self) -> str:
        """"" when there is no reader on this computer, else where it reads."""
        if self._atspi is None:
            try:
                from engine.tools.desktop import atspi_reader

                self._atspi = atspi_reader.load_atspi()
            except (ImportError, ValueError):
                self._atspi = False
        if self._atspi:
            return "the engine's Python"
        if self.python is None:
            self.python = next((python for python in SYSTEM_PYTHONS if _python_has_atspi(python)), "")
        return f"this computer's Python ({self.python})" if self.python else ""

    def _env_key(self) -> tuple:
        return tuple(os.environ.get(key, "") for key in ENV_KEYS)

    def _start(self) -> subprocess.Popen:
        self._stop()
        self._process = subprocess.Popen(
            [self.python, "-I", str(READER_SCRIPT), "--serve", str(self.idle_s)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", start_new_session=True)
        self._key = self._env_key()
        return self._process

    def _stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=5)
        finally:
            if process.stdout:
                process.stdout.close()

    def call(self, request: dict, timeout: float = READ_TIMEOUT_S) -> dict:
        if not self.where():
            return {"error": "no_atspi", "detail": "AT-SPI is not available to CarlEgid on this computer"}
        self.calls += 1
        if self._atspi:
            from engine.tools.desktop import atspi_reader

            return atspi_reader.handle_request(self._atspi, request)
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None or self._key != self._env_key():
                process = self._start()
            try:
                process.stdin.write(json.dumps(request) + "\n")
                process.stdin.flush()
                ready, _, _ = select.select([process.stdout], [], [], timeout)
                line = process.stdout.readline() if ready else ""
            except (OSError, ValueError):
                line = ""
            if not line:                               # it died, or the bus hangs: a fresh one next time
                self._stop()
                return {"error": "timeout", "detail": f"the accessibility bus did not answer within {timeout:.0f}s"}
        try:
            answer = json.loads(line)
        except ValueError:
            return {"error": "reader", "detail": "no answer"}
        return answer if isinstance(answer, dict) else {"error": "reader", "detail": "no answer"}

    def close(self) -> None:
        with self._lock:
            self._stop()


# --------------------------------------------------------------------------- #
# Local OCR of a small crop
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Word:
    text: str
    confidence: float
    box: tuple[int, int, int, int]               # on the screen
    line: tuple[int, int, int]                   # tesseract's block, paragraph, line


def _grab(box: tuple[int, int, int, int]) -> bytes:
    """PNG bytes of exactly that box of the screen (in memory, never written), enlarged for small fonts."""
    ink = sys.modules.get("engine.tools.desktop.overlay")          # DESK-05: the overlay's ink is never read
    return ink.fenced_sync(lambda: _grab_now(box)) if ink is not None else _grab_now(box)


def _grab_now(box: tuple[int, int, int, int]) -> bytes:
    import mss
    from PIL import Image

    grabber = getattr(mss, "MSS", None) or mss.mss
    with grabber() as screen:
        shot = screen.grab({"left": box[0], "top": box[1], "width": box[2], "height": box[3]})
    image = Image.frombytes("RGB", shot.size, shot.rgb)
    if OCR_SCALE != 1:
        image = image.resize((shot.size[0] * OCR_SCALE, shot.size[1] * OCR_SCALE))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _languages() -> str:
    try:
        done = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "eng"
    have = {line.strip() for line in (done.stdout + done.stderr).splitlines()}
    return "+".join(code for code in ("eng", "ita") if code in have) or "eng"


class Ocr:
    def __init__(self, grab: Callable[[tuple], bytes] = _grab, run=subprocess.run, which=shutil.which):
        self.grab, self.run, self.which = grab, run, which
        self._langs = ""
        self.calls = 0

    def available(self) -> str:
        return "" if self.which("tesseract") else "tesseract is not installed (Debian/Ubuntu: sudo apt install " \
                                                  "tesseract-ocr tesseract-ocr-ita)"

    def words(self, box: tuple[int, int, int, int]) -> list[Word]:
        if self.available() or box[2] <= 0 or box[3] <= 0:
            return []
        self._langs = self._langs or _languages()
        self.calls += 1
        try:
            done = self.run(["tesseract", "stdin", "stdout", "-l", self._langs, "--psm", "11", "tsv"],
                            input=self.grab(box), capture_output=True, timeout=OCR_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError, ValueError):
            return []
        found = []
        for row in (done.stdout or b"").decode("utf-8", "replace").splitlines()[1:]:
            parts = row.split("\t")
            if len(parts) < 12 or not parts[11].strip():
                continue
            try:
                left, top, width, height = (int(parts[index]) // OCR_SCALE for index in (6, 7, 8, 9))
                confidence = float(parts[10])
                line = (int(parts[2]), int(parts[3]), int(parts[4]))
            except ValueError:
                continue
            found.append(Word(parts[11].strip(), confidence, (box[0] + left, box[1] + top, width, height), line))
        return found
