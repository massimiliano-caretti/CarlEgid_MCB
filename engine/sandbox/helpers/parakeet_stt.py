"""
Helper run in the "carlegid_vllm" environment (torch + transformers >= 5 with the Parakeet classes): speech to text
with NVIDIA Parakeet-TDT-0.6B-v3 (CC-BY-4.0, 25 European languages, punctuation and capitals, its language detected
by itself) from a local Hugging Face folder (model.safetensors, config.json, tokenizer and processor files).

    python parakeet_stt.py --serve <model folder> [cpu|cuda] [GPU budget in MB]

Keeps the model loaded and answers the requests that arrive on stdin, one JSON object per line
({"audio": path of raw float32 mono samples at 16 kHz, "chunk_s"?}), with a line "@@RESULT {json}" each:
{"ok": true, "segments": [{"start", "end", "text", "words": [[start, end, word], ...]}], "seconds": work time} or
{"ok": false, "error", "out_of_memory"?}. The first line it prints is "@@RESULT {"ready": true, "device"}" (or
{"ready": false, "error"}). It exits when stdin is closed.

On the GPU it shares the card with the chat model, so its memory is bounded (found live 2026-12-22: unbounded, it held
6.2 GB of 8 and the chat model loaded 23% on the GPU, 6.9 tokens/s instead of 76):
  - the CUDA caching allocator is capped at the budget (torch.cuda.set_per_process_memory_fraction; default 1536 MB:
    the bf16 weights are ~1.2 GB) and given back after every request (torch.cuda.empty_cache);
  - the audio is read in pieces of at most CUDA_CHUNK_S (the encoder's attention grows with the square of a piece);
    a piece that still runs out of the budget is read again in halves down to MIN_CUDA_CHUNK_S, then the request
    answers "out_of_memory" (the engine's worker then reads it on the CPU);
  - a model that does not even load within the budget answers {"ready": false, "out_of_memory": true}: the worker
    starts it again on the CPU (a fresh process: no CUDA context left on the card).

The log-mel features are computed here (the same recipe as transformers' ParakeetFeatureExtractor: pre-emphasis,
Hann window of 400 samples, FFT 512, hop 160, Slaney mel filters, log, per-utterance normalisation) because that class
needs librosa only for its filter bank, and librosa is not in this environment: the filters come from transformers'
own mel_filter_bank (Slaney scale and norm, the values librosa gives).

Word times come from the TDT durations: each emitted token starts at the encoder frame its step was on (the sum of the
durations before it) and lasts its own duration; a frame is hop * subsampling / rate = 80 ms. Offline at run time.
"""

import json
import os
import sys
import time

RESULT_PREFIX = "@@RESULT "
SAMPLE_RATE = 16000
EPSILON = 1e-5
LOG_ZERO_GUARD = 2 ** -24
SUBSAMPLING = 8                         # encoder frames are 8 feature frames (the processor's subsampling_factor)
CHUNK_S = 300.0                         # longer audio is read in pieces cut at a quiet moment (encoder attention memory)
CUDA_CHUNK_S = 30.0                     # ... at most this long on the GPU (its memory is capped: module docstring)
MIN_CUDA_CHUNK_S = 8.0                  # a piece out of the GPU budget is halved down to this, then out_of_memory
GPU_BUDGET_MB = 1536                    # the default cap of its CUDA memory (speech.parakeet_gpu_budget_mb)
MB = 1024 * 1024
SEARCH_S = 10.0                         # ... looked for in the last seconds before each cut
CPU_THREADS = 8                         # at most, on the CPU
SENTENCE_END =(".", "?", "!", "…")
SEGMENT_GAP_S = 1.0                     # a pause this long between two words starts a new segment
SEGMENT_MAX_S = 20.0                    # ... and so does a segment this long


