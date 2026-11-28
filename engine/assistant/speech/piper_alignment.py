"""
When a Piper voice says each phoneme, for the avatar's lip-sync (engine/integrations/lipsync): Piper's VITS model
computes every phoneme's length (its duration predictor) but its ONNX file returns the audio alone. Piper ships the
patch that also returns those lengths (piper.patch_voice_with_alignment: one more graph output, the same audio); it
needs the onnx package, which is in the voice environment (carlegid_voice) and not in the engine's. So, once per
voice and offline, the voice environment writes a patched copy into CarlEgid's media cache
(data/CARLEGID_SYSTEM/media/cache/piper_aligned; the original file is never touched; a copy made before in
<data_dir>/cache/piper_aligned, the legacy folder, is still used until the media migration moves it); the engine then
loads the copy with its own onnxruntime and asks for the alignments.

  aligned_copy(model, cache_dir, python, legacy_dir=None) -> Path | None   the patched copy (made once; None when
                                                          it cannot be made; one already in legacy_dir is used)
  prepare(models, cache_dir, python) -> int               every voice's copy made ahead, at the lowest priority (the
                                                          engine's start, in a background thread: the first spoken
                                                          answer never waits ~1-2 s for it; the owner, 2026-11-16)
  timings(alignments, sample_rate) -> {"phonemes", "durations"}   lipsync/phonemes.segments' input
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import subprocess
import sys
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

PATCH_TIMEOUT_S = 120.0
PAUSES = {"^": " ", "$": " ", "_": " "}          # Piper's sentence start / end / padding: a pause
# Piper's audio says each phoneme about this much before its lengths add up to it (measured 2026-11-16, paola, 8
# Italian sentences: loudness against the timed vowels -10 ms; Kokoro's is 65 ms, kokoro_voice.AUDIO_AHEAD_S)
AUDIO_AHEAD_S = 0.01
SCRIPT = """
import importlib.util, sys
import onnx
spec = importlib.util.spec_from_file_location("piper_patch", sys.argv[1])
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)
model = onnx.load(sys.argv[2])
patch.add_alignment_output(model)
onnx.save(model, sys.argv[3])
"""
_lock = threading.Lock()
_failed: set[str] = set()


def _patch_module() -> Path | None:
    try:
        import piper
    except ImportError:
        return None
    found = Path(piper.__file__).with_name("patch_voice_with_alignment.py")
    return found if found.is_file() else None


def _lowest(command: list[str]) -> tuple[list[str], dict]:
    """The command run at the lowest CPU priority: `nice -n 19` on POSIX, the idle class on Windows."""
    if sys.platform == "win32":
        return command, {"creationflags": getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)}
    nice = shutil.which("nice")
    return ([nice, "-n", "19", *command] if nice else command), {}


def aligned_copy(model: Path, cache_dir: Path, python: Path, low_priority: bool = False,
                 legacy_dir: Path | None = None) -> Path | None:
    model = Path(model)
    try:
        stat = model.stat()
    except OSError:
        return None
    key = hashlib.sha1(f"{model.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()[:12]
    target = Path(cache_dir) / f"{model.stem}-{key}.onnx"
    config = model.with_name(model.name + ".json")
    with _lock:
        for ready in (target, Path(legacy_dir) / target.name if legacy_dir is not None else None):
            if ready is not None and ready.is_file() and ready.with_name(ready.name + ".json").is_file():
                return ready
        patch = _patch_module()
        if key in _failed or patch is None or not Path(python).exists() or not config.is_file():
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        command, extra = [str(python), "-I", "-c", SCRIPT, str(patch), str(model), str(partial)], {}
        if low_priority:
            command, extra = _lowest(command)
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=PATCH_TIMEOUT_S, **extra)
        except (OSError, subprocess.SubprocessError) as exc:
            done = None
            logger.info("Piper alignment patch not run for %s: %s", model.name, exc)
        if done is None or done.returncode != 0 or not partial.is_file():
            if done is not None:
                logger.info("Piper alignment patch failed for %s: %s", model.name, done.stderr.strip()[-300:])
            partial.unlink(missing_ok=True)
            _failed.add(key)
            return None
        shutil.copyfile(config, target.with_name(target.name + ".json"))
        partial.replace(target)
        logger.info("Piper voice %s: aligned copy made (%s)", model.name, target)
        return target


def prepare(models, cache_dir: Path, python: Path, legacy_dir: Path | None = None) -> int:
    """Each Piper voice's aligned copy made ahead at the lowest priority (cached: a voice already patched costs a
    stat); the number of copies ready. Never raises."""
    ready = 0
    for model in models:
        try:
            ready += aligned_copy(Path(model), Path(cache_dir), Path(python), low_priority=True,
                                  legacy_dir=legacy_dir) is not None
        except Exception as exc:                       # noqa: BLE001 -- one voice never stops the others
            logger.info("Aligned copy of %s not prepared: %s", model, exc)
    return ready


def start_preparing(models, cache_dir: Path, python: Path, legacy_dir: Path | None = None) -> threading.Thread | None:
    """prepare() in a daemon thread (None when there is nothing to prepare): the engine's start never waits."""
    models = [Path(model) for model in models if model and Path(model).is_file()]
    if not models:
        return None
    thread = threading.Thread(target=prepare, args=(models, cache_dir, python, legacy_dir), name="piper-aligned",
                              daemon=True)
    thread.start()
    return thread


def timings(alignments, sample_rate: int) -> dict | None:
    """Phonemes as one string, each character with its seconds (a multi-character phoneme gives its time to its first
    character); None without alignments."""
    if not alignments or sample_rate <= 0:
        return None
    phonemes, durations = [], []
    for item in alignments:
        symbol = PAUSES.get(item.phoneme, item.phoneme) or " "
        seconds = float(item.num_samples) / sample_rate
        for index, char in enumerate(symbol):
            phonemes.append(char)
            durations.append(seconds if index == 0 else 0.0)
    return {"phonemes": "".join(phonemes), "durations": durations, "start": -AUDIO_AHEAD_S}


__all__ = ["aligned_copy", "prepare", "start_preparing", "timings"]
