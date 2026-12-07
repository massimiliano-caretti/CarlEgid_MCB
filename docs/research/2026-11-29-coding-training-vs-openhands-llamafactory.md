# CarlEgid against OpenHands (coding) and LlamaFactory (training): assessment and plan

Date: 2026-11-29. Checkout: `carlegid-main` at `67d199bdb` plus this work. The earlier proposal
(`2026-11-27-proposta-completamento-CarlEgid.md`) was the starting point; every state below was checked again in the code
and the tests of this checkout. Competitor facts: see §0.

## How to read the states

| Mark | Meaning |
|---|---|
| **code** | the code exists and has unit tests |
| **on** | it runs with the default settings (`config/settings.yaml`, `docs/OFF_FEATURES.md`) |
| **sim** | proven on simulated data or scripted models (tiny models, fake directories, scripted turns) |
| **live** | proven on real hardware, a real model and a real project, with a recorded result |

**The finding that sets the order.** Almost every item of the brief is already **code**, and most of it is **on**. Very
little is **live**. `docs/CLAIMS.md` still records no quality or speed claim: the bench, the harness A/B and the release
gate are built, but none of them has a recorded live run. Until one exists, "better than OpenHands" cannot be stated
anywhere. So the work that unblocks the most is the baseline campaign (A0 below), not more features. It needs the GPU
for hours. During this session the GPU was held by another app (Ollama with `qwen3.5:9b` loaded, 7.0 of 8 GB in use,
the source application running on its own ports), and the owner has not given an OK for such a run. A0 is therefore
prepared to the exact command and waits for that OK.

The work that did not need the GPU, done in this session, is A1 (localization), measured before and after (§3).

## 0. The references (official sources, checked 2026-11-29)

Fetched on 2026-11-29 from the official repositories, PyPI and docs; "unverified" means the official pages did not show it.

**OpenHands**
- **Releases and how it runs.** The repository is now `OpenHands/OpenHands`, repositioned as *Agent Canvas* (v1.46.0,
  2026-11-25). It runs with `npm i -g @openhands/agent-canvas` or the image `ghcr.io/openhands/agent-canvas:1.46.0`. The
  Software Agent SDK `openhands-sdk` (v1.64.1, 2026-11-25) offers Python, TypeScript and REST. The old CLI is "no longer
  actively maintained".
- **Local models.** Ollama, LM Studio, vLLM and SGLang through an OpenAI-compatible endpoint, with the model name
  prefixed `openai/` and a context of at least 22k (`OLLAMA_CONTEXT_LENGTH`).
- **Agent.** CodeActAgent is the default. The condenser is `LLMSummarizingCondenser`. Sub-agents come from the task
  tool (blocking; parallel only through `tool_concurrency_limit`). File-based agents and skills live in
  `.agents/` / `.openhands/`, and the repository instructions in `AGENTS.md`. No plan mode was found (unverified).
- **Critic** (experimental). A *hosted* model scores the trajectory (a 0-1 success probability plus issue categories).
  `IterativeRefinementConfig` re-prompts after finish when the score is under 0.6, for at most 3 iterations. Because it
  is hosted, it cannot take part in a comparison where everything runs locally on the same model: it is reported apart.
- **Runtime.** One Docker container per conversation, stopped after 20 min idle, with the workspace and history kept
  by bind mounts. Git worktrees are a runtime option. Remote, Modal and Kubernetes backends exist. Persistence,
  pause / resume and restart recovery are documented in the SDK.
- **Integrations.**
  - Issue → draft PR on GitHub, GitLab or Bitbucket, from GitHub / GitLab Issues, Jira or Linear. It is triggered by
    a label and polled every 15 min, and CI handling is not described.
  - MCP client (stdio, SSE, SHTTP). OpenHands as an MCP server: unverified.
  - ACP as a client: it runs Claude Code, Codex and Gemini CLI. The IDE path is only the unmaintained CLI's
    `openhands acp`.
- **Benchmarks.** The SDK README shows "SWEBench 77.6", with no model stated. The OpenHands Index snapshot (2026-06-30)
  gives the best open-weight model 75.0 on SWE-bench Verified (GLM-5.1). The harness is `OpenHands/benchmarks`. None of
  these figures is for an 8 GB local model.

**LlamaFactory**
- **Release.** The repository is now `hiyouga/LlamaFactory`, v0.9.5 (2026-05-30). That release added FSDP2 and
  DeepSpeed for DPO/KTO, Ulysses context parallelism, FP8 through Transformer Engine, Ray and a new "v1 trainer".
