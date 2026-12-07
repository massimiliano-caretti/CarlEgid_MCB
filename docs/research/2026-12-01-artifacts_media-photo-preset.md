# Photo preset measurement for FLUX 3 Image Klein (PHT-1, 2026-12-01)

## Why it is measured again

The preset in force (`photo-flux3-8gb`: 20 steps, 1024x1024, `engine/integrations/comfyui/photo_preset.py` `TIERS`)
came from two images of a 2026-11-25 test. Its README and reference picture are not in CarlEgid's data (the copy is
in the source repository's data, which is never read from here), and no script made them. The measurement is
therefore made again from scratch with a script, a new reference that is not a person, and results kept in the
repository instead of the live data folder.

## Method

`scripts/bench/photo_preset_bench.py` (ComfyUI client in `scripts/bench/photo_preset_comfy.py`):

- Model: FLUX 3 Image Klein `flux-3-image-klein-Q8_0.gguf` (UnetLoaderGGUF), text encoder
  `qwen3vl_4b_fp8_scaled.safetensors`, VAE `flux3-klein-vae.safetensors`, all already installed in
  `~/00_MODELLI_LLM/FLUX-3-Image-Klein` and found through ComfyUI's `extra_model_paths.yaml` (read only).
- Graphs: CarlEgid's own `flux3.text_to_image` and `flux3.with_references` (KSampler euler / simple, CFG 1), so the
  numbers are those of the real photo path, the heavier reference path included.
- Images, all seed 42 and one prompt:
  1. the reference: a studio photo of a brass pocket watch (an object, no person), text -> image, 1024x1024, 20 steps;
  2. the reference path at 20, 24 and 28 steps, 1024x1024;
  3. the same at 1152x1152, 1280x1280 and 1024x1280 at `--size-steps` (default 20, the preset in force).
  Seven images, within the "at most 8" of the TODO item.
- Recorded per image: ComfyUI's own execution time (history `execution_start` .. `execution_success`), the GPU
  memory peak of the ComfyUI process and of the whole card (nvidia-smi every 0.5 s), out-of-memory errors, and
  whether ComfyUI had to keep part of a model outside the GPU ("loaded partially" in its log). One step's time is
  `(t28 - t20) / 8`. The memory peak does not depend on the step count, so the owner's visual choice of the steps
  never needs the sizes measured again: their time at another step count is computed from the step time.
- ComfyUI is a process of the bench's own, on a free local port (never 8188, never 8770-8779 or CarlEgid's ports),
  with `--output-directory`, `--input-directory`, `--temp-directory` and `--user-directory` in a work folder: nothing
  is written into ComfyUI's folders. Nothing is downloaded or installed.
- The shared GPU: the bench holds the GPU flock for the whole run, waits while a chat is in progress on the live
  CarlEgid (`/api/chat-active/all`), while other processes hold more than 1000 MB of the GPU (an Ollama model left
  loaded) and while the GPU is within 5 C of its slowdown temperature; a chat that starts during an image interrupts
  it (`/interrupt`) and the image runs again after the chat. `--max-minutes 30` skips an image that would not fit.
- Output: `eval/results/photo_preset/<date>/` (README.md with the table, results.json, a JPEG copy of every image for
  the owner to look at); the PNG originals stay in the work folder.
- `--dry-run` checks the model files and builds every graph; `--dry-run --start-comfy` also starts ComfyUI on the
  CPU (no GPU memory, no lock), checks every graph against its `/object_info` (node types and the model files it
  offers) and stops it. Both were run: "every node and model file offered", ComfyUI answered in 12-26 s and stopped
  cleanly, no process left.

## Status of the measurement

Not run in this session: the GPU lock was held by a queue of other runs for the whole time this item had (see the
work report); the GPU itself was free (83 MB used). The command, ready for the GPU queue:

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/bench/photo_preset_bench.py \
        --gpu-lock <scratchpad>/gpu.lock --work <scratchpad>/pht1_work

About 20-25 minutes of GPU (7 images; the first one loads the models).

## What stays with the owner

- Looking at the JPEG copies and choosing the step count: only then `TIERS` change (the code is not touched by
  this item).
- The 6 GB and small presets (`photo-flux3-6gb`, `photo-flux3-small`) need a smaller card, perhaps the owner's
  Windows PC: the same script runs there with `--comfy-root` and `--comfy-python` pointing at that ComfyUI, and
  `--sizes 896x896,768x768`.
