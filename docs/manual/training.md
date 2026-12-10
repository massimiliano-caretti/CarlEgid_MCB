# Training, data, Arena, Hub

**The idea.** Four owner-only tools around local models: fine-tune one (Training), make the data for it (Synthetic
data), compare two on the same prompt (Model Arena), find and fetch one (Model Hub). They are pages of the interface
and routes of the engine; fine-tuning is also a CLI command and a chat / MCP tool (`finetune_read`, `finetune_run`).
All of them share one GPU queue: a run waits while a chat turn needs the GPU, and stops for it.

## Fine-tuning

```bash
carlegid train --base-model ~/models/Qwen3-1.7B --data ~/datasets/support --plan   # the plan only: nothing runs
carlegid train --base-model ~/models/Qwen3-1.7B --data ~/datasets/support          # asks, then starts
carlegid list-checkpoints                                                          # runs, steps, losses
carlegid export <handle> --route merged --quantize Q4_K_M --run                    # into Ollama, asks first
```

The data folder holds `train.jsonl` (and optionally `validation.jsonl`); the planner reads the data and the hardware
first and refuses before anything starts when they do not fit. Objectives: SFT (LoRA / QLoRA), DPO, ORPO, KTO, GRPO
with verifiable rewards, continued pre-training, full fine-tuning or chosen layers; kinds: text, vision, embeddings,
image LoRA. Runs are resumable, write live metrics (loss, learning rate, GPU memory and temperature) and can log to
TensorBoard / W&B offline. The training runs in a separate Python environment with torch and peft
(`scripts/training/`); the engine plans, queues and supervises it (`engine/domains/science/mlresearch/training/`).
Runs live in `data/training/`. The same jobs are reachable as the OpenAI fine-tuning API (`/v1/files`,
`/v1/fine_tuning/jobs`, [docs/CLIENTS.md](../CLIENTS.md)).

Measured: nothing about training speed or quality is claimed ([docs/CLAIMS.md](../CLAIMS.md)); the compatibility of
model families with each path is [docs/MODEL_COMPATIBILITY.md](../MODEL_COMPATIBILITY.md).

### Guided path: from my data to a model

Training > **Guided path** (the switch at the top of the page, or the address `#/training/guided`) walks from a
dataset to a model on one page, in five steps. A bar of steps at the top says which are done, which one is current
and which wait, and why; click any step (or use the arrow keys) to look at it again. Each step has one main button.

1. **Data.** Type a folder or file, pick one of the training folders found, or drop a file (JSONL, JSON, CSV, TSV,
   Parquet, text or documents). **Check the data** runs the dataset importer without writing anything and lists
   the problems in plain words, each with its fix: not a training folder yet, rows that cannot be used (with the
   reason), exact duplicates, validation rows also found in training, no validation split, too few examples, plain
   text instead of conversations, examples longer than 2,048 tokens. **Prepare it for training** imports it into a
   new folder of `data/training/datasets/` (duplicates dropped, one row in ten held out for validation when there
   is no split, `sample.md` and `manifest.json` written); your files are never changed, and the same data prepared
   twice gives back the first folder. Then the step shows a few examples: **I have read these examples** records it
   (`sample_read.json`, what `train_lora.py --sample-read` writes), because a run never trains on rows nobody looked
   at.
2. **Plan.** The base model suggested for this computer is marked (on a GPU, the largest local chat model whose
   QLoRA run leaves room on the card; without one, the smallest), with the reason; any other folder can be typed.
   The Devices choice is the one of the full form. **Check the plan** shows the plan as the full form does: method,
   memory against what is free, disk, time, and why it cannot run if it cannot. **Open all settings** carries the
   choices into the full form for anything more (hyperparameters, other objectives, other kinds of run).
3. **Training.** **Start the training** asks first (it joins the queue when the GPU is busy); then the step follows
   the run live: a progress bar, step, loss, time left, speed, energy, with **Stop** (a checkpoint first), the live
   charts and the logs. A stopped run offers **Resume**.
4. **Evaluation gate.** **Run the gate** opens the gate of the run (it asks first, with its size and time); the
   verdict card comes back into the step.
5. **Export.** With a `better` verdict: **Export into Ollama** (the export dialog of the full page) and **Publish it
   to Hugging Face**. Otherwise the step says why the export waits and what usually helps (more or cleaner examples,
   another epoch, more prompts in the gate); "Export anyway…" stays, behind its confirmation.

