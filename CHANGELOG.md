# CarlEgid changes

What each version brings, newest first. Settings > Updates shows the sections newer than the installed version
before the owner updates, and the push check (scripts/ci/check_release_notes.py) refuses a push to GitHub's main
without the section of its version. How to write one: docs/UPDATES.md, "Every push is an update".

A section is `## <version> - <date>`, then one line per change (`- ...`). A step the owner must do by hand after
updating (a package to install, a setting to write) is a line `- Action: ...`: the page shows it apart.

## G:001.0619 - 2026-11-30
- Training with CarlEgid's own engine is about 8% faster again. On this computer (Qwen3-1.7B, default settings) a run
  trains 2,141-2,170 tokens per second against 1,981-2,017 with G:001.0618, with the same loss. Every idea left from
  the study of how Unsloth trains was written as CarlEgid's own code and measured; each one is in
  docs/research/2026-11-30-trk2-A.md to -F.md:
  - LoRA dropout is now applied inside the adapters' own matrix products. It cost 8.8% of the speed and now costs
    1-2%.
  - The 4-bit weights are unpacked in one step that gives exactly the same numbers as bitsandbytes, and the unpacked
    copies are kept in the GPU memory the run leaves free (1.1 GB here). If memory runs out, this cache is given
    back first and the run goes on.
  - Qwen3's q / k normalisation and its rotary step run as one step: a little faster, 285 MB less memory with the
    layers kept.
  - The loss is now exact when the model is already very sure of the right token. Before, its loss and its gradient
    were rounded to zero there.
  - The NaN check of 0618 now runs on the GPU without waiting; the step waits for the processor 2 times instead of 9.
- Merged export (lora_merge.py) has a new option `--rounding stochastic|float32`. The default stays as before: it
  measured best on a 100-step adapter, while stochastic rounding was better only on a 20-step one.
- Moving part of a run's memory to RAM can now be done layer by layer. It measured as a tie on this GPU, so it stays
  off.
- The training measurement now keeps layers the way a real run does. Its earlier figures with layers kept are not
  comparable with the new ones.
- The interface now carries the right version number. With 0618 it still said 0617.

## G:001.0618 - 2026-11-30
- Training is much faster with CarlEgid's own engine (carlegid_triton). On this computer (Qwen3-1.7B, default
  settings) a run trains 1,949 tokens per second against 1,287-1,351 this morning, with the same loss
  (docs/research/2026-11-30-training-engine-measured.md). Two reasons:
  - CarlEgid's fast training steps were skipped whenever LoRA dropout was on, and it is on by default (0.05). They now
    do the dropout themselves.
  - The layers that fit in the free GPU memory are no longer computed twice. This is the new default
    (Settings key `mlresearch.training_recompute: auto`; `all` keeps the old way). The run uses more GPU memory (5.2 GB
    instead of 2.2 GB here), only what was free when it started.
- If a run runs out of GPU memory because of this, it does not fail: it goes back to the old way from that step on,
  and its log says so.
- A training step whose numbers become invalid (NaN or infinite) is now skipped instead of spoiling the whole adapter;
  three in a row stop the run with the reason and advice. Before, the run went on to the end with a broken adapter.
- The G:001.0617 comparison had left out CarlEgid's best engine. Measured again: CarlEgid 1,747-1,788 tokens per
  second against Unsloth's 1,753-1,790, with 76 MB less GPU memory; with the layers kept, CarlEgid 2,002-2,285.
- How Unsloth trains was studied from its installed code as ideas only, nothing copied
  (docs/research/2026-11-30-unsloth-clean-room-ideas.md); the ideas still to try are listed in TODO_LIST (TRK-2).

## G:001.0617 - 2026-11-30
- The training measurement (scripts/training/lora_backend_bench.py) works again: CarlEgid's own methods stopped at
  once (the engine package not found), and its check "wait while someone chats" never reached a CarlEgid running
  without https, so it always read "nobody chats".
- Measured here on Qwen3-1.7B (QLoRA, 1,024 tokens, batch 2, the same loss for all): Unsloth 1,812 tokens/s with
  2.4 GB of GPU memory; plain peft 905 with 7.2 GB; CarlEgid's own method 591 with 3.8 GB; Liger 606 with 4.2 GB.

