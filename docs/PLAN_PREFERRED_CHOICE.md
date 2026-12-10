# Plan — CarlEgid as the first choice in every comparison (owner, 2026-12-09)

Origin: an outside comparison put CarlEgid first only as "one local platform, in pilot", and named others first for a
self-hosted coding agent (OpenHands), daily coding assistant (Codex, Claude Code), fine-tuning (Unsloth Studio,
LlamaFactory), team chat over documents (Open WebUI) and an embeddable workflow framework (LangGraph). The owner asked
for the work that makes CarlEgid the preferred choice, in this order, with **point 1 done in the least time possible**.

Honest limit, kept in mind: against Codex / Claude Code CarlEgid cannot win on raw model strength with a local model;
it wins on local + private + "all in one place", and by using those services as engines inside CarlEgid (point 2).

Item IDs are `PC-<point>.<n>`. Each item goes into TODO_LIST.md in the first phase whose prerequisites it meets
(then `python scripts/dev/todo_renumber.py`, never in the middle of another workflow's renumbering).

## Rules for every item (from CLAUDE.md and the owner's standing decisions)

- A new feature is built **off by default**, switched on only after its A/B or live check passes.
- Measure start-up time, memory and the affected tests before and after; never regress.
- Live checks that write go to the **staging copy** (ports 8783-8785, its own data folder), never the real data.
- GPU work only when the GPU is free, one run at a time (gpu.lock before staging.lock), yielding to a chat.
- **At most 2 background agents at once**; the full test shards last.
- Every download (model, dataset, container image) is asked first with its size and licence, unless marked approved.
- One release per coherent block (bump_version.py, CHANGELOG section, `- Action:` lines); never force-push.
- Public quality / speed sentences only as bullets of docs/CLAIMS.md linked to a recorded result.

---

## Point 1 — Proof: measured results in docs/CLAIMS.md (FASTEST PATH)

Goal: replace "in pilot" with numbers. Target wall-clock: **about 24-36 h, one night of GPU**, by reusing what exists,
cutting samples to the smallest pre-registered size that gives an interval, and preparing everything CPU-side while
the GPU runs.

Time-savers, applied to every item below:
- pre-register the plan (eval/plans/) with a **sequential stopping rule**: stop a comparison as soon as the interval of
  the difference excludes 0 or the planned maximum is reached;
- 1 run per task (not ×3) unless the stopping rule asks for more;
- GPU queue ordered shortest first; model kept loaded between runs of the same model;
- all CPU preparation (fixtures, images pulled, question sets, judges' prompts) done before the GPU window.

| ID | Item | GPU time | Notes |
|---|---|---|---|
| PC-1.0 | **Reuse audit**: list eval/results that already satisfy a plan (t55-finetune, embedding_ab, harness_ab...) and write their CLAIMS.md bullets now | 0 | Same-day result, no run |
| PC-1.1 | **Fine-tuning vs Unsloth** on Qwen3-1.7B (clean-room rule: run Unsloth as a black box, copy nothing): same dataset, 200 steps, LoRA r16; tokens/s, peak VRAM, loss at equal step. Plan = eval/plans/t55-finetune.yaml extended | ~30-40 min | Unsloth must already be installed; if not, ask (size, licence) |
| PC-1.2 | **RAG with citations**: eval/plans/l7-documents.yaml on the fixed question set; citation precision / recall, answer correctness by the calibrated judge | ~1 h | Comparison with Open WebUI needs its image (ask: ~4 GB, BSD-3 + branding clause) — run CarlEgid alone first, the comparison after the OK |
| PC-1.3 | **Coding vs OpenHands** = CA-0 reduced: suite v2 × 1 run each, CarlEgid and OpenHands Agent Canvas (pinned version) on qwen3.5:9b, 8 GB profile, sequential stopping | one night (4-6 h typ.) | Already approved 2026-12-01 (image pull included). Pull the image and warm the fixtures before the night |
| PC-1.4 | Write CLAIMS.md bullets (with intervals, failed thresholds listed too) and the README line that quotes them; a public comparison page (artifact) with method and raw results | 0 | Same morning |
| PC-1.5 | (optional, after OK) **SWE-bench Verified subset** (20 tasks) | ~4 h | Needs the dataset and per-task images (tens of GB): ask with sizes |

Order: PC-1.0 (immediately) → prepare PC-1.1/1.2/1.3 in parallel on CPU → GPU: 1.1 → 1.2 → 1.3 overnight → PC-1.4.

---

## Point 2 — Daily coding assistant (vs Codex / Claude Code)

Already present: escalation to a bigger LOCAL model (`escalation`, `outcome_escalation`), remote main models
(`remote_models`, `anthropic`), the GitHub Action (integrations/github-action), the forge bot, worktrees, hooks, skills.

| ID | Item |
|---|---|
| PC-2.1 | **Local → cloud escalation chain**: the escalation list may end in a remote model (Claude / OpenAI with the owner's key). Opt-in; per-project "never leaves this computer" flag that wins over everything; daily cost budget; the chat bar shows when a turn went to the cloud and why. Off by default. A/B on the v2 subset: pass rate and cost vs local only |
| PC-2.2 | **Workflow parity audit** against Claude Code and Codex (worktree per task, background tasks, hooks, skills, sub-agents from files, plan mode, PR review as a comment, resume): a table of present / partial / missing, then build the missing ones one by one |
| PC-2.3 | **GitHub Action ready to use**: one-line usage in the README, a tested example workflow on a throw-away repo (staging), versioned tag; Marketplace listing only with the owner's account (ask) |
| PC-2.4 | Latency of the first token in the editors (VS Code, JetBrains, ACP): measure, then cut (pre-warm on panel open, streaming of the first step) |

---

## Point 3 — Self-hosted coding agent (vs OpenHands)

Already present: bwrap sandbox with Docker / Podman detection, python-client SDK, forge bot (issue → PR), restore points.

| ID | Item |
|---|---|
| PC-3.1 | **One container per session** (Podman / Docker when present, bwrap fallback), image declared by the project (`.devcontainer/devcontainer.json` reused, else `.carlegid/sandbox.yaml`), cached between turns; off by default, A/B: pass rate and turn time vs bwrap |
| PC-3.2 | **Parallel headless sessions**: `carlegid batch` (a list of issues / prompts) → one worktree + container each, a queue sized by the measured RAM / VRAM, one PR each; progress in `carlegid monitor` |
| PC-3.3 | **Remote runtime**: tools run on another machine over SSH (the owner's second PC), the interface stays here; same permission rules |
| PC-3.4 | **SDK 1.0**: semantic versioning, a compatibility test suite that freezes the public API, an examples page (run a task, stream events, approve a step, batch) |
| PC-3.5 | **Agents board** in the web interface: every running session as a card (state, step, diff size, tokens), open / stop / approve from the board |
| PC-3.6 | Re-measure PC-1.3 (subset) with 3.1 on: claim updated only if better |

---

## Point 4 — Team chat over documents (vs Open WebUI)

Already present: accounts, invites, RAG with citations, audit log, scale-out notes (docs/SCALE_OUT.md).

| ID | Item |
|---|---|
| PC-4.1 | **Server install in one command**: Dockerfile + compose (engine, interface, volumes, optional NVIDIA GPU), built and smoke-tested in CI; documented in docs/INSTALL.md |
| PC-4.2 | **SSO**: OpenID Connect login (any provider), accounts created on first login, group claims mapped to roles; LDAP after. Off by default |
| PC-4.3 | **Shared knowledge bases with group permissions**: a collection owned by a group, read / write per group, citations respect permissions (an answer never cites a file the asker cannot open) |
| PC-4.4 | **Admin panel**: users and groups, quotas, allowed models, the audit log viewer, usage per user |
| PC-4.5 | **Document connectors**: SharePoint / OneDrive, Google Drive, Confluence, synced on a schedule; built and tested against local fake servers (the owner has no accounts now); live check ❓ when he has one |
| PC-4.6 | Re-run PC-1.2 with the team setup (2 users, 2 groups) on staging |

---

## Point 5 — Fine-tuning as the main activity (vs Unsloth Studio, LlamaFactory)

| ID | Item |
|---|---|
| PC-5.1 | **Own kernels** (TRK-1, clean-room as approved 2026-11-30): ideas doc → missing techniques written by us one at a time, each kept only if faster or leaner at equal loss on Qwen3-1.7B |
| PC-5.2 | **Multi-GPU / multi-machine training in the Studio**: move the DDP launcher out of the switched-off domain code (engine/domains/science/mlresearch/training/ddp_launch.py) into the training core; FSDP for one machine with several GPUs; tested with 2 CPU processes (gloo) here, live on the owner's second PC ❓ (I214) |
| PC-5.3 | **Evaluation gate after training**: base vs tuned in the Arena plus a chosen benchmark; export / publish offered only when the tuned model is better |
| PC-5.4 | Guided path ("from my data to a model") in the Studio: dataset check → plan → run → gate → export, one page |
| PC-5.5 | Re-run PC-1.1 after 5.1: claim updated only if better |

---

## Point 6 — Embeddable framework (vs LangGraph) — last, as an integration

| ID | Item |
|---|---|
| PC-6.1 | **CarlEgid tools inside LangGraph / LangChain**: through `carlegid mcp-serve` and the MCP adapters; a documented example graph that calls CarlEgid's coding and RAG tools under CarlEgid's permissions (no new engine code) |
| PC-6.2 | ❓ Owner decision, only after points 1-5: a Python graph API over the recipes (state, checkpoints, resume after a crash, human-in-the-loop interrupts). Not started without his yes |

## Point 7 — Agents and orchestration: one project, many agents, many days (owner's analysis, 2026-12-10)

Today: 52 descriptors, the coding team (explorer → implementer → tester → reviewer in isolated worktrees, file
ownership), resumable YAML workflows, `carlegid batch`, the live agents board (PC-3.5). The gap: running ONE project
with several agents, sessions and days from the same view, knowing who does what, on which files, with which budget
and which evidence. No synthetic persons: roles are job names, not characters.

| ID | Item |
|---|---|
| PC-7.1 | **Project coordinator and project board**: a persistent project (goal, tasks with dependencies, assignee role, assigned files, allowed tools, budget, success criterion, status, artefacts, evidence, decisions log) stored in the database and surviving chat close and restart; the coordinator splits a request into tasks on the workflow engine, assigns workers, replans the blocked branch only and resumes from the last good step (completed tasks never redone, side effects never duplicated). `/board` and the web board show the project's tasks (done, running, blocked, waiting) next to the live sessions; the same project and task ids from web, IDE (VS Code, ACP) and CLI. Workers inherit at most the project's permissions; the user can stop a worker, reopen a blocked task and decide whether to apply the integrated patch |
| PC-7.2 | **Structured hand-offs**: every task goes out with goal, snapshot (commit), files, tools, budget, success criterion; every role returns status, diff or artefact, evidence (commands run, test output), blockers. A decision that changes the plan enters the project's log |
| PC-7.3 | **Callable roles** (each also usable alone, from the @ menu, `/agents`, CLI and the coordinator): Planner / architect (read-only, a structured plan the coordinator can execute: module contracts, files, acceptance criteria, order); Bug reproducer (a minimal reproduction and its first result, a regression test before the fix when possible; if it does not reproduce, the missing conditions and the evidence); Patch integrator (checks each worker stayed inside its files, combines the patches in a worktree with deterministic apply / conflict / rollback, runs the checks, explains and asks when ambiguous); Tester and Reviewer promoted from the team, callable alone, their verdict bound to the snapshot they checked; Frontend QA (over run_app_check: browser paths, console errors, accessibility, layout, before / after screenshots); Performance analyst (over telemetry and the benches: GPU wait vs inference vs tools vs tests, same load on two versions, with the uncertainty); Release reviewer (compatibility, migrations, package, notes, rollback, over check_release_notes) |
| PC-7.4 | **Concurrency from the hardware and one shared budget**: one generation at a time on one GPU by default, tests / I/O / CPU overlapped; the batch's RAM and slot rule for every team; a shared budget of time, tokens and attempts per project; small tasks stay with one agent |
| PC-7.5 | **When the team pays off**: a benchmark script comparing one agent, a targeted delegation and the team at the same model, machine and budget (correct patches, false "done", time to the first valid patch, tokens, successful resumes); automatic orchestration only for the kinds of work where it wins. The run is a trial the owner launches |

---

## What needs the owner (ask once, together, with sizes and licences)

1. PC-1.1: Unsloth install, only if not already installed.
2. PC-1.2: the Open WebUI image for the comparison (~4 GB).
3. PC-1.5: the SWE-bench Verified subset (dataset + images, tens of GB).
4. PC-2.3: Marketplace listing with his GitHub account.
5. PC-3.3 / PC-5.2: live runs on his second PC.
6. PC-4.5: a connector account, when he has one.
7. PC-6.2: whether to build the graph API at all.

## Release blocks

1. Point 1 (claims, comparison page) — as soon as PC-1.4 is written.
2. Points 2 + 3.1-3.2 (escalation, parity, containers, batch).
3. Points 3.3-3.6 + 4.1-4.2 (remote runtime, SDK 1.0, board, Docker, SSO).
4. Points 4.3-4.6 + 5 (shared knowledge, admin, connectors, training).
5. Point 6.1.