Nothing starts by itself: the check reads only, and the run, the gate and the export each wait for your click and
their confirmation (the guided page never asks for the gate list, so `mlresearch.training_gate_auto` cannot start a
gate from it). Nothing new is stored either: the choices made before a run (data, base model) and then the run
followed are in the address, and the rest is read back from the dataset's and the run's own files, so a reload, or
the address opened later, resumes at the step where the path is. With no run in the address, **Continue with your
latest run** picks up the newest one. The path trains with the SFT objective (LoRA / QLoRA as the plan chooses); the
data routes are `GET /api/training/guided/dataset`, `POST /api/training/guided/dataset/check`, `.../prepare`,
`.../upload` and `.../sample-read` (owner only); the other steps use the routes of the full page.

### Evaluation gate: export only after a `better` verdict

A finished chat-model run (kind LoRA, vision and full fine-tuning included) has an **Evaluation gate** button. The
base model and the tuned one answer the same held-out prompts (the frozen evaluation set
`data/training/frozen_evaluation/holdout.jsonl`, or the run's `validation.jsonl`; up to 200, 24 by default, a fixed
choice by id), and a third model judges each pair in both orders, as the Model Arena's critic does: a winner only
when both orders agree, otherwise a tie. Both models also run one benchmark of the app's capability evaluation
(`smoke`, `reasoning`, `code` or `security`, graded as `scripts/eval/run_eval.py` grades it). The tuned model can be
served without exporting it: "Serve the run through PyTorch" in the gate dialog adds it to the model list.

The rule is fixed before the run and stored with it:

- `better`: at least 8 decisive pairs, the tuned model wins more and the sign test gives p < 0.05, and the
  benchmark leg is not `worse` (McNemar over its cases, as `scripts/training/keep_gate.py` reads it);
- `not better`: a leg is `worse` (the arena: more losses than wins at p < 0.05; the benchmark: a significant drop,
  or two more cases lost than won), or no more wins than losses;
- `inconclusive`: fewer than 8 decisive pairs, the benchmark could not run, or ahead without significance.