## G:001.0616 - 2026-11-30
- Unsloth Studio measured on this computer against CarlEgid, with the same model and questions
  (docs/research/2026-11-30-serving-speed-measured.md). After a tool call Unsloth reads the whole conversation again
  (372 tokens), CarlEgid only the new part (41): the next answer starts 2.5-3 times sooner. On ordinary answers
  CarlEgid is as fast or faster (4B: 80.8 against 65.4 tokens per second); on the tool-call answer itself Unsloth is
  about 0.1 s faster. No change to the program.

## G:001.0615 - 2026-11-30
- Editors and agents that talk to CarlEgid's OpenAI-compatible address (/v1) now get a model switched on for
  llama-server (Settings > Models > llama.cpp) from CarlEgid's own llama-server, like CarlEgid's chat does. Before,
  Ollama loaded a second copy of the model beside the server. If the server cannot start (no GPU, busy), Ollama answers
  as before; a request with images stays on Ollama.
- reasoning_effort "none" switches the model's thinking off on llama-server too, as it does on Ollama.

## G:001.0614 - 2026-11-30
- An unused import left in the updater by 0613 is removed, so the code checks pass again.

## G:001.0613 - 2026-11-30
- On Windows, the updater now keeps running when it closes the old CarlEgid processes.
- The update panel reports the restart, waits for the new engine and interface, then reloads automatically.
- Action: If an older Windows update gets stuck while stopping, stop CarlEgid with its launcher, run git pull --ff-only origin main in the installed Git copy, then start CarlEgid again.

## G:001.0612 - 2026-11-30
- A dense model can now answer from CarlEgid's own llama-server instead of Ollama. Measured here, it is as fast as a
  plain llama-server and up to 15% faster than Ollama, and after a tool call it reads only the new part of the
  conversation. A dense model switched on in Settings > Models (llamacpp.models) is now really served by llama-server,
  from Ollama's own file: before, switching on a model that is not a Mixture-of-Experts did nothing. Without a GPU, or
  if llama-server fails, the model goes back to Ollama by itself.
- The warm-up at start-up no longer loads a second copy of the model on Ollama when the model runs on llama-server.
- Settings > Models says when a dense model is served by llama-server, in all ten languages.
- Action: to move the 9B to llama-server on another computer, add `llamacpp: {models: [qwen3.5:9b]}` to
  config/settings.local.yaml (or switch it on in Settings > Models) and restart CarlEgid; it needs a CUDA build of
  llama-server (see docs/INSTALL.md).

## G:001.0611 - 2026-11-30
- llama.cpp: the release builds unpacked by hand in ~/.local/opt/llama.cpp*/ are now found without any setting. On
  this computer that is the CUDA build b12359, so CarlEgid's own llama-server is available. Among builds of the same
  backend, the newest is used. No model is moved to it until you switch one on in Settings > Models.
- A new measure of chat speed (scripts/bench/serve_speed_bench.py): on this computer CarlEgid's llama-server
  answers as fast as a plain llama-server and 2-15% faster than Ollama, and after a tool call it reads 41 tokens
  again where Ollama reads 367 (docs/research/2026-11-30-serving-speed-measured.md).

## G:001.0610 - 2026-11-30
- The installer now uses dependency lists that include Windows packages where needed and skip Linux-only packages on Windows.
- The full engine requirements now include Jinja2 and use PyAV 19.0.2 in place of the withdrawn 19.0.1 release.
- Action: Refresh the pinned requirements for your installed profile in its conda environment before applying the update. For the full engine, install Jinja2 3.1.6, MarkupSafe 3.0.4 and PyAV 19.0.2.

## G:001.0609 - 2026-11-29
- Settings > Updates: a button asks CarlEgid's GitHub repository what is new and shows these notes and the list of
  changes; "Update now" takes a backup of the data folder, waits until nobody chats, restarts CarlEgid on the new
  version and undoes the update by itself when the new version does not start.
- The proof of a coding turn bound to the files it was proven on (shown in the delivery report and the run API).
- LlamaFactory's dataset_info.json can be imported (import_dataset.py --dataset-info DIR --dataset NAME).
- Every push to GitHub's main is checked (.githooks/pre-push): version raised, a section here, requirement changes
  said, history never rewritten.

Earlier versions (up to G:001.0608): the git history.
