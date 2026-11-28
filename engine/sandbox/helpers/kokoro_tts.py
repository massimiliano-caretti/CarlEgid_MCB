"""
Helper run in the "carlegid_voice" environment: speech synthesis with Kokoro-82M (hexgrad, Apache 2.0), ready-made
voices such as if_sara / im_nicola (Italian, through Kokoro's own espeak-ng library).

    python kokoro_tts.py --serve [device]

Keeps the pipelines loaded and answers the requests that arrive on stdin, one JSON object per line
({"text", "voice", "speed", "output", "timings"?}), with a line "@@RESULT {json}" each ({"ok": true} or {"ok": false,
"error"}). It writes a 16-bit mono WAV at 24 kHz to "output" (with "timings": also "output".json, the phonemes said
and the seconds each lasted: {"phonemes", "durations"}, for the avatar's lip-sync) and exits when stdin is closed.
The first line it prints is "@@RESULT {"ready": true}" (or {"ready": false, "error"}).

Offline at run time: the Hugging Face hub is put in offline mode (HF_HUB_OFFLINE=1 unless the caller sets it), so the
model and the voices come from the local cache only; the one-time download is the user's choice.
"""

import json
import os
import sys

RESULT_PREFIX = "@@RESULT "
SAMPLE_RATE = 24000
DURATION_UNIT = 600                     # samples of audio per unit of Kokoro's predicted phoneme durations
REPO = "hexgrad/Kokoro-82M"


def answer(data: dict) -> None:
    sys.stdout.write(RESULT_PREFIX + json.dumps(data) + "\n")
    sys.stdout.flush()


def _timings(result) -> tuple[str, list[float]] | None:
    """One piece's phonemes and the seconds each lasts (its predicted durations, DURATION_UNIT samples each): the
    leading and trailing tokens become a pause (" ") before and after it."""
    durations = getattr(result, "pred_dur", None)
    text = getattr(result, "phonemes", None) or ""
    if durations is None or not text:
        return None
    units = [float(x) for x in (durations.cpu().tolist() if hasattr(durations, "cpu") else list(durations))]
    if len(units) < len(text) + 2:
        return None
    seconds = [u * DURATION_UNIT / SAMPLE_RATE for u in units]
    return " " + text + " ", [seconds[0], *seconds[1:1 + len(text)], sum(seconds[1 + len(text):])]


def japanese_without_cutlet() -> bool:
    """Kokoro's Japanese reads with misaki's "cutlet" (fugashi + mojimoji + unidic); without them, its pyopenjtalk
    reading (the one package installed for it, 2026-11-16, owner's approval): True when that reading was chosen."""
    try:
        import fugashi  # noqa: F401
        import mojimoji  # noqa: F401
        return False
    except ImportError:
        pass
    from misaki import ja

    plain = ja.JAG2P
    if getattr(plain, "open_jtalk", False):
        return True

    class OpenJTalk(plain):                             # the same reader, its pyopenjtalk version by default
        open_jtalk = True

        def __init__(self, version="pyopenjtalk", unk="\u2753"):
            super().__init__(version, unk)

    ja.JAG2P = OpenJTalk
    return True


def serve(device: str) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    try:
        import numpy as np
        import soundfile as sf
        from kokoro import KModel, KPipeline
        model = KModel(repo_id=REPO).to(device).eval()
    except Exception as exc:                            # not installed, or the model not in the cache
        answer({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    pipelines: dict = {}
    answer({"ready": True})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            voice = str(request["voice"])
            language = voice[0]                         # Kokoro's code: i Italian, a American English, e Spanish...
            if language not in pipelines:
                if language == "j":
                    japanese_without_cutlet()
                pipelines[language] = KPipeline(lang_code=language, repo_id=REPO, model=model)
            pieces, phonemes, durations = [], "", []
            for result in pipelines[language](str(request["text"]), voice=voice,
                                              speed=float(request.get("speed") or 1.0)):
                pieces.append(result.audio)
                timed = _timings(result)
                if timed:
                    phonemes += timed[0]
                    durations += timed[1]
            if not pieces:
                raise ValueError("nothing to say")
            audio = np.concatenate([p.cpu().numpy() if hasattr(p, "cpu") else p for p in pieces])
            sf.write(str(request["output"]), audio, SAMPLE_RATE, subtype="PCM_16")
            if request.get("timings") and len(phonemes) == len(durations) and phonemes:
                with open(str(request["output"]) + ".json", "w", encoding="utf-8") as sidecar:
                    json.dump({"phonemes": phonemes, "durations": durations}, sidecar, ensure_ascii=False)
            answer({"ok": True})
        except Exception as exc:                        # one bad request never stops the worker
            answer({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--serve":
        serve(sys.argv[2] if len(sys.argv) > 2 else "cpu")
    else:
        sys.exit("usage: kokoro_tts.py --serve [cpu|cuda]")
