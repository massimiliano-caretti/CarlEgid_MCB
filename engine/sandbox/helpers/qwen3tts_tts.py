"""
Helper run in the "carlegid_qwen3tts" environment: speech synthesis with Qwen3-TTS-12Hz-0.6B-Base (Alibaba Qwen,
Apache-2.0), the default voice-cloning engine of the saved voices (engine/assistant/speech/clone_engines.py).

Usage:
    python qwen3tts_tts.py <text_file.txt> <clip.wav> <output.wav> [language] [device] [transcript_file.txt]
    python qwen3tts_tts.py --serve [device]

The voice comes from a short clip of it (engine/assistant/speech/qwen3tts_reference.py cuts it from the saved voice):
with the clip's transcript the model continues the reference (its "ICL" mode, the one its report measures), without
one it uses only the speaker embedding of the clip (x-vector mode). The text is split into sentence groups
(voice_clone.split_text), generated piece by piece and joined into one 16-bit mono WAV at the model's rate (24 kHz).
The clone prompt of a clip (its speech codes and speaker embedding) is computed once and kept in memory.

--serve keeps the model loaded and synthesises the requests that arrive on stdin, one JSON object per line
({"text", "reference", "output", "language", "reference_text" optional}), answering each with a line
"@@RESULT {json}" ({"ok": true, "mode": "icl" | "xvector"} or {"ok": false, "error"}); the first line is
"@@RESULT {"ready": true}" (or {"ready": false, "error"}). It exits when stdin is closed. On the GPU its memory is
capped at the engine's budget and given back after every request (voice_clone.cap_gpu_memory); a start or a request
out of it answers "out_of_memory" and the engine's worker starts again on the CPU: the chat model is never pushed out.

Offline at run time: HF_HUB_OFFLINE=1 unless the caller sets it; the model comes from the local Hugging Face cache
only (the one-time download is the user's choice: docs/OPTIONAL_COMPONENTS.md).
"""

import json
import os
import sys

try:                                   # run as a script: the helpers folder is on sys.path
    from voice_clone import cap_gpu_memory, failure, free_gpu_cache, out_of_memory, prepare_gpu_budget, split_text
except ImportError:                    # imported by the engine's tests
    from engine.sandbox.helpers.voice_clone import (cap_gpu_memory, failure, free_gpu_cache, out_of_memory,   # noqa: F401 - out_of_memory: for the tests
                                                    prepare_gpu_budget, split_text)

RESULT_PREFIX = "@@RESULT "
MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
# The model's own language names (its supported languages); anything else is left to the model ("Auto")
LANGUAGES = {"it": "Italian", "en": "English", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "de": "German",
             "fr": "French", "ru": "Russian", "pt": "Portuguese", "es": "Spanish"}
AUTO = "Auto"
TOKENS_PER_CHAR, MIN_TOKENS = 2.0, 96     # a ceiling on the codec frames (12.5 per second) of a piece: no run-on audio


def offline_hub() -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def pick_language(language) -> str:
    return LANGUAGES.get(str(language or "").lower()[:2], AUTO)


def max_tokens(piece: str) -> int:
    return max(MIN_TOKENS, int(len(piece) * TOKENS_PER_CHAR) + MIN_TOKENS // 2)


RESULTS = sys.stdout                   # --serve: the libraries' own output goes to stderr, only answers come here


def answer(data: dict) -> None:
    RESULTS.write("\n" + RESULT_PREFIX + json.dumps(data) + "\n")   # on a line of its own, whatever came before
    RESULTS.flush()


def load_model(device: str):
    offline_hub()
    prepare_gpu_budget()
    import torch
    from huggingface_hub import snapshot_download
    from qwen_tts import Qwen3TTSModel

    source = snapshot_download(MODEL, local_files_only=True)
    if device.startswith("cuda"):
        cap_gpu_memory(device, torch)
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        device = "cuda:0" if device == "cuda" else device
    else:
        dtype = torch.float32
    return Qwen3TTSModel.from_pretrained(source, device_map=device, dtype=dtype, attn_implementation="sdpa")


class Prompts:
    """The clone prompt of each clip (speech codes + speaker embedding), computed once; one voice at a time."""

    def __init__(self, model):
        self.model = model
        self._memory: dict = {}

    def get(self, clip: str, transcript: str):
        key = (clip, os.stat(clip).st_mtime_ns, transcript)
        if key not in self._memory:
            items = self.model.create_voice_clone_prompt(ref_audio=clip, ref_text=transcript or None,
                                                         x_vector_only_mode=not transcript)
            self._memory = {key: items}
        return self._memory[key]


def synthesize(model, prompt, text: str, language: str, progress: bool = False):
    """(float waveform, sample rate) of the whole text, sentence group by sentence group."""
    import numpy as np

    pieces = split_text(text)
    if not pieces:
        raise ValueError("empty text")
    waves, rate = [], 24000
    for number, piece in enumerate(pieces, 1):
        if progress:
            print(f"piece {number}", flush=True)
        wavs, rate = model.generate_voice_clone(text=piece, language=language, voice_clone_prompt=prompt,
                                                max_new_tokens=max_tokens(piece))
        waves.append(np.asarray(wavs[0], dtype="float32").reshape(-1))
    return np.concatenate(waves), rate


def write_wav(path: str, audio, rate: int) -> None:
    """16-bit mono PCM (the standard library's wave: no audio package needed)."""
    import wave

    import numpy as np

    pcm = (np.clip(np.asarray(audio, dtype="float32"), -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(path, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(int(rate))
        target.writeframes(pcm.tobytes())


def handle(model, prompts: Prompts, request: dict) -> dict:
    transcript = str(request.get("reference_text") or "").strip()
    prompt = prompts.get(str(request["reference"]), transcript)
    audio, rate = synthesize(model, prompt, str(request["text"]), pick_language(request.get("language")))
    write_wav(str(request["output"]), audio, rate)
    return {"ok": True, "mode": "icl" if transcript else "xvector"}


def serve(device: str, loader=None) -> None:
    sys.stdout = sys.stderr                     # warnings and prints of the libraries never mix with answers
    try:
        model = (loader or load_model)(device)
        prompts = Prompts(model)
    except Exception as exc:                    # not installed, the model not in the cache, out of the GPU budget
        answer(failure(exc, "ready"))
        return
    answer({"ready": True, "device": device})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            answer(handle(model, prompts, json.loads(line)))
        except Exception as exc:                # one bad request never stops the worker
            answer(failure(exc))
        finally:
            if device.startswith("cuda"):
                free_gpu_cache()


def main(argv: list[str]) -> None:
    if len(argv) > 1 and argv[1] == "--serve":
        serve(argv[2] if len(argv) > 2 else "cpu")
        return
    if len(argv) < 4:
        sys.exit("usage: qwen3tts_tts.py <text_file> <clip.wav> <output.wav> [language] [device] [transcript_file]"
                 " | --serve [cpu|cuda]")
    text_file, clip, output = argv[1], argv[2], argv[3]
    language = pick_language(argv[4] if len(argv) > 4 else "")
    device = argv[5] if len(argv) > 5 else "cpu"
    transcript = ""
    if len(argv) > 6:
        with open(argv[6], encoding="utf-8") as handle_file:
            transcript = handle_file.read().strip()
    with open(text_file, encoding="utf-8") as handle_file:
        text = handle_file.read()
    model = load_model(device)
    audio, rate = synthesize(model, Prompts(model).get(clip, transcript), text, language, progress=True)
    write_wav(output, audio, rate)
    print("ok", flush=True)


if __name__ == "__main__":
    main(sys.argv)
