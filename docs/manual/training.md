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
