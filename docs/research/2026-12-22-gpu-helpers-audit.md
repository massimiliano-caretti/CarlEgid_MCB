# GPU helpers audit (2026-12-22)

Why: on the 8 GB card the speech-to-text helper (Parakeet) held 6.2 GB on CUDA and the chat model loaded 23% on the
GPU (6.9 tokens/s instead of 76). Release 0780 made a general rule in `engine/llm/residency/helper_gpu.py`: a helper
takes the GPU only with room beside the chat model's planned footprint (`room` / `room_here`), caps its CUDA memory
where the library allows it, releases it after an idle time, gives way to a generation or a chat model's load (never
mid-request), and falls back to the CPU. This audit lists every model outside the chat engine that can touch the GPU
and brings the remaining ones into that rule.

VRAM figures are **estimates** from model sizes unless marked *measured*. Nothing was run on the GPU for this audit.

| Helper | Where it loads | Default device | VRAM it can hold | Rule before | Now |
|---|---|---|---|---|---|
| Parakeet-TDT-0.6B-v3 (speech to text) | `assistant/speech/parakeet_worker.py` → `sandbox/helpers/parakeet_stt.py` (subprocess) | auto | capped 1536 MB + ~500 MB context (*measured* 6.2 GB uncapped) | yes (0780) | unchanged |
| Saved voices: Chatterbox, WhisperSpeech small/medium, Qwen3-TTS | `assistant/speech/cloned_voice.py` → `voice_clone.py`, `whisperspeech_tts.py`, `qwen3tts_tts.py` | auto | 4000 / 2500 / 5500 / 4000 MB (engine's measured needs) | yes (0780) | unchanged |
| speak_with_voice (one run of the above) | `tools/media/voices.py` | auto | as above | yes (0780) | unchanged |
| Audio separation (Demucs, BS-RoFormer) | `tools/media/separation.py` → `audio_separation.py` | auto | per model (`vram_mb`) | yes (0780) | unchanged |
| Local reranker (CrossEncoder / FlagReranker) | `knowledge/reranker.py`, in the engine's process | auto | 700 MB, 1200 MB for a "large" one | yes (0780, GpuResident, not capped: a torch cap is per process) | unchanged |
| pyannote diarization pipeline | `assistant/speech/diarization/backends.py`, in-process | auto | ~1500 MB | yes (0780, GpuResident) | unchanged |
| pyannote embedder, sherpa-onnx diarization | same file | CPU (no `.to()`, provider cpu) | 0 | n/a | unchanged |
| **Granite-Docling v2 500M** | `knowledge/granite_docling.py` → `sandbox/helpers/granite_docling.py` (subprocess) | auto | ~1.1 GB bf16 weights + vision tiles + KV cache: 3000 MB planned, **uncapped** | partial: room yes; no CUDA cap, no per-page cache release, 300 s idle | **cap 2500 MB + 500 context, cache freed after every page, start out of budget → CPU, page out of budget → usual reader, `knowledge.granite_docling_gpu_idle_s` 120 s** |
| **faster-whisper (CTranslate2)** | `assistant/speech/speech_to_text.py`, in-process | cpu (`speech.stt_device`) | small ~0.5 GB + work, large-v3 ~3.1 GB fp16 weights + ~0.7 GB | **no**: `auto` went straight to CTranslate2 (= CUDA whenever present), `cuda` uncoordinated | **`auto`: refused/room check, else CPU (no engine: as before); on the GPU a GpuResident (counted, shared use per transcription, dropped for the chat model / a generation, `speech.stt_gpu_idle_s` 120 s). No cap: CTranslate2 has none (its cache keeps ≤ 200 MB of freed blocks)** |
| **Reranker llama-server, `reranker_gpu_layers` ≠ 0** | `knowledge/reranker_server.py` (subprocess) | CPU (layers 0, GPUs hidden) | Qwen3-Reranker-0.6B Q8_0 ~0.6 GB + context, ~1 GB | partial: generation hook + shared uses; not released for a chat model's load | **also a HelperLease (own generation hook kept): a chat turn / a chat model's load / slow mode stop it, never mid-request** |
| **pix2tex formula OCR** | `domains/science/mathematics/tools.py` → `math_ocr.py` (sandbox) | CPU in the task sandbox (no GPU devices); CUDA when it sees one (profile off) | ~0.1 GB weights, ~0.6 GB with context | no (unsandboxed case) | **GPU hidden (`CUDA_VISIBLE_DEVICES=""`): always CPU** |
| **Biology helper: Cellpose, StarDist (TensorFlow), BioCLIP, BirdNET** | `domains/science/biology/__init__.py` → `biology_engine.py` (sandbox) | CPU in the task sandbox; StarDist's TensorFlow maps nearly the whole card when it sees one | up to the whole card (TF default) | no (unsandboxed case) | **GPU hidden: always CPU** |
| Kokoro-82M TTS | `assistant/speech/kokoro_voice.py` → `kokoro_tts.py` | always `--serve cpu` | 0 | n/a | unchanged |
| Piper TTS, Piper alignment | `assistant/speech/text_to_speech.py`, `piper_alignment.py` | CPU (onnxruntime, `use_cuda` False) | 0 | n/a | unchanged |
| Claim NLI (mDeBERTa) | `knowledge/claim_nli.py` → `claim_nli.py` | CPU, GPUs hidden | 0 | n/a | unchanged |
| YuNet faces, plant ID, video frames | `security/guards/face_detection.py`, `domains/everyday/agriculture/identify.py`, `tools/media/video_watch.py` | onnxruntime `CPUExecutionProvider` | 0 | n/a | unchanged |
| Machine translation (CTranslate2) | `domains/humanities/translation/mt.py` | `device="cpu"` | 0 | n/a | unchanged |
| RapidOCR | `tools/files/ocr.py` → `rapid_ocr.py` | CPU (no `use_cuda`) | 0 | n/a | unchanged |
| mediapipe pose (fitness, psychology, film) | `sandbox/helpers/pose_stream.py`, `psychology_observe.py`, `domains/arts/film/tools/process.py` | CPU (no GPU delegate) | 0 | n/a | unchanged |
| TripoSR photo → 3D | `tools/media/photo_mesh.py` → `triposr_mesh.py` | GPU only | *measured* 2.2 GB peak | exclusive_gpu: **frees the language models** | unchanged — owner's decision (see below) |
| Blender scenes, ComfyUI (images, video, music) | `tools/media/scene3d.py`, `tools/media/generation.py` | GPU | whole card | exclusive_gpu: frees the language models | unchanged — explicit generations |
| Fine-tuning, ML research jobs, Julia CUDA check | `domains/science/mlresearch/…`, `llm/training/launcher.py`, `domains/computing/julia/tools/perf.py` | GPU when asked | user's job | preemptible background lease (training) / explicit request | unchanged — user jobs |
| Ollama embedding / vision models, steering backend | memory planner, `llm/activation_steering` | — | — | chat-engine models (memory planner, slow mode) | unchanged |
| Agent-written code (`sandbox_gpu: auto`) | `tools/code/*` | GPU devices when the code imports ML libraries | user's code | not a helper | out of scope |

## Also fixed: a shared GPU use inside another

The `/v1` audio endpoint and the media studio take a shared GPU use around a recognition or a saved voice
(`api/compat/gpu_admission.speech_slot`, `api/media_studio/runner.py`), and the recognizer / voice worker takes its own
inside it (Parakeet since 0780, the saved voices since 0780, faster-whisper now). With a ComfyUI generation queued
between the two the inner one waited for the generation, which waited for the outer one: a deadlock (reproduced by
`tests/unit/llm/residency/test_helper_gpu_audit.py`, which times out without the fix). `GpuCoordinator.shared()` is now
re-entrant within one flow (`holds_shared`, a context variable valid while the outer use lasts): the inner use is
counted but does not wait.

## Needs a live GPU check (owner's go)

- Granite-Docling under the 2500 MB cap: a dense page with the fine route (256 vision tokens per tile) and 4096 new
  tokens; a page beyond the cap is read by the usual path, so a too-small cap shows as more pages on pypdf/Tesseract.
- faster-whisper `stt_device: auto` on the 8 GB card beside qwen3.5:4b: the room answer, the drop on a chat turn and
  that CTranslate2 gives the VRAM back when the model is dropped (nvidia-smi before/after).
- The reranker llama-server with `reranker_gpu_layers: -1`: stopped by a chat turn whose model is not whole in VRAM.

## For the owner

TripoSR, the Blender scenes and ComfyUI still free the language models from the GPU (`exclusive_gpu`, owner's choice
of 2026-12-18 for TripoSR). They are explicit generations asked by the user, not helpers, so they were left as they
are; with room beside the chat model TripoSR (2.2 GB measured) could run without freeing it — a decision for the owner.
