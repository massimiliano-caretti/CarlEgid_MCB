"""
Kokoro voices (Kokoro-82M, Apache 2.0) next to the Piper ones (the owner, 2026-11-09: "più scelte"): Sara and Nicola
in Italian by default (speech.kokoro_voices: name -> Kokoro voice code). The model runs in the "carlegid_voice"
environment through engine/sandbox/helpers/kokoro_tts.py, one worker kept loaded while it is used and stopped after
speech.tts_idle_s; the engine never imports torch for it. On the CPU it speaks faster than real time.

  KokoroWorker.installed      the environment has the kokoro package (checked once)
  KokoroWorker.synthesize(text, voice_code, speed) -> WAV bytes (blocking: called from TextToSpeech in a thread)
  KokoroWorker.synthesize_timed(..., timings=True) -> (WAV bytes, its phonemes' timings or None): the avatar's mouth
"""

from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "kokoro_tts.py"
RESULT_PREFIX = "@@RESULT "
START_TIMEOUT_S = 120.0
SENTENCE_TIMEOUT_S = 180.0
# Kokoro's audio says each phoneme this much before its predicted durations add up to it (measured 2026-11-16 on 8
# Italian sentences, if_sara: vowel loudness against the duration-timed vowels 50..70 ms, stop closures ~70 ms)
AUDIO_AHEAD_S = 0.065


class KokoroError(RuntimeError):
    """The Kokoro voice cannot speak now (not installed, model not on disk, worker failure)."""


class KokoroWorker:
    def __init__(self, python: Path, helper: Path = HELPER, idle_s: float = 900.0, device: str = "cpu"):
        self._python, self._helper, self._idle_s, self._device = Path(python), helper, idle_s, device
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._installed: bool | None = None

    @property
    def installed(self) -> bool:
        if self._installed is None:
            if not (self._python.exists() and self._helper.exists()):
                self._installed = False
            else:
                try:
                    check = subprocess.run([str(self._python), "-c", "import kokoro"], capture_output=True, timeout=60)
                    self._installed = check.returncode == 0
                except (OSError, subprocess.SubprocessError):
                    self._installed = False
        return self._installed

    def synthesize(self, text: str, voice_code: str, speed: float = 1.0) -> bytes:
        return self.synthesize_timed(text, voice_code, speed)[0]

    def synthesize_timed(self, text: str, voice_code: str, speed: float = 1.0,
                         timings: bool = False) -> tuple[bytes, dict | None]:
        """The WAV and, with `timings`, the phonemes said and their seconds ({"phonemes", "durations", "start"}:
        start = AUDIO_AHEAD_S earlier, where the audio really says them), None when the worker gave none."""
        if not self.installed:
            raise KokoroError("Kokoro is not installed in the voice environment (carlegid_voice)")
        with self._lock:
            self._cancel_timer()
            try:
                self._ensure_started()
                with tempfile.TemporaryDirectory(prefix="carlegid_kokoro_") as folder:
                    output = Path(folder) / "speech.wav"
                    request = {"text": text, "voice": voice_code, "speed": float(speed), "output": str(output),
                               "timings": bool(timings)}
                    self._process.stdin.write(json.dumps(request) + "\n")
                    self._process.stdin.flush()
                    result = self._read_result(SENTENCE_TIMEOUT_S)
                    if not result.get("ok") or not output.exists():
                        raise KokoroError(result.get("error") or "synthesis failed")
                    return output.read_bytes(), _read_timings(output.with_name(output.name + ".json"))
            except (OSError, ValueError) as exc:
                self._stop()
                raise KokoroError(f"Kokoro worker not responding: {exc!r}") from exc
            finally:
                self._schedule_stop()

    def _ensure_started(self) -> None:
        if self._process and self._process.poll() is None:
            return
        logger.info("Starting the Kokoro voice worker (%s)", self._device)
        from engine.core.temporary_scope import outside
        with outside():                                 # it serves every chat: never a temporary chat's folders
            self._process = subprocess.Popen([str(self._python), str(self._helper), "--serve", self._device],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1)
        ready = self._read_result(START_TIMEOUT_S)
        if not ready.get("ready"):
            self._stop()
            raise KokoroError(ready.get("error") or "the Kokoro worker did not start")

    def _read_result(self, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        found: dict = {}

        def read() -> None:
            for line in self._process.stdout:
                if line.startswith(RESULT_PREFIX):
                    found.update(json.loads(line[len(RESULT_PREFIX):]))
                    return

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(max(0.0, deadline - time.monotonic()))
        if reader.is_alive() or not found:
            self._stop()
            raise KokoroError("the Kokoro worker did not answer in time" if reader.is_alive()
                              else "the Kokoro worker has exited")
        return found

    def _schedule_stop(self) -> None:
        if self._idle_s > 0:
            self._timer = threading.Timer(self._idle_s, self.stop)
            self._timer.daemon = True
            self._timer.start()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        process, self._process = self._process, None
        if process and process.poll() is None:
            try:
                process.stdin.close()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()


def _read_timings(path: Path) -> dict | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(found, dict) or len(found.get("phonemes") or "") != len(found.get("durations") or []):
        return None
    return {**found, "start": -AUDIO_AHEAD_S}


__all__ = ["AUDIO_AHEAD_S", "HELPER", "KokoroError", "KokoroWorker"]