def answer(data: dict) -> None:
    sys.stdout.write(RESULT_PREFIX + json.dumps(data, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def feature_options(folder: str) -> dict:
    """The feature extractor's options from the folder (preprocessor_config.json or processor_config.json)."""
    options = {"feature_size": 128, "hop_length": 160, "n_fft": 512, "win_length": 400, "preemphasis": 0.97}
    for name in ("preprocessor_config.json", "processor_config.json"):
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                found = json.load(handle)
        except (OSError, ValueError):
            continue
        found = found.get("feature_extractor", found) if isinstance(found, dict) else {}
        options.update({key: found[key] for key in options if key in found})
        break
    return options


class Features:
    def __init__(self, torch, options: dict):
        from transformers.audio_utils import mel_filter_bank

        self.torch = torch
        self.options = options
        filters = mel_filter_bank(num_frequency_bins=options["n_fft"] // 2 + 1,
                                  num_mel_filters=options["feature_size"], min_frequency=0.0,
                                  max_frequency=SAMPLE_RATE / 2, sampling_rate=SAMPLE_RATE, norm="slaney",
                                  mel_scale="slaney")
        self.filters = torch.from_numpy(filters.T.copy()).to(torch.float32)       # (mels, frequencies)

    def __call__(self, samples):
        """float32 samples -> (features (1, frames, mels), attention mask (1, frames))."""
        torch, o = self.torch, self.options
        audio = torch.from_numpy(samples).to(torch.float32)[None, :]
        if o["preemphasis"]:
            audio = torch.cat([audio[:, :1], audio[:, 1:] - o["preemphasis"] * audio[:, :-1]], dim=1)
        window = torch.hann_window(o["win_length"], periodic=False)
        spectrum = torch.stft(audio, o["n_fft"], hop_length=o["hop_length"], win_length=o["win_length"],
                              window=window, return_complex=True, pad_mode="constant")
        power = torch.view_as_real(spectrum).pow(2).sum(-1)
        mel = torch.log(self.filters @ power + LOG_ZERO_GUARD).permute(0, 2, 1)
        length = (samples.shape[0] + o["n_fft"] // 2 * 2 - o["n_fft"]) // o["hop_length"]
        mask = torch.arange(mel.shape[1])[None, :] < length
        valid = mel * mask.unsqueeze(-1)
        mean = valid.sum(dim=1, keepdim=True) / length
        variance = ((valid - mean) ** 2 * mask.unsqueeze(-1)).sum(dim=1, keepdim=True) / max(length - 1, 1)
        mel = (mel - mean) / (torch.sqrt(variance) + EPSILON) * mask.unsqueeze(-1)
        return mel, mask


def cut_points(samples, chunk_s: float) -> list[int]:
    """Where to cut audio longer than chunk_s: the quietest 0.1 s in the last SEARCH_S before each limit."""
    import numpy as np

    size, limit = samples.shape[0], int(chunk_s * SAMPLE_RATE)
    cuts, start, window = [0], 0, SAMPLE_RATE // 10
    while size - start > limit:
        end = start + limit
        low = max(start + window, end - int(SEARCH_S * SAMPLE_RATE))
        frames = samples[low:end][: (end - low) // window * window].reshape(-1, window)
        quiet = int(np.argmin((frames ** 2).mean(axis=1))) if frames.size else 0
        start = low + quiet * window + window // 2 if frames.size else end
        cuts.append(start)
    return cuts + [size]


def words_of(tokenizer, ids: list[int], starts: list[int], spans: list[int], frame_s: float,
             offset_s: float) -> list[list]:
    """Tokens -> [[start s, end s, word]]: a piece beginning with the SentencePiece space starts a new word."""
    words: list[dict] = []
    pieces = tokenizer.convert_ids_to_tokens(ids)
    for token_id, piece, start, span in zip(ids, pieces, starts, spans):
        begin, end = offset_s + start * frame_s, offset_s + (start + span) * frame_s
        if not words or str(piece).startswith("▁"):
            words.append({"ids": [token_id], "start": begin, "end": end})
        else:
            words[-1]["ids"].append(token_id)
            words[-1]["end"] = max(words[-1]["end"], end)
    found = []
    for index, word in enumerate(words):
        text = tokenizer.decode(word["ids"], skip_special_tokens=True).strip()
        following = words[index + 1]["start"] if index + 1 < len(words) else word["end"]
        end = max(word["start"], min(word["end"], following))          # a word ends where the next one starts
        if text:
            found.append([round(word["start"], 3), round(end, 3), text])
    return found


def segments_of(words: list[list]) -> list[dict]:
    """Words -> segments: cut after a sentence end, at a long pause, or when a segment gets long."""
    segments: list[dict] = []
    current: list[list] = []
    for index, word in enumerate(words):
        current.append(word)
        following = words[index + 1] if index + 1 < len(words) else None
        if (following is None or word[2].endswith(SENTENCE_END) or following[0] - word[1] >= SEGMENT_GAP_S
                or word[1] - current[0][0] >= SEGMENT_MAX_S):
            segments.append({"start": current[0][0], "end": current[-1][1],
                             "text": " ".join(item[2] for item in current), "words": current})
            current = []
    return segments


class OutOfMemory(RuntimeError):
    """The model, or a piece of audio even at MIN_CUDA_CHUNK_S, does not fit in the GPU budget."""


def out_of_memory(torch, exc: BaseException) -> bool:
    error = getattr(getattr(torch, "cuda", None), "OutOfMemoryError", None)
    return (isinstance(error, type) and isinstance(exc, error)) or "out of memory" in str(exc).lower()


def cap_gpu_memory(torch, budget_mb: float) -> float:
    """The CUDA caching allocator of this process limited to budget_mb (the fraction of the card it is)."""
    total = torch.cuda.get_device_properties(0).total_memory
    fraction = max(0.01, min(1.0, budget_mb * MB / total)) if total else 1.0
    torch.cuda.set_per_process_memory_fraction(fraction, 0)
    return fraction


def tokens_only(vocab_size: int):
    """A logits processor that lets greedy search pick a TOKEN: the TDT joint's output is the token scores followed
    by the duration scores, and generate() takes the argmax of the whole row (a duration index read as a token id
    is out of the decoder's vocabulary). The durations are still read from the raw output."""
    from transformers import LogitsProcessor, LogitsProcessorList

    class TokensOnly(LogitsProcessor):
        def __call__(self, input_ids, scores):
            scores[:, vocab_size:] = float("-inf")
            return scores

    return LogitsProcessorList([TokensOnly()])


class Recognizer:
    def __init__(self, folder: str, device: str, budget_mb: float = GPU_BUDGET_MB):
        import torch
        from transformers import AutoTokenizer, ParakeetForTDT

        if device == "cuda" and not torch.cuda.is_available():
            device = "cpu"
        if device == "cpu":
            # as fast as every core on an idle CPU (measured 2026-12-08: 1.22 s vs 1.26 s for 9 s of audio), and
            # three times faster than every core when the CPU is busy (oversubscription: 16 s vs 46 s)
            torch.set_num_threads(min(CPU_THREADS, torch.get_num_threads()))
        else:
            cap_gpu_memory(torch, budget_mb)
        self.torch, self.device = torch, device
        self.dtype = torch.bfloat16 if device == "cuda" else torch.float32
        self.tokenizer = AutoTokenizer.from_pretrained(folder)
        try:
            self.model = ParakeetForTDT.from_pretrained(folder, dtype=self.dtype).to(device).eval()
        except Exception as exc:                        # not within the budget: the worker starts it on the CPU
            if device == "cuda" and out_of_memory(torch, exc):
                raise OutOfMemory(f"the model does not load within {budget_mb:.0f} MB of GPU memory") from exc
            raise
        self.options = feature_options(folder)
        self.features = Features(torch, self.options)
        self.frame_s = self.options["hop_length"] * SUBSAMPLING / SAMPLE_RATE
        self.blank = int(getattr(self.model.config, "blank_token_id", -1))
        if getattr(self.model.generation_config, "decoder_start_token_id", None) is None:
            self.model.generation_config.decoder_start_token_id = self.blank      # the decoder starts from blank
        self.tokens_only = tokens_only(self.model.config.vocab_size)

    def release(self) -> None:
        """After every request on the GPU: the cached blocks go back to the card (the chat model may need them)."""
        if self.device == "cuda":
            self.torch.cuda.empty_cache()

    def _piece(self, samples, offset_s: float) -> list[list]:
        torch = self.torch
        features, mask = self.features(samples)
        with torch.inference_mode():
            output = self.model.generate(input_features=features.to(self.device, self.dtype),
                                         attention_mask=mask.to(self.device), logits_processor=self.tokens_only)
        sequence = output.sequences[0].tolist()
        # the frames generate() advanced at each step (it reads the duration head's index as the frame count)
        durations = output.durations[0].tolist() if output.durations is not None else [1] * len(sequence)
        special = set(self.tokenizer.all_special_ids) | {self.blank}
        ids, starts, spans, frame = [], [], [], 0
        for token_id, duration in zip(sequence, durations):
            if token_id not in special:
                ids.append(token_id)
                starts.append(frame)
                spans.append(max(int(duration), 1))
            frame += int(duration)
        return words_of(self.tokenizer, ids, starts, spans, self.frame_s, offset_s)

    def transcribe(self, samples, chunk_s: float) -> list[dict]:
        if self.device == "cuda":
            chunk_s = min(chunk_s, CUDA_CHUNK_S)
        return segments_of(self._pieces(samples, chunk_s, 0))

    def _pieces(self, samples, chunk_s: float, first: int) -> list[list]:
        """The words of samples (offset `first` samples in the request), read in pieces of at most chunk_s."""
        cuts = cut_points(samples, chunk_s)
        words: list[list] = []
        for begin, end in zip(cuts, cuts[1:]):
            if end - begin < SAMPLE_RATE // 10:           # a sliver at the end carries no word
                continue
            try:
                words += self._piece(samples[begin:end], (first + begin) / SAMPLE_RATE)
            except Exception as exc:
                if self.device != "cuda" or not out_of_memory(self.torch, exc):
                    raise
                self.torch.cuda.empty_cache()
                half = (end - begin) / SAMPLE_RATE / 2
                if half < MIN_CUDA_CHUNK_S:
                    raise OutOfMemory(f"{(end - begin) / SAMPLE_RATE:.0f} s of audio do not fit in the GPU "
                                      "budget") from exc
                words += self._pieces(samples[begin:end], half, first + begin)
        return words


def serve(folder: str, device: str, budget_mb: float = GPU_BUDGET_MB, recognizer_class=None) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")   # less fragmentation in the cap
    try:
        import numpy as np
        recognizer = (recognizer_class or Recognizer)(folder, device, budget_mb)
    except OutOfMemory as exc:                          # the engine's worker starts it again on the CPU
        answer({"ready": False, "error": f"OutOfMemory: {exc}", "out_of_memory": True})
        return
    except Exception as exc:                            # no transformers Parakeet, model not in the folder
        answer({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    answer({"ready": True, "device": recognizer.device})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            samples = np.fromfile(str(request["audio"]), dtype=np.float32)
            started = time.monotonic()
            segments = recognizer.transcribe(samples, float(request.get("chunk_s") or CHUNK_S)) if samples.size else []
            answer({"ok": True, "segments": segments, "seconds": round(time.monotonic() - started, 3)})
        except OutOfMemory as exc:
            answer({"ok": False, "error": f"OutOfMemory: {exc}", "out_of_memory": True})
        except Exception as exc:                        # one bad request never stops the worker
            answer({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            recognizer.release()


def budget_argument(argv: list[str]) -> float:
    try:
        return float(argv[4]) if len(argv) > 4 and float(argv[4]) > 0 else GPU_BUDGET_MB
    except ValueError:
        return GPU_BUDGET_MB


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--serve":
        serve(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "cpu", budget_argument(sys.argv))
    else:
        sys.exit("usage: parakeet_stt.py --serve <model folder> [cpu|cuda] [GPU budget in MB]")
