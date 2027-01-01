"""
Pitch, loudness and rhythm of a voice recording, COMPUTED by Praat (parselmouth, when installed): pitch mean and
spread, loudness, voiced share, voiced onsets per second (a speaking-rate proxy). Measures only: no state of the
speaker is read from them.
"""

from __future__ import annotations

from pathlib import Path

from engine.storage.output_names import free_file

SUPPORTED_AUDIO = {".wav", ".aiff", ".aif", ".flac", ".mp3"}       # read by Praat itself; others through FFmpeg


def _wav_for(path: Path, scratch: Path) -> Path:
    """Praat reads WAV / AIFF / FLAC / MP3; other recordings (WebM, Ogg, M4A) are converted with FFmpeg first."""
    if path.suffix.lower() in SUPPORTED_AUDIO:
        return path
    from engine.core.platform import processes, program_paths

    ffmpeg = program_paths.which("ffmpeg")
    if not ffmpeg:
        raise ValueError(f"{path.suffix} recordings need FFmpeg to be converted (not installed)")
    scratch.mkdir(parents=True, exist_ok=True)
    # a NEW file (never an existing one: -n refuses to overwrite, the name is free when chosen)
    target = free_file(scratch, f"{path.stem}_16k", ".wav", mkdir=False)
    import subprocess

    try:
        processes.run([ffmpeg, "-n", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", "16000", str(target)],
                      check=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise ValueError("FFmpeg did not convert the recording within 120 s") from None
    except (subprocess.CalledProcessError, OSError) as exc:
        raise ValueError(f"FFmpeg could not convert the recording ({type(exc).__name__})") from None
    return target


def voice_measures(path: Path, scratch: Path | None = None) -> dict[str, float]:
    """Pitch, loudness and rhythm of a recording, computed by Praat (parselmouth)."""
    import numpy
    import parselmouth

    if scratch is None:                                 # never next to the user's recording
        import tempfile

        scratch = Path(tempfile.mkdtemp(prefix="carlegid_voice_"))
    source = _wav_for(Path(path), scratch)
    sound = parselmouth.Sound(str(source))
    duration = float(sound.get_total_duration())
    if duration < 1.0:
        raise ValueError("the recording is shorter than one second")
    frequency = sound.to_pitch().selected_array["frequency"]
    voiced = frequency[frequency > 0]
    if voiced.size < 10:
        raise ValueError("no voice found in the recording")
    intensity = sound.to_intensity().values.flatten()
    flags = (frequency > 0).astype(int)
    onsets = int(numpy.sum(numpy.diff(flags) == 1)) + int(flags[0] == 1)
    return {"duration_s": round(duration, 2), "pitch_mean_hz": round(float(numpy.mean(voiced)), 1),
            "pitch_sd_hz": round(float(numpy.std(voiced)), 1),
            "loudness_db": round(float(numpy.mean(intensity)), 1),
            "voiced_share": round(float(voiced.size / max(frequency.size, 1)), 3),
            "onsets_per_s": round(onsets / duration, 2)}
