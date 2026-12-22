"""
Helper run in the "carlegid_voice" environment: speech synthesis with multilingual
Chatterbox using a short sample of the desired voice as reference.

Usage:
    python voice_clone.py <text_file.txt> <sample.wav> <output.wav> [language] [device] [exaggeration]
    python voice_clone.py --serve [device]

The text is read from a file (it can be long); it is split into sentences and
generated piece by piece, then joined into a single WAV file.

--serve keeps the model loaded and synthesises the requests that arrive on stdin, one JSON
object per line ({"text", "reference", "output", "language", "exaggeration", "cfg_weight"}),
answering each with a line "@@RESULT {json}". It is used to read the answers aloud with a saved
voice (engine/assistant/speech/cloned_voice.py) and exits when stdin is closed. Chatterbox always applies
its audio watermark.

On the GPU the saved-voice workers share the card with the chat model, so their memory is bounded (the three helpers,
this one, whisperspeech_tts.py and qwen3tts_tts.py, use the functions below): with the engine's budget in
CARLEGID_GPU_BUDGET_MB the CUDA caching allocator is capped at it before the model loads (cap_gpu_memory) and given
back after every request (free_gpu_cache); a model that does not load within it answers
{"ready": false, "out_of_memory": true}, a request out of it {"ok": false, "out_of_memory": true}: the engine's worker
then starts again on the CPU.

Offline at run time: the Hugging Face hub is put in offline mode (HF_HUB_OFFLINE=1 unless the caller sets it), so the
model comes from the local cache only; a missing model is reported instead of being downloaded silently (the one-time
download is the user's choice: run once with HF_HUB_OFFLINE=0).
"""

import json
import os
import re
import sys

MAX_CHARS_PER_PIECE = 280
RESULT_PREFIX = "@@RESULT "
DEFAULT_LANGUAGE = "en"
GPU_BUDGET_ENV = "CARLEGID_GPU_BUDGET_MB"
MB = 1024 * 1024


def gpu_budget_mb() -> float:
    """The engine's cap of this worker's CUDA memory (0 = none)."""
    try:
        return max(0.0, float(os.environ.get(GPU_BUDGET_ENV) or 0))
    except ValueError:
        return 0.0


def cap_gpu_memory(device: str, torch=None) -> "float | None":
    """On cuda with a budget: the CUDA caching allocator of this process limited to it, before the model loads; the
    fraction of the card it is (None: no cap)."""
    budget = gpu_budget_mb()
    if budget <= 0 or not str(device).startswith("cuda"):
        return None
    if torch is None:
        import torch
    total = torch.cuda.get_device_properties(0).total_memory
    fraction = max(0.01, min(1.0, budget * MB / total)) if total else 1.0
    torch.cuda.set_per_process_memory_fraction(fraction, 0)
    return fraction


def prepare_gpu_budget() -> None:
    """Before torch starts CUDA: fewer fragments inside the cap."""
    if gpu_budget_mb() > 0:
        os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")


def out_of_memory(exc: BaseException) -> bool:
    return "out of memory" in str(exc).lower() or type(exc).__name__ == "OutOfMemoryError"


def free_gpu_cache() -> None:
    """The cached CUDA blocks go back to the card (the chat model may need them); nothing without CUDA."""
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:                          # nothing to free
        pass


def failure(exc: BaseException, key: str = "ok") -> dict:
    """The answer of a start (key "ready") or a request that failed; out_of_memory set when it ran out of the GPU."""
    found = {key: False, "error": f"{type(exc).__name__}: {exc}"[:300]}
    if out_of_memory(exc):
        found["out_of_memory"] = True
    return found


def split_text(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.!?;:])\s+", text.strip())
    pieces, current = [], ""
    for sentence in sentences:
        if current and len(current) + len(sentence) > MAX_CHARS_PER_PIECE:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def offline_hub() -> None:
    """No network at run time: the model is read from the local Hugging Face cache (the caller may override)."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def pick_language(language, supported) -> str:
    """Two-letter code the model supports, DEFAULT_LANGUAGE otherwise."""
    code = str(language or DEFAULT_LANGUAGE).lower()[:2]
    return code if code in supported else DEFAULT_LANGUAGE


def synthesize(model, text: str, language: str, reference: str, exaggeration: float, cfg_weight: float,
               progress: bool = False):
    """One waveform for the whole text (generated sentence group by sentence group, then joined)."""
    import torch

    pieces = split_text(text)
    if not pieces:
        raise ValueError("empty text")
    waves = []
    for number, piece in enumerate(pieces, 1):
        if progress:
            print(f"piece {number}", flush=True)
        waves.append(model.generate(piece, language_id=language, audio_prompt_path=reference,
                                    exaggeration=exaggeration, cfg_weight=cfg_weight))
    return torch.cat(waves, dim=-1) if len(waves) > 1 else waves[0]


def cfg_for(exaggeration: float) -> float:
    """More expressive speech needs a lower CFG weight to keep a natural pace (Chatterbox advice)."""
    return 0.5 if exaggeration <= 0.5 else round(0.5 - (exaggeration - 0.5) * 0.4, 3)


def load_model(device: str):
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    cap_gpu_memory(device)
    return ChatterboxMultilingualTTS.from_pretrained(device=device)


def serve(device: str, loader=load_model) -> None:
    """Persistent mode: one request per stdin line, one "@@RESULT" line per answer."""
    offline_hub()
    prepare_gpu_budget()
    try:
        import torchaudio
        from chatterbox.mtl_tts import SUPPORTED_LANGUAGES
        model = loader(device)
    except Exception as exc:       # noqa: BLE001 - not installed, not in the cache, or out of the GPU budget
        print(RESULT_PREFIX + json.dumps(failure(exc, "ready")), flush=True)
        return
    print(RESULT_PREFIX + json.dumps({"ready": True, "device": device}), flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            language = pick_language(request.get("language"), SUPPORTED_LANGUAGES)
            exaggeration = min(1.0, max(0.0, float(request.get("exaggeration", 0.5))))
            cfg_weight = float(request.get("cfg_weight", cfg_for(exaggeration)))
            audio = synthesize(model, str(request["text"]), language, request["reference"], exaggeration, cfg_weight)
            torchaudio.save(request["output"], audio.cpu(), model.sr)
            print(RESULT_PREFIX + json.dumps({"ok": True}), flush=True)
        except Exception as exc:       # noqa: BLE001 - every failure is reported to the engine, the worker survives
            print(RESULT_PREFIX + json.dumps(failure(exc)), flush=True)
        finally:
            if device.startswith("cuda"):
                free_gpu_cache()


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve(sys.argv[2] if len(sys.argv) > 2 else "cpu")
        return
    text_file, reference, output = sys.argv[1], sys.argv[2], sys.argv[3]
    device = sys.argv[5] if len(sys.argv) > 5 else "cpu"
    exaggeration = min(1.0, max(0.0, float(sys.argv[6]))) if len(sys.argv) > 6 else 0.5

    offline_hub()
    import torchaudio
    from chatterbox.mtl_tts import SUPPORTED_LANGUAGES, ChatterboxMultilingualTTS

    language = pick_language(sys.argv[4] if len(sys.argv) > 4 else "", SUPPORTED_LANGUAGES)
    with open(text_file, encoding="utf-8") as handle:
        text = handle.read()
    model = ChatterboxMultilingualTTS.from_pretrained(device=device)
    audio = synthesize(model, text, language, reference, exaggeration, cfg_for(exaggeration), progress=True)
    torchaudio.save(output, audio.cpu(), model.sr)
    print("ok", flush=True)


if __name__ == "__main__":
    main()