The verdict, the win rate with its Wilson interval and sign-test p, the benchmark pass rates and their delta, and
every judged sample (the two answers, both votes, the judge's reason) are written to `<run>/eval_gate.json` and shown
in a result card. GGUF / Ollama export and Hub publishing of a gated run are offered only with a `better` verdict;
otherwise the reason is shown and "Export anyway" (or "Publish anyway") goes on after a confirmation. Embedding,
voice and image runs are not gated.

The gate goes through the same GPU queue as the Arena: it waits for a chat turn, stops an answer for it and retries
it after, and restores the models that were loaded before. It starts only when the owner presses Start (after a
confirmation naming its size and an estimated duration), or by itself for the newest finished run when
`mlresearch.training_gate_auto` is on (off by default) and the Training page is open. Settings:
`training_gate_judge_model` (empty: the Arena's critic, else the default model), `training_gate_prompts` (24),
`training_gate_benchmark` (`smoke`). Routes: `GET /api/training/gates`, `GET /api/training/gate/catalog`,
`GET|POST /api/training/runs/{handle}/gate`, `POST /api/training/gate/stop` (owner only).

### Loss chart and comparison report

At the end of every run (finished, stopped or failed, not when the app itself is closing) the loss curve is drawn
from `<run>/metrics/history.jsonl` into `<run>/metrics/loss.png`: the training loss and, when the run had a
validation set, the validation loss. matplotlib draws it, in the app or else in the run's training Python; where
neither has it, the same chart is written by hand as `<run>/metrics/loss.svg`. When a gate finishes with a verdict,
`<run>/comparison.json` and `<run>/comparison.md` sum it up beside the run: the verdict and its reason, the models,
the arena counts with the win rate, its interval and p, the benchmark rates, the run's first and last loss and its
lowest validation loss, and a few judged samples (answers cut to 400 characters). A stopped gate writes neither. The
chart and the comparison are among the run's results (`finetune_read` and `carlegid mcp-serve`).

### Several GPUs or computers

**Tested here only with processes on one computer's processor** (two CPU processes talking over gloo, a tiny model
built in the test). The first run on real GPUs, and the first run over two real computers, are still to come.

The run setup of a LoRA or vision run has a **Devices** choice:

| Choice | What runs | Available when |
|---|---|---|
| **This GPU** (default) | One process on one GPU: the run exactly as before. | Always. |
| **All GPUs on this computer** | One process per GPU (torchrun on this computer). **DDP**: each GPU holds the whole model and the batch is split (the usual choice). **FSDP**: the weights are sharded over the GPUs, for a model too big for one; LoRA on a 16-bit base, SFT or continued pre-training only (QLoRA, full fine-tuning and Unsloth stay DDP, and the plan says so). | nvidia-smi finds two or more GPUs. |
| **Several computers** | One node per computer, joined over your network (DDP over gloo, which works between Linux and Windows). | `mlresearch.training_machines` lists two or more computers. |

A choice that is not possible here is greyed out with the reason in words (one GPU, no GPU, no computers listed, a
refused entry). The GPUs are counted with `nvidia-smi` when the Training page opens; the engine never imports torch
for it, so its start is unchanged. Before starting, "Check the plan" shows what will run ("Planned: 2 processes on
this computer (FSDP)").

Settings (`config/settings.yaml`, section `mlresearch`; nothing changes until you choose):

- `training_strategy: auto` - the way several GPUs of this computer share a run: `auto` (= `ddp`), `ddp` or `fsdp`.
  The Devices choice of the page wins for its run.
- `training_machines: []` - the computers of a run over several computers, the first one starts it, for example
  `[{address: 192.168.1.20, port: 29500}, {address: 192.168.1.21}]`. Only an address (IP or host name) and a port
  (1024-65535, default 29500): any other key, like a user name or a password, is refused.
- `training_this_machine: 0` - this computer's position in that list. Each computer sets its own in its
  `config/settings.local.yaml`; the first (0) is the one that starts the run.

Running over two computers:

1. On every computer: the same `training_machines` list, its own `training_this_machine`, the same base model and
   data folders (each keeps its own copy), and the training Python with torch.
2. The first computer's firewall lets the port in (29500 by default) from the other computers of your network.
3. Start the run on the first computer (Devices: Several computers). The plan shows the command for the others.
4. On each other computer, copy the run's `plan.json` and run its node:

   ```bash
   python scripts/training/train_lora.py --join plan.json --base-model <base model folder> --data <data folder>
   ```

From the command line on one computer: `python scripts/training/train_lora.py --devices all_gpus --strategy fsdp
--base-model ... --data ... --train`.

Only the first process (rank 0) writes the checkpoint, the logs, the metrics and the run record; the other processes
and the other computers only train (a joined computer keeps its own `plan.json` and random-number states in
`<run>-node<N>`). A distributed run's folder is therefore the same as a one-GPU run's, and the evaluation gate, the
export and the Hub read it as usual. NCCL carries the work between GPUs on Linux; gloo is used on Windows (with
`USE_LIBUV=0`), on the processor and always between computers. All computers must have the same number of GPUs.

### GRPO answers from a server

GRPO writes four answers per prompt at every step, and writing them is most of its time. By default the model being
trained writes them (transformers). `mlresearch.training_grpo_rollout` can hand that to a server instead:

- `vllm`: CarlEgid starts its own vLLM server for the run (the `carlegid_vllm` environment, on a free local port, with
  `--gpu-memory-utilization 0.30`) on the base model, and before each group it loads the adapter of that very step
  into it, under a new name each time, so no answer comes from older weights;
- `llama_server`: the base is converted once to a 16-bit GGUF in the run folder, and llama-server restarts with the
  step's adapter (converted to GGUF) after every step, because it cannot swap an adapter file while it runs. It needs
  llama.cpp's converters (`LLAMA_CPP_DIR`).

The prompts go to the server as tokens and the answers come back as tokens, with sampling left plain (temperature 1)
and greedy answers for the validation. The loss is still computed by the trained model on those tokens. If the
server is missing or fails, the run goes on with transformers and says so in its log; a full fine-tuning or a run on
several GPUs always uses transformers. **Off until its GPU run:** the same short run with each choice must show the
same reward curve and a shorter median step time ([docs/OFF_FEATURES.md](../OFF_FEATURES.md)).

### Image and video runs

Type **Image or video** trains a LoRA for a style or a recurring subject from a folder of captioned images (or short
clips for a video model): a `.txt` beside each file, one `caption.txt`, or `metadata.jsonl`. The images (clips) and
captions are encoded once, then only the denoiser trains on the GPU; the adapter is saved for diffusers and for
ComfyUI's LoRA loader, with a before / after sample (a GIF for a clip) and the denoising loss of the examples before
and after. CarlEgid copies it into its own `data/training/image_loras` only when you export it.

| Base (a diffusers folder) | How it trains | Setting |
|---|---|---|
| Stable Diffusion 1.x / 2.x, SDXL | the UNet, noise prediction | on |
| FLUX.1, SD3 / 3.5 | the transformer, flow matching; in 4 bits (NF4) when 16 bits do not fit (bitsandbytes, NVIDIA) | `training_image_transformer` (off) |
| Wan 2.1 text-to-video | the 3D transformer, flow matching, on square clips of 17-49 frames | `training_video` (off) |

**Flux, SD3 and video are off until their GPU run.** They were checked on the CPU on tiny pipelines only. Wan 2.1
was chosen for video because its 1.3B model trains in 16 bits on an 8 GB card with short clips, it learns the same
way as Flux and SD3, and ComfyUI loads its LoRAs. FLUX.1 needs about 12 GB even in 4 bits (the plan says so on a
smaller card); a T5 text encoder larger than the card encodes the captions on the CPU, slowly, once. Clips other
than GIF need `imageio` with ffmpeg (or PyAV) in the training Python. To turn one on, set it in
`config/settings.local.yaml` (section `mlresearch`); the trial that decides it is in
[docs/OFF_FEATURES.md](../OFF_FEATURES.md).

### Own training techniques

**Not measured yet: every one is off.** CarlEgid's own changes to a LoRA / QLoRA run, each aimed at the step time,
the video memory or the steadiness of the loss, written by us from an ideas document (no other project's code). Each
has its own setting in `config/settings.yaml` (section `mlresearch`) and stays off until the measurement below passes
its rule at an equal loss on Qwen3-1.7B. With all of them off a run is exactly the one of before (checked by a
test, byte for byte).

| Setting | What it does |
|---|---|
| `training_compact_rows` | Only the tokens that are learned (the answers) go through the model's last layer and the loss; the prompt's tokens skip it. Same loss. On the `carlegid` engine (the `carlegid_triton` engine already did it). |
| `training_precise_loss` | The loss stays exact for tokens the model is already very sure of (it used to round to 0), the average is taken over all the tokens of the whole step, and a step with nothing to learn is skipped. On several GPUs it also fixes a scale that made the steps too small. |
| `training_step_report` | A step whose loss is not a number (NaN or infinite) is skipped like one with bad gradients, and every time one of CarlEgid's kernels falls back to the slower plain path is counted. Both appear in the run's details (`progress.json` and `metrics/techniques.json`). |
| `training_recompute_measured` | After the second step, the free video memory is measured and, if there is room, more layers keep their work instead of redoing it (less work redone, more video memory used; never fewer layers than the plan). The run says how many layers and about how much memory. |
| `training_nonfinite_limit: 3` | How many skipped steps in a row stop the run (3, as before). |
| `training_merge_rounding: auto` | How an export merges the adapter into the model: `auto` (as before), `nearest`, `stochastic` (keeps small changes on average) or `float32`. |

**The measurement (run it yourself, when the GPU is free):** each technique alone against its own baseline, the same
model, data, seed and steps, twice in turn:

```bash
<training python> scripts/training/bench_pc51.py --model ~/00_MODELLI_LLM/<Qwen3-1.7B folder> \
    --out data/training/bench_pc51.json
```

`--dry-run` lists the 12 runs and the estimate without starting anything. It takes **about 20 minutes of GPU work
plus the waits for the card to cool to 60 °C** before each run (on an 8 GB laptop card, expect 30 to 50 minutes in
all). It prints a table (median step time, peak video memory, final loss, the largest loss difference from the
baseline in any step) with a verdict per technique, fixed in advance: the loss must stay within 0.02 of the
baseline at every step; then `compact_rows` and `recompute_measured` are kept only if at least 2 % faster (or at
least 3 % leaner and at most 1 % slower), `precise_loss` and `step_report` only if at most 1 % slower and at most
1 % heavier.

### Own decode loop of the PyTorch answers

**Off until its GPU run; the speed is measured later.** The models served through PyTorch (a steered model, a run's
adapter served for the evaluation gate, the gate's "steered" source) write their answers with transformers' step by
default. Two switches in `config/settings.yaml` (section `steering`) hand that to CarlEgid's own loop:

| Setting | What it does |
|---|---|
| `decode_loop: own` | INF-7. A KV cache allocated once and kept between answers (it grows in steps of 256, then doubling, keeping what it holds), the whole step of one token (every layer, the steering, the last norm and the output layer) captured in one CUDA graph and replayed, and the 4-bit layers calling bitsandbytes' GEMV directly with their scales decoded once. Llama, Mistral, Qwen2 and Qwen3 models, plain, 4-bit or with a LoRA adapter. |
| `decode_int4: true` | INF-8, only with `decode_loop: own` and a 4-bit model. Each layer of the decoder is also kept in an affine INT4 format (made from the model folder's 16-bit files, about the 4-bit size again in video memory) and multiplied by a Triton kernel of our own with 8-bit activations, integer sums per group of 128 columns. If the copies do not fit, the 4-bit GEMV is used. |

The steering stays exact: the scales of every token (fixed, scheduled or moved live) are read by the graph at each
replay; a hook of another kind makes that token run without the graph. Any other model, an error, or a sliding
window shorter than the answer: the usual path writes the answer, from the tokens already written, and the worker's
log says why once. With both switches off nothing changes and the loop is never loaded. On the processor the same
loop runs without graphs; the tests check on tiny models built from a configuration that it writes the same greedy
tokens as the usual path, that the INT4 maths matches a 32-bit matrix product within its rounding, and run the
Triton kernel in Triton's processor interpreter against its PyTorch twin.

**The measurement (run it yourself, when the GPU is free):** the usual path, the own loop and the INT4 loop on
Qwen3-1.7B in 4 bits, 3 prompts x 128 greedy tokens, two rounds in turn:

```bash
<training python> scripts/bench/inf7_decode_bench.py --model ~/00_MODELLI_LLM/<Qwen3-1.7B folder> \
    --out data/bench/inf7_decode.json
```

`--dry-run` prints the plan and the estimate, about 4 minutes of GPU plus the waits for a free card (15 minutes at
most; it waits while a chat runs on CarlEgid or ComfyUI works). It is also the optional trial `inf7-decode` of
`scripts/trials/run_all.py --only inf7-decode`. The verdicts are fixed in advance: `decode_loop` is kept when it
writes at least 1.5 times the usual tokens per second and picks the usual path's greedy token on at least 99 % of
the positions (teacher-forced); `decode_int4` when it writes at least 1.2 times the own loop's tokens per second, its
agreement with the 16-bit model is at most 2 points below the 4-bit one's, and the kernel differs by at most 1 %
from its reference.

## Synthetic data

A recipe is a list of blocks (sampled categories and numbers, LLM text / JSON / code, an LLM judge, templates,
Python / SQL / JS validators, deduplication); the flow is validate, preview, full run, training-ready dataset. An
example: `engine/domains/science/mlresearch/data_builder/examples/sql_practice.yaml` (questions about a small shop
database whose SQL must run and return rows). Page: More > Training and models > Synthetic data; routes
`/api/data-builder/*`.

## Model Arena

One prompt, two local models, answers side by side with time to first token, tokens per second, load time and
peak VRAM, and a vote (optionally blind). On a small GPU the two models run one after the other and the models that
were loaded before are restored. Votes feed a leaderboard (Bradley-Terry fit, bootstrap intervals, a minimum number
of votes). Page: More > Training and models > Model Arena; reference: [docs/MODEL_ARENA.md](../MODEL_ARENA.md).

## Model Hub

Search Hugging Face models and datasets, see each GGUF quantisation with its estimated fit on this machine, and
download a file only after a confirmation that names it, its size and its license. Downloaded files are scanned
(pickle formats flagged, `trust_remote_code` asks the owner). Models already in the Hugging Face cache are read in
place. Page: More > Training and models > Model Hub; routes `/api/model-hub/*`.

The models other apps keep are read in place too, never copied, moved or changed, and listed in "On this computer"
and among the Training page's base models with where they come from:

- **ModelScope cache**: `MODELSCOPE_CACHE`, else `~/.cache/modelscope/hub` (both of ModelScope's layouts,
  `models/<org>/<name>` and the older `<org>/<name>`); a download still in its `._____temp` folder is left out.
  Switch: `mlresearch.modelscope_cache_models`.
- **LM Studio**: the downloads folder of LM Studio's settings, else `~/.lmstudio/models` (or the folder
  `~/.lmstudio-home-pointer` names), else the older `~/.cache/lm-studio/models`; `CARLEGID_LMSTUDIO_MODELS` points
  CarlEgid at another one. A model with a partial file (`.part`, `.download`, `.incomplete`, ...) is left out. Its
  GGUF models are listed for the Model Hub; only folders with `config.json` and safetensors (not MLX-quantised) can
  be trained. Switch: `mlresearch.lmstudio_models`.

Each file is counted once in a model's size, even when it has two names (hard or symbolic links).
