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
