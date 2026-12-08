# Capabilities: what to ask and what happens

**The idea.** You write a request; the engine's agent loop chooses tools, asks your permission where a tool's policy
says `ask`, runs them, checks the result and answers. The same request works from the interface, `carlegid ask`, the
SDK or `/v1` with `model: "carlegid"`. Below, each area with a request to try and the parts of the code that serve it.

The examples need the models of the area to be installed (Settings > Health lists what is missing). Quality is not
claimed anywhere: what has been measured is in [docs/CLAIMS.md](../CLAIMS.md).

## Chat and agent

```text
Plan a three-day trip to Lisbon in March, check the weather averages, and give me a packing list.
```

The router ("Auto" model) sends simple conversation to a small model and multi-step work to a larger one
(`router` in `config/settings.yaml`). Complex tasks get a plan in the working memory, then execution with tools, then
a check of files and results before the answer. Writing while it works is taken in at the next safe point.
Specialists (`coder`, `researcher`, `documents`, `media`, `computer`, `email`) can run in parallel
(`delegate_task`, `delegate_parallel`). Code: `engine/agents/`.

## Coding agent

```bash
carlegid run --project ~/code/myapp "add a test for the parser and make it pass"
carlegid review --project ~/code/myapp          # the uncommitted changes reviewed, nothing changed
```

The project folder becomes the root of paths, searches and tests. Tools: `edit_file` / `multi_edit` (only what was
read can be edited), `search_code`, `find_files`, `file_outline`, `code_navigation`, `run_tests`, `shell_session`,
`undo_changes`. Commands and scripts run in a sandbox (bubblewrap, or a Podman / Docker container): writes only in the
project and the chat's folder, network off unless a command asks with a reason. Every turn is a restore point.
Benchmarks: `python scripts/bench/run_coding_bench.py` (results are local; none is claimed yet). Code:
`engine/coding/`, `engine/tools/code/`, `engine/sandbox/`.

## Documents (RAG)

```bash
curl -X POST http://127.0.0.1:8780/api/knowledge/sources -H "Content-Type: application/json" -d '{"path": "~/papers"}'
```

```text
In my papers, which experiments used a learning rate above 1e-3? Cite the files.
```

Folders are indexed (PDF, Word, OpenDocument, slides with notes, spreadsheets, EPUB, e-mail, notebooks, code...) with
semantic (`bge-m3`) and text search; answers cite file and position and carry an evidence card (queries, excerpts,
ranks, sentences not backed by the documents). `read_document` reads one document in full within the context limit;
a per-chat "Documents only" switch keeps the answer to the documents. Scanned pages and images go through OCR
(`knowledge.ocr`: Tesseract, else the vision model); a PDF with a poor text layer is read again
(`knowledge.pdf_extractor`). Hard documents (tables, formulas, scans) can be read by Granite-Docling v2, off by
default: `knowledge.granite_docling: true` with the optional `carlegid_media` environment and its model
([INSTALL](../INSTALL.md#optional-the-media-environment-carlegid_media)). Code: `engine/knowledge/`.

## Images, video, music, speech

```text
Generate an image of a lighthouse at dusk, 16:9, then a 5-second video of the waves.
Write a 30-second piano piece in a calm mood.
Read this paragraph aloud.            Transcribe meeting.m4a with timestamps.
```

| Tool | What | Runs on |
|---|---|---|
| `generate_image`, `edit_image`, `upscale_image` | text to image, guided or area edits, 4x upscaling | ComfyUI (default Z-Image Turbo; Real-ESRGAN) |
| `generate_video`, `extend_video`, `add_audio_to_video` | text / image to video | ComfyUI (default Wan 2.2 TI2V 5B) |
| `generate_music` | music with or without lyrics | ComfyUI (ACE-Step) |
| `text_to_audio`, `transcribe_audio` | speech synthesis, speech to text | Piper / Kokoro; faster-whisper (optional: Parakeet) |
| `separate_audio` | a song split into vocals + instrumental, or vocals / drums / bass / other (weights' licence unclear: personal use) | audio-separator (BS-RoFormer, htdemucs) |
| `save_voice`, `speak_with_voice` | a custom voice from a sample | Chatterbox (optional environment); asks you to declare consent |
| `ocr_document` | text from scans | a vision model or RapidOCR |

ComfyUI is started when needed and the language models are unloaded from the GPU first. Code: `engine/tools/media/`,
`engine/integrations/comfyui/`.

Speech to text has two qualities: fast (`speech.stt_model_fast`, default `small`; voice input always uses it) and
accurate (`speech.stt_model_accurate`, default `large-v3`, local files only), both faster-whisper. NVIDIA
Parakeet-TDT-0.6B-v3 (25 European languages, Italian included; punctuation, capitals and word times) can replace
faster-whisper for either quality: `speech.stt_parakeet: off | fast | accurate | both` (off by default). It runs in its
own worker with the `carlegid_vllm` environment (`speech.parakeet_python`: torch and transformers 5.22 or later)
from the local folder `speech.parakeet_model` (default `~/00_MODELLI_LLM/parakeet-tdt-0.6b-v3`: `model.safetensors`,
`config.json`, the tokenizer and processor files; never downloaded), on the GPU when it has 2.5 GB free at the start
(`speech.parakeet_device: auto | cpu | cuda`), and stops after `speech.stt_fast_idle_s` unused. A language outside its
25, a missing environment or folder, or any failure sends that request to faster-whisper (logged once; after three
failures in a row it is left aside until the engine restarts). Compare the engines on your own recordings with
`scripts/bench/stt_compare.py`. Code: `engine/assistant/speech/speech_to_text.py`, `parakeet_worker.py`, helper
`engine/sandbox/helpers/parakeet_stt.py`.

Parakeet-TDT-0.6B-v3 by NVIDIA, licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/); used
unmodified, through the Hugging Face transformers port of the checkpoint.

## Custom agents, saved prompts, recipes

```markdown
<!-- ~/project/.agents/agents/reviewer.md -->
---
name: reviewer
description: Reviews a diff for correctness and missing tests
tools: [read_file, search_code, git_diff]
---
Review the uncommitted changes. List concrete problems with file and line.
```

Then `@reviewer check my last change` in a chat (`@agent:reviewer` in VS Code). An agent's `tools` can only narrow
the tools of the turn; its text never changes permissions. `.claude/agents/` and `.goose/agents/` files are read
too. Saved prompts take `{{variables}}`; recipes (YAML, goose-compatible subset) run with
`carlegid run --recipe file.yaml --params key=value`. Code: `engine/agents/custom/`, `engine/agents/recipes/`.

Built-in domain agents (science, engineering, humanities...) exist in `engine/domains/` but are **off by default**
(`agent.domain_agents: false`): kept for later revision, not part of the current product.

## Web, research, automations

`web_search`, `fetch_webpage` and `deep_research` (plan, parallel searches, report with citations) reach the
Internet only when you ask for them. Reminders and scheduled tasks run even when no chat is open. Code:
`engine/tools/web/`, `engine/assistant/scheduler/`.