- **Methods.** Pre-training, SFT, reward modeling, PPO, DPO, KTO, ORPO and SimPO. **No GRPO**: the changelog points to
  the separate EasyR1 project.
- **Adapters.** Full, freeze, LoRA, QLoRA at 2/3/4/5/6/8 bits, DoRA, LoRA+, PiSSA, OFT and QOFT, LongLoRA, rsLoRA,
  LoftQ, LLaMA-Pro and Mixture-of-Depths.
- **Optimizers.** GaLore, BAdam, APOLLO, Adam-mini and Muon.
- **Quantization.** AQLM, AWQ, GPTQ, bitsandbytes, HQQ and EETQ.
- **Acceleration and distributed training.**
  - Acceleration: FlashAttention-2, Unsloth, Liger, KTransformers, NEFTune and `neat_packing`.
  - Distributed: DDP over several nodes, DeepSpeed ZeRO-3, FSDP / FSDP2, FSDP+QLoRA and Ray.
  - Megatron through two paths, `mcore_adapter` (pt / sft / dpo) and Megatron Bridge (pt / sft).
- **Data.** Alpaca, sharegpt and OpenAI messages, described in `dataset_info.json` (columns, tags), plus image, video
  and audio.
- **Export, inference and tooling.**
  - Export: LoRA merge with optional GPTQ, and an Ollama Modelfile. **GGUF export not found** (unverified).
  - Inference: vLLM and SGLang, and batch inference with `scripts/vllm_infer.py`.
  - Tooling: the LlamaBoard WebUI; monitoring with TensorBoard, W&B, MLflow, SwanLab and Trackio; YAML recipes.

**What this means for the comparison**
- **Coding.** OpenHands' published numbers are for frontier or large open models in the cloud, so the comparison that
  matters for the owner is A0's same-model, same-8-GB run. OpenHands' strengths to match are a container per
  conversation with resume, issue → PR from several trackers, and the critic's refinement loop. CarlEgid's
  differences to prove are two:
  - a local proof chain: red→green, regressions, scope, and the hash of the proven tree;
  - local review with file, line and evidence, without a hosted model.
- **Training.** On the 8 GB profile CarlEgid already covers things LlamaFactory does not: GRPO with verifiable rewards,
  and GGUF with imatrix plus the Ollama import, through one interface. LlamaFactory leads in breadth: reward model,
  PPO, SimPO, the optimizers, FSDP / DeepSpeed / Ray / Megatron, and vLLM / SGLang. On 8 GB, only SimPO and some of the
  optimizers are worth matching; the distributed stack only matters for the multi-GPU profile.

## 1. The pre-registered protocol (fixed before any comparison)

These rules apply to every comparison of this plan. They are fixed now, before the comparisons, so a result cannot
move its own bar.

