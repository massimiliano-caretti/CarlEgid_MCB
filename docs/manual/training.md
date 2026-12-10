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

### Evaluation gate: export only a better model

A finished chat-model run (kind LoRA, vision and full fine-tuning included) has an **Evaluation gate** button. The
base model and the tuned one answer the same held-out prompts (the frozen evaluation set
`data/training/frozen_evaluation/holdout.jsonl`, or the run's `validation.jsonl`; up to 200, 24 by default, a fixed
choice by id), and a third model judges each pair in both orders, as the Model Arena's critic does: a winner only
when both orders agree, otherwise a tie. Both models also run one benchmark of the app's capability evaluation
(`smoke`, `reasoning`, `code` or `security`, graded as `scripts/eval/run_eval.py` grades it). The tuned model can be
served without exporting it: "Serve the run through PyTorch" in the gate dialog adds it to the model list.

The rule is fixed before the run and stored with it:

- **better**: at least 8 decisive pairs, the tuned model wins more and the sign test gives p < 0.05, and the
  benchmark is not worse (McNemar over its cases, as `scripts/training/keep_gate.py` reads it);
- **not better**: worse in the arena or on the benchmark, or no more wins than losses;
- **inconclusive**: fewer than 8 decisive pairs, the benchmark could not run, or ahead without significance.

The verdict, the win rate with its Wilson interval and sign-test p, the benchmark pass rates and their delta, and
every judged sample (the two answers, both votes, the judge's reason) are written to `<run>/eval_gate.json` and shown
in a result card. GGUF / Ollama export and Hub publishing of a gated run are offered only with a "better" verdict;
otherwise the reason is shown and "Export anyway" (or "Publish anyway") goes on after a confirmation. Embedding,
voice and image runs are not gated.

The gate goes through the same GPU queue as the Arena: it waits for a chat turn, stops an answer for it and retries
it after, and restores the models that were loaded before. It starts only when the owner presses Start (after a
confirmation naming its size and an estimated duration), or by itself for the newest finished run when
`mlresearch.training_gate_auto` is on (off by default) and the Training page is open. Settings:
`training_gate_judge_model` (empty: the Arena's critic, else the default model), `training_gate_prompts` (24),
`training_gate_benchmark` (`smoke`). Routes: `GET /api/training/gates`, `GET /api/training/gate/catalog`,
`GET|POST /api/training/runs/{handle}/gate`, `POST /api/training/gate/stop` (owner only).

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