- **Equal conditions (coding).** Same model (`qwen3.5:9b` Q4_K_M through the same Ollama), same RTX 3070 Laptop 8 GB,
  same tasks, same per-task time budget (`task.yaml`), one attempt each, a GPU free of other jobs (the bench refuses a
  busy one). OpenHands runs as Agent Canvas 1.46.0 (or `openhands-sdk` 1.64.1 headless) against the same Ollama with the
  same context length (≥ 22k, the owner's long-context setting), its hosted critic off (`docs/BENCH_OPENHANDS.md`). The
  reference is a light runner: `scripts/bench/minimal_loop.py`, which is the same model with a bare loop. A second
  round uses each product's best documented configuration and is reported separately, never merged with the first.
- **Tasks.** `bench/suite_v2` (32 tasks, 10 categories, 7 languages, hidden tests outside the editable area) is the
  development set. Two held-out sets were never used to tune anything:
  - the private set, built from commit histories by `scripts/bench/localization_bench.py --history` for localization;
  - SWE-bench Verified / Multi-SWE at a pinned revision for the agent, through `bench_external.py`.
- **Outcome measures.**
  - verified success: the hidden checks pass;
  - regressions: the hidden regression tests;
  - out-of-scope edits: the `allowed` globs;
  - false "done" claims: the turn says it finished but the checks fail;
  - manual interventions;
  - p50 and p90 of the time to an acceptable patch, failures included;
  - tokens, peak VRAM and RAM, and energy (from `nvidia-smi` power samples).
- **Adoption.** A change is adopted when:
  - the pass rate is not lower than the baseline's;
  - the paired bootstrap 90% interval of the difference does not exclude a loss greater than 1 task out of 32
    (`scripts/bench/paired_stats.py`);
  - no category loses more than 1 task;
  - no regression is added.

  With 32 tasks one run decides nothing alone: the release gate runs three times (`scripts/release/release_gate.sh`).
- **Claims.** A sentence such as "better than X" goes to `docs/CLAIMS.md` only with its result file, the version of
  X, the protocol and the interval. A result that missed its threshold is listed there too.
- **Training.** Every comparison holds these fixed: the same model, dataset, split (`frozen_holdout.py`), token budget,
  seed and hardware. It reports:
  - quality on the held-out split;
  - wall time, peak VRAM and energy;
  - resume, checked as identical loss after a stop and restart;
  - export, checked as the output reloaded and compared with the in-trainer logits.

  Results on 8 GB, on DDP and on advanced distributed setups are kept apart.

## 2. The items

Columns:
- **State**: verified in this checkout.
- **Decision**: adopt, complete, experiment, defer or drop.
- **P**: priority, where P0 is now and P3 is later.
- **Cost**: maintenance cost.

### A. Coding

| # | Item | State | Decision | P | Approach and dependencies | Acceptance |
|---|---|---|---|---|---|---|
| A0 | Baseline campaign (not in the brief's list; it gates every claim) | bench, OpenHands recipe and release gate are **code**; no **live** run recorded | **adopt, now** | P0 | `run_coding_bench.py --suite v2` × 3 for CarlEgid, the light runner and OpenHands on the same model (`BENCH_OPENHANDS.md`). Needs the GPU free for about 3 × 32 × ≤ 15 min (worst case about 24 h; typical 4-6 h) and the owner's OK for the duration. | Three labelled result files and the CLAIMS.md rows, wins and losses both |
| A1 | Repository understanding: incremental index, LSP, project instructions, symbols, callers, tests | index, LSP, instructions, call graph and spectrum are **code + on**; localization was not measured | **completed in this session** (§3) | P0 | New offline bench (`scripts/bench/localization_bench.py`, no GPU) and four signals in the deterministic ranking: protected files, constant readers, package words, file-name words; the word match also works without the index. Next: run the same bench on a monorepo of the owner's (no OK needed) and on SWE-bench Verified files (download: the owner's OK). | Done: §3, hit@1 and MRR up on the development set and on the held-out set, no task worse; p50 4-8 ms |
| A2 | Short path and deep path | the effort levels, plan mode, `one_plan_per_turn` (off), escalation, review on demand and `coding_lean_tools` (off) are **code** | **experiment** | P1 | Use what exists: an A/B of `agent.coding_lean_tools` + `coding_short_method` (fewer schema tokens on simple tasks) against the default, on the easy v2 tasks; escalation to plan + review only after a failed verification (already in `assist/escalation.py`). Depends on A0. | Easy tasks: p50 time −20% or more at the same pass rate; hard tasks: unchanged |
| A3 | Patch with proofs | red-before / green-after, pre-existing vs introduced and the session report were **code + on**, but no record of WHICH tree the checks ran on: edits after the card (best-of-N, the expert review, the user's own) left no trace | **completed in this session** (§3b) | P0 | `engine/coding/verification/proof.py`: one proof block (commands after the last edit with exit codes, red→green proven / ineffective / unproven, regressions, pre-existing, unchecked) bound to the tree identity (git: HEAD + binary diff + untracked contents, about 60 ms; the content hash without git); built with the verification card, re-checked when the delivery report is attached, kept as the run's part `proof` and served by the run view (`RunView.proof`) | Done: `tests/unit/coding/verification/test_proof_block.py` (identity follows every change git sees, stale after an edit, the delivery report carries the checked state) |
| A4 | Independent review vs OpenHands' critic | reviewer, review panel and coordinator, each finding with a file, a line and evidence: **code + on**. OpenHands' critic is a hosted model that gives a score, not file / line findings | **experiment** | P1 | Measure before changing: seed known defects into the v2 solutions (a forgotten requirement, a regression, an out-of-scope edit; `verification/mutation` already makes mutants) and count recall, false positives and time added. The critic's refinement loop (re-prompt when the score is low, at most 3 rounds) maps onto CarlEgid's fix rounds; compare the two only in the "best documented configuration" round, since the critic is not local. Depends on A0 for the time cost. | Recall ≥ 0.7 on seeded defects, false positives ≤ 1 per 10 clean diffs, ≤ +15% turn time |
| A5 | Patch control | per-hunk accept, conflict with the user's edits ("nothing is written"), restore points, Undo and the checkpoint log after a restart: **code + on** | **verify live** | P2 | A live check script through the API: edit, the user edits the same file, accept a hunk, restart the engine, undo, then re-run the tests on the accepted state. No GPU (scripted model). | The script passes; the tests are re-run on the accepted tree, not on the proposal |
| A6 | Reproducible workspaces | a worktree per chat (kept across restarts, merge or discard on confirmation), Bubblewrap plus seccomp (on), Podman/Docker (auto), SSH remote hosts: **code**; a persistent container per session is not built | **defer the container** | P2 | Bubblewrap + worktree cover isolation on Linux today. A persistent per-session container only pays where Bubblewrap cannot run (macOS, Windows): build it after the owner's test on those machines (item 53 / I218). | Open: the same v2 run inside the container gives the same pass rate |
| A7 | Parallel agents | Arena (separate worktrees, same tests), `best_of_n` (off), `tree_search` (off), and evaluation per agent: **code** | **experiment** | P2 | A/B `best_of_n=auto` (2 attempts, shared budget `best_of_n_max_s`) on the v2 tasks the single agent failed in A0. On 8 GB the two attempts run one after the other (one resident model), so the cost is time, not VRAM. Depends on A0. | Adopt when the failed tasks gain ≥ 3/32 for ≤ 1.6× time, with no new regressions |
| A8 | Verifiable frontend coding | the app check (start, browser, screenshot, findings) and artifacts as a review surface: **code** | **complete** | P2 | Connect the app check's before/after screenshots to the diff card of a frontend turn; add one browser behaviour test per frontend v2 task. Depends on a v2 frontend task, to be written (none of the 32 is visual). | A new v2 frontend task passes with its screenshot pair and behaviour test in the proof block |
| A9 | GitHub, GitLab and CI | the forge bot (issue or comment to a draft PR, review on open, CI retry) is **code**, off; the GitHub Action is **code** | **verify live** | P2 | Needs a repository and token of the owner's (part 2.4). The loop is built; the check is a live issue → draft PR → failed CI → fix → green on a test repository. | One full live loop recorded, with the token's scopes listed |
| A10 | Web, IDE, CLI and SDK | `/v1` compatible APIs, MCP server (stdio + HTTP), ACP, VS Code and JetBrains, CLI `carlegid run` / `ask`, Python SDK: **code**; one result structure (`TaskRun`) is shared | **verify live** | P2 | The same task from the CLI, the SDK, ACP (Zed) and MCP (Claude Code), comparing the structured results (diff, checks, state, blocking reason, job id, resume). Zed and JetBrains need the owner's installs. | The four results are field-for-field equal on one v2 task |
| A11 | Coding performance | turn telemetry, prefix memory, prompt re-reads, waste report, and the llama.cpp bridge: **code**; per-turn CPU 20-40 ms measured (2026-11-28) | **experiment** | P1 | Profile one v2 task end to end (`scripts/bench/profile_runs.py`): load, prefill, generation, tools, checks. The CPU side is already small; the prefill re-reads (`prefix_breaks.py`) and Ollama vs llama-server on the same GGUF are where time can be won. Native code only where the profile shows a recoverable cost. Depends on A0. | The whole task p50 −15% at the same pass rate; or "no recoverable cost found", recorded |

### B. Training

| # | Item | State | Decision | P | Approach and dependencies | Acceptance |
|---|---|---|---|---|---|---|
| B12 | Real compatibility | the matrix (`compat_matrix.py`, `compat_facts.py`) by family, mode, method and backend: **code**; 8 GB QLoRA live for Qwen3-1.7B (2026-11-25) | **complete** | P1 | Add one column per row: detected, trained, resumed, exported, inference verified. Fill it with short runs (≤ 20 steps) on the installed models. GPU minutes, not hours, but still the owner's OK while the GPU is shared. | Every "supported" cell has a dated run behind it; untested cells say "untested" |
| B13 | Methods and precisions | SFT, CPT, DPO, ORPO, KTO, GRPO, full fine-tuning, vision, image LoRA; LoRA, DoRA, rsLoRA, LoftQ; Liger; Unsloth and our Triton kernels: **code + sim**; only the QLoRA backends are **live** | **test first, then fill gaps** | P1 | First run each existing method once on 8 GB (B12). Missing compared with LlamaFactory: reward model, PPO, SimPO. SimPO is a small change to the DPO loss (no reference model: less VRAM, useful on 8 GB), so **adopt SimPO**. **Defer** reward model and PPO: they need two or three models resident, too much for 8 GB on the target sizes, and GRPO with verifiable rewards covers the coding use. | SimPO: on the same pairs, the held-out preference accuracy ≥ DPO's at ≤ DPO's peak VRAM |
| B14 | Datasets and recipes | import of alpaca, sharegpt, messages and documents; frozen held-out; recipes: **code** | **dataset part completed in this session** (§3b); YAML recipes **code** (2026-12-07, §3d) | P2 | `dataset_import/llamafactory.py`: a `dataset_info.json` entry (alpaca with its columns and history, sharegpt with its tags and system column, the OpenAI layout) imported by the same importer (`import_dataset.py --dataset-info DIR --dataset NAME`; without `--dataset` the names are listed with what cannot be imported). Refused by name: remote sources (nothing is downloaded), ranking, KTO labels, images, tools, a file outside the folder. Since 2026-12-07 the YAML recipe is a training config (`train_lora.py --recipe`, §3d) and the held-out sets are excluded by content hash | Done for datasets: `test_dataset_import_llamafactory.py`; the import key of every earlier import unchanged. Recipes: `test_lora_recipe_yaml.py`; left: one real recipe of the LlamaFactory repository on a real run |
| B15 | More GPUs and nodes | DDP on one host (`lora_ddp.py`, `ddp_launch.py`) is **sim** (2 processes on one GPU); FSDP, DeepSpeed, Ray, multi-node and Megatron are not built | **verify DDP; defer the rest** | P3 | DDP needs a 2-GPU machine (the owner's, part 2.4). FSDP is the next step only for a model whose weights plus optimizer state do not fit one card; no target model of the owner's is in that case yet. Ray, multi-node and Megatron: no concrete load. | DDP on 2 GPUs: the same loss curve as 1 GPU within noise, about 1.8× tokens/s, stop and resume |
| B16 | Comparable experiments | live charts, run history, hyperparameter search, the backend's reason (`lora_backends.py`): **code** | **complete** | P2 | A "compare runs" view: data hash, seed, parameters, peak VRAM, tokens/s, time, energy, held-out quality; "repeat with one change" clones a run's manifest with one field edited. | Two runs differing in one parameter show only that difference in the comparison |
| B17 | Export, inference and batch evaluation | merge, GGUF with imatrix, Ollama import, reload check (`lora_export.py`, `lora_merge.py`, `lora_imatrix*.py`): **code**; vLLM and SGLang are absent | **verify the chain; defer vLLM / SGLang** | P1 | One chain per family on 8 GB: checkpoint → adapter → merged → GGUF → Ollama → same answer on 20 prompts (tokenizer, template, tool calling, vision projector where present). vLLM or SGLang only for the multi-GPU profile. | Logit agreement within the quantization's tolerance; tool calls parse; the vision projector loads |
| B18 | Performance and living with the chat | packing, recompute, the memory planner, pause and resume, the chat's latency budget: **code** | **experiment** | P2 | Measure dataset → usable model end to end, and the chat's p90 latency while training runs (the chat model and the trainer on one 8 GB card). Work on packing and data reuse before new kernels. | Chat p90 during training stated and kept under the owner's limit; end-to-end time recorded |
| B19 | Training that improves coding | trajectory export and filters, approved corrections only, frozen held-out: **code** | **after A0** | P3 | The base model vs the adapter on held-out projects; adopt only if v2 plus SWE-bench Verified rise with no regression; keep the procedure to roll back to the base. | The adapter's pass rate beats the base's beyond the interval; one-step rollback tested |

### C. Product quality

| # | Item | State | Decision | P | Approach | Acceptance |
|---|---|---|---|---|---|---|
| C20 | Documents and artifacts | sources → artifact, citations, targeted revision, Office export, portable sources: **code + on** (`docs/ARTIFACTS.md`) | **verify** | P2 | A test that a targeted edit leaves every unrelated byte identical: the diff is confined to the asked range. Then an Office round trip (docx and pptx) re-read. | Unrelated parts byte-identical; the round trip loses no text or style that is listed |
| C21 | Install, update and recovery | `carlegid update` (fast-forward only), backup manifest, restore, migrations v33 with a ratchet: **code** | **verify live** | P2 | A clean-machine install (the owner's other machine, part 2.4), an update over existing data, and a restore: chats, artifacts, settings and checkpoints back. Measure the time to the first useful answer. | All four come back; the time is recorded |
| C22 | Daily reliability | suite of 22,768 tests (5 failures, 4 fixed in `67d199bdb`, 1 golden failing since the start) | **keep** | P1 | Every change of this plan runs the full suite and the start-up and memory measurement; chat, RAG, automations and media keep their flows. | No new failure; start-up and RSS not worse |

**Order.**
1. A1, done now.
2. A0, waiting for the OK.
3. Then A3, A2, A4, A11, A7 and B12/B13, in that order.

A3 comes first after A0 because it makes every later result verifiable by the user. A2, A4 and A11 are measurements of
what already exists. B12/B13 can run while A0 waits, on short GPU runs.

**Deferred, and why:**
- the persistent container: Bubblewrap works on the reference machine;
- FSDP, DeepSpeed, Ray and Megatron: no load needs them;
- vLLM and SGLang: no multi-GPU target yet;
- PPO and the reward model: they do not fit 8 GB at the target sizes;
- the frontend task set: none yet.

## 3. Done in this session: A1, localization measured and improved

**What was measured.** A coding turn runs a localization step first. It does a deterministic ranking of the project's
files, then (with a model) symbol and line picks, and the agent starts from that note. Its ranking had never been
measured. The new `scripts/bench/localization_bench.py` takes every task of a set and compares the ranked files with
the files the reference solution really changes, using the same `localize()` the turn calls. It needs no model and no
GPU. It runs each task in two variants:
- **named**: the prompt as written;
- **blind**: every file path removed from the prompt.

And in two project states:
- **scan**: no repository index yet, the first turn on a new project;
- **index**: after the index is built.

It reports four scores: whether the first file is a gold file (hit@1), whether one of the first three is (hit@3),
whether all gold files are in the top 5 (all@5), and the MRR. `--baseline-ranking` runs the previous ranking module
in the same process.

**What was wrong**, seen in the failing tasks of the development set:
1. **A file named in a "do not change X" sentence ranked first.**
   - v2/22: "Non modificare notesapi/storage.py" put storage.py first.
   - v2/24: "Non cambiare pricing_svc/settings.py" did the same for settings.py.

   The note sent the model to the one file it must not edit.
2. **A named constant led to its definition, not to its readers.** "PRICE_CACHE_TTL_MINUTES is not honoured": the bug
   is in the code that reads it.
3. **Plain words found nothing on a first turn.**
   - Without the index, words of the request ("the warehouse package", "parseDate" for `parse_date`) matched nothing.
   - The ranking was empty for 12 of 30 blind prompts.

**What changed** (`engine/coding/analysis/localization/ranking.py`; deterministic, no model, no new dependency):
- **Protected files.** Files a sentence says not to change keep a fifth of their score, with the reason "the request
  says not to change it". They stay in the note as context, never as the place to edit. The detection reuses the
  requirements extractor (`protected_files` per sentence).
- **Constant readers.** The code files using an UPPER_SNAKE name of the request are found, and a file that only
  defines the name is skipped. The search is git grep over the tracked files, or a bounded read without git, and it
  is complete or nothing: a search cut short adds no signal, because a partial list points at the wrong files.
- **Package words.** A folder named as a word of the request ("pacchetto warehouse") spreads a small weight over its
  code files. Generic names (src, lib, app…) and folders of more than 40 files are ignored.
- **File-name words.** A file whose name is made of two or more words of the request ("ldap client" →
  `ldap_client.py`). One word is not enough, so "report" does not pick `report.py`.
- **Word matches without the index.** Without the index, the request's words match definitions by normalized name, as
  the index's own word match does (the same weight, 8 × 0.8 × 0.5 = 3.2). This includes camelCase against snake_case.
- **One pass over the paths.** The path facts are computed once per project and kept: the first version re-parsed
  2,500 paths per signal, 0.5 s on CarlEgid itself.

**Results.**

hit@1 / hit@3 / all@5 / MRR, before → after, 30 tasks of `bench/suite_v2` (the development set):

| state, prompt | before | after |
|---|---|---|
| scan, named | 0.700 / 0.767 / 0.633 / 0.733 | **0.867 / 0.967 / 0.933 / 0.923** |
| scan, blind | 0.500 / 0.533 / 0.367 / 0.517 | **0.733 / 0.900 / 0.800 / 0.823** |
| index, named | 0.800 / 0.933 / 0.867 / 0.866 | **0.867 / 0.967 / 0.933 / 0.923** |
| index, blind | 0.733 / 0.900 / 0.800 / 0.810 | **0.767 / 0.933 / 0.900 / 0.851** |

One task got worse, in one condition only: v2/22 blind, rank 1 → 2. The blind variant removes the file name from
"Non modificare notesapi/storage.py", so the protection cannot apply there. No other task got worse in any condition.
The localization's own time is 3-6 ms p50, 32 ms at most (before: 1-4 ms, 7 ms).

Held-out set, never looked at while tuning. `--history` builds it from 56 real commits of five of the owner's
repositories (Tabulae 20, JurnaLine 19, GARMAPP 7, LAPPATO 6, Margo 4). For each commit:
- the request is the commit message;
- the gold files are the 1-5 existing non-test code files the commit changes;
- the project is the parent commit, read with `git archive`, so the repositories were not touched.

This set is much harder than v2: commit messages often describe the result, not the place.

| state, prompt | before | after | tasks better / worse (by reciprocal rank) |
|---|---|---|---|
| scan, named | 0.107 / 0.143 / 0.054 / 0.125 | **0.250 / 0.393 / 0.089 / 0.352** | 26 / 0 |
| scan, blind | 0.107 / 0.125 / 0.018 / 0.116 | **0.232 / 0.375 / 0.054 / 0.337** | |
| index, named | 0.196 / 0.357 / 0.089 / 0.305 | **0.214 / 0.411 / 0.089 / 0.330** | 4 / 1 |
| index, blind | 0.196 / 0.357 / 0.054 / 0.302 | **0.214 / 0.411 / 0.054 / 0.324** | |

On a first turn, the place to start is now found as often as the index found it before: scan MRR 0.352 against the
earlier index MRR 0.305. With the index the gain is small: +0.025 MRR, which is 4 better and 1 worse out of 56, within
the noise of this size.

The one loss is Tabulae@3c596033, rank 5 → 6. The request names a constant the commit itself introduces, so it has no
readers yet, and "HTTP engine" matched `http_engine.js` by its file name. Time on these projects: about 30 ms p50 and
115 ms at most in scan, 40 ms p50 with the index (before: 2 ms and 36 ms).

Large repository (CarlEgid itself, 2,500 scanned files, no index):
- a request with no constant: 15 → 13 ms;
- a request naming a constant: 15 → 120 ms (git grep over about 6,000 tracked files);
- compared with a model turn, these costs are negligible.

**Limits.**
- 30 tasks are a small set: one task is 3.3 points.
- The v2 prompts often name the file, which is why both blind and the held-out set are reported.
- The localization is one input of the agent: a better ranking is not yet proven to raise the bench pass rate. That
  proof is A0 plus an A/B of this change against `--baseline-ranking`, on GPU.
- Prompts that only use words of another language than the code (v2/01 blind: "fatture", "IVA") still find nothing
  without a model. The model's symbol step is what covers them, and it is not measured here.

**Not changed, measured:** the localization does not run on 6 of 30 v2 prompts: renames, the module split, migrations
and performance work. It would place them perfectly (6/6 hit@1 with the index), but switching it on adds a model side
question to those turns. That is an A/B for A0, not a change made blind.

## 3b. Done in this session: A3 and B14 (datasets)

**A3, the proof bound to the tree.** The card of a coding turn already held the evidence. What it lacked was the
identity of the tree it was proven on, so a check that ran before a later edit looked just as valid as one after it.
- **Proof block.** `proof.build` gathers the existing evidence, with no new test run. It adds the tree identity:
  - in a git work tree: SHA-1 of HEAD, `git diff --binary --no-ext-diff --no-textconv HEAD`, and the untracked
    files' contents;
  - without git: the content hash;
  - "" when neither can be told.
- **Cost.** About 60 ms on CarlEgid itself (8,241 files), against 0.8 s for the content walk. That is why git is
  used.
- **Staleness.** The delivery report is attached after best-of-N and the expert review. There `proof.check` hashes
  the tree again and says current, stale or unknown, and the report shows it: "The files changed after the checks:
  run the tests again before accepting".
- **Clients.** The proof is the run's part `proof`, served by `/api/runs/...` as `RunView.proof`, so the same data
  reaches the web page, the CLI and the SDK. The interface strings are in all ten languages.

**B14, LlamaFactory datasets.** The importer took alpaca and sharegpt only with their default keys. It now also
takes:
- sharegpt turns with other keys and speaker names, plus a system column;
- alpaca's `history` column (earlier [instruction, answer] pairs);
- a `dataset_info.json` entry, read by `llamafactory.read_entry`.

`ImportOptions.tags` stays out of the cache key when empty, so every earlier import keeps its key.

## 3c. Added 2026-12-01: A4 offline harness

The seeded-defect harness for A4 is built and checked with scripted reviewers. Method and numbers are in
`2026-12-01-eval-judges-review-seeded-defects.md`. The run with the real model is still a GPU step.

## 3d. Added 2026-12-07: B14, LlamaFactory's YAML recipes

`python scripts/training/train_lora.py --recipe FILE.yaml [--train]` reads a LlamaFactory training recipe (the keys
of its `examples/train_lora/*.yaml`) as CarlEgid's own configuration. It is a clean-room reading of the documented
keys with PyYAML: nothing of LlamaFactory is imported or run. The code is `scripts/training/lora_recipe_yaml.py`
(the keys) and `scripts/training/lora_recipe_data.py` (the data and the held-out sets).
- **What maps.** `model_name_or_path` (a local folder; a hub name is never downloaded), `stage: sft`,
  `finetuning_type` lora or full, `quantization_bit` 4 / 8 (bitsandbytes: nf4_dq, fp4_dq, int8), `lora_rank`,
  `lora_alpha`, `lora_dropout`, `lora_target` (`all` = all-linear), `use_dora`, `use_rslora`, `dataset` +
  `dataset_dir` (through the `dataset_info.json` import above), `max_samples`, `val_size`, `seed`, `template`,
  `cutoff_len` (`--max-seq`), `learning_rate`, `lr_scheduler_type`, `warmup_ratio`, `weight_decay`,
  `max_grad_norm`, `optim`, `gradient_accumulation_steps`, `num_train_epochs` (rounded up to whole epochs),
  `max_steps` (the whole epochs that cover it), `per_device_train_batch_size` (when it fits, else the accumulation
  keeps the examples per step), `bf16` / `fp16`, `report_to` (TensorBoard, W&B offline) and `output_dir` (one
  folder name under CarlEgid's runs, never anywhere else).
- **Refused by name.** `stage` pt, dpo, kto, ppo and rm, each with CarlEgid's own objective when it has one (cpt,
  dpo / orpo / simpo, kto, grpo); `finetuning_type: freeze` (full_finetune + layers is CarlEgid's); other
  quantisation methods; `dataset_dir: ONLINE`.
- **Not used.** Every other key is listed in the plan as "recipe: not used", with the reason. Nothing is dropped
  silently.
- **The command line wins.** A flag given explicitly wins over the recipe; `--hyper` wins key by key. The plan
  names what the command line overrode.
- **Held-out sets.** A row is excluded, and counted by reason, when its content hash matches:
  - the frozen evaluation set (`export_trajectories.example_digest`);
  - a coding-bench task's prompt (`BenchIndex`: prompt hash, contained prompt, task id);
  - a file of a bench task's `repo/` or `hidden/` folder (sha256 of the normalised text, matched against each
    message and each fenced code block).
  The rows kept go to `<datasets>/recipe-<name>-<version>/`, with its own `sample.md` to read before `--train`.
- **Run manifest.** `plan.json` gains a `recipe` part with:
  - provenance: the recipe's path and sha256; each dataset's files with their sha256; the `dataset_info.json` entry
    and its sha256; the import folder and key;
  - split: `val_size`, seed and the counts, per dataset too;
  - template: the recipe's name, and the fact that CarlEgid renders with the base model's own chat template;
  - transforms: the import (formatting, mapping, tags, rows), the held-out exclusion, the chat template, the
    truncation (`cutoff_len`, the rows over it, the run's sequence length);
  - what was mapped, not used and overridden, and the values the run trains with.

## 4. What the owner is asked

1. **The OK for A0:**
   - the GPU free for the coding campaign, CarlEgid, the light runner and OpenHands × 3, about 4-6 h typical and 24 h
     at worst;
   - stopping the other application's model while it runs;
   - pulling the official OpenHands image (several GB).
2. **The OK for short training runs for B12/B13:** about 20 steps each, minutes per method, on the installed models.
3. **For the live checks of A9, A10, B15 and C21:** a test repository and token (A9), the Zed / JetBrains installs
   (A10), a 2-GPU machine (B15) and a clean machine (C21).
4. **SWE-bench Verified** as the public held-out set: a download of a few hundred MB plus the per-task Docker images,
   only on his OK.
