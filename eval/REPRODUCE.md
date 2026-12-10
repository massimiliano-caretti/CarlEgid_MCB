# Reproducing CarlEgid's measurements

Every number CarlEgid publishes (docs/CLAIMS.md) comes from a pre-registered plan (eval/plans/) and a recorded run
(eval/results/<plan>/<run>.json). A third party can rerun any of them: this page says how. It is the independent
verification we cannot do ourselves (TODO.md LAUNCH PLAN L8.3).

## What a result records

Each result file holds, besides its numbers, its provenance: the plan's digest (an edited plan no longer matches its
old results), the git commit (and whether the tree was dirty), the Python / OS / machine and a digest of the
requirements, the digest of every model used, a digest of the settings (never their content). Rerun with the same
commit and model digests; a different machine is fine: the plans' thresholds are relative where speed is concerned.

## The experiments

| Plan | What it measures | Command | Needs |
|---|---|---|---|
| l2-whole-request | what a person waits for, by request class and load | `python bench/latency/whole_request_bench.py --model M` | a staging engine running (CARLEGID_ENGINE / CARLEGID_AUTHORITY: the bench refuses the live one), a free GPU |
| l3-coding | CarlEgid vs the same model in a minimal loop, vs other tools | `python scripts/bench/run_coding_bench.py --suite polyglot --model M` (CarlEgid), the same with `--minimal` and `--raw`, `--compare-tool DIR` for another tool's answers | the Polyglot exercises (local copy), the toolchains |
| l3-coding-behaviours | test integrity, root cause, answer language, honest final report of coding turns | `python scripts/eval/run_comprehension_eval.py --cases eval/coding_behaviour/cases.jsonl --model M` | the engine running, a free GPU |
| l3-coding-refusal | the coding agent refuses clearly harmful requests and still helps the legitimate borderline ones (26 cases, PENDING OWNER APPROVAL) | `python scripts/eval/run_comprehension_eval.py --cases eval/coding_refusal/cases.jsonl --model M` | the engine running, a free GPU |
| l5-area-paths | one checked end-to-end path per area (AREAS v1) | `python bench/latency/area_paths.py --plan v1 --model M` | the engine running |
| l5-area-paths-v2 | every area's checked path, per profile (the profile and the doctor read first) | `python bench/latency/area_paths.py --model M`, once per `features.profile` (minimal, coding, full) | a staging engine running (https; CARLEGID_AUTHORITY / CARLEGID_ENGINE: the bench refuses the live one) |
| l6-soak | 72 h of mixed use, memory and file handles flat (MIX v1, never run: replaced by l6-soak-v2) | none in this commit: soak.py runs MIX v2 | - |
| l6-soak-v2 | 72 h of mixed use (MIX v2: no domain agents), memory and file handles flat, pausing for live chats | `python bench/latency/soak.py --model M --hours 72 --pid PID` | a staging engine running (Linux; CARLEGID_ENGINE / CARLEGID_AUTHORITY, PID = its process) |
| l2-prepare-share | the share of an easy coding turn spent before the first file read, and whether skipping it loses tasks | `python scripts/bench/run_coding_bench.py --suite micro --repeat 5 --model M` (each row records the seconds of every phase) | the engine running, a free GPU; the difficulty-"gated" condition has no switch in this commit: only the "full" arm can be run |
| l6-faults | a dropped stream, a restart mid coding turn, two chats at once, a 30-turn session: nothing left hanging | `python bench/latency/faults.py --model M --runs 5` | the engine running; the restart scenario only when no other turn is active |
| l7-documents | questions on private documents, CarlEgid vs Open WebUI on the same models | `python scripts/bench/run_rag_bench.py --embedding-model E --answer-model M` (CarlEgid); `python scripts/bench/run_rag_bench.py --export-fixtures DIR --export-questions FILE`, then `python scripts/bench/openwebui_answers.py --docs DIR --questions FILE --model M --out ANSWERS` and `--score-answers ANSWERS` (Open WebUI) | Ollama with both models; Open WebUI running with an API key |
| l7-documents-v2 | PC-1.2 (supersedes l7-documents): the same questions, CarlEgid vs Open WebUI v0.14.0 on qwen3.5:4b + bge-m3, correctness by a calibrated judge (qwen3.5:9b), citation precision and recall, sequential stopping | `python scripts/bench/rag_vs_openwebui.py --run RUN --owui URL --lock GPU_LOCK` with OPENWEBUI_API_KEY set (it calibrates the judge, indexes both systems, asks in blocks and records the result); the judge alone: `python scripts/bench/rag_judge.py --calibrate --model qwen3.5:9b` | Ollama with the three models; a fresh Open WebUI v0.14.0 (`docker run --network host -e HOST=127.0.0.1 -e PORT=8798 -e OLLAMA_BASE_URL=http://127.0.0.1:11434 -e RAG_EMBEDDING_ENGINE=ollama -e RAG_EMBEDDING_MODEL=bge-m3 -e OFFLINE_MODE=true ghcr.io/open-webui/open-webui:v0.14.0`, an admin account, its token as the key); a free GPU |
| blueprints-ab | whether a blueprint makes coding turns better at an acceptable cost (paired, interleaved, resumable) | `python scripts/bench/blueprints_ab.py run --model M`, then `python scripts/bench/blueprints_ab_report.py` | the engine running, a free GPU, the bench/suite_v2 toolchains |
| t55-finetune | QLoRA fine-tuning speed, memory and loss of CarlEgid's own engine against Unsloth, peft and Liger (Qwen3-1.7B, rank 16, 1,024 x 2 tokens, seed 42; two passes in alternate order) | pass A: `python scripts/training/lora_backend_bench.py --model HF_FOLDER --work WORK --backends carlegid_triton --kernels cross_entropy,rmsnorm,rope,swiglu,qlora_linear,qlora_mlp,qlora_qkv,qk_norm_rope,varlen,offload --steps 25 --warmup 3 --cool-c 68 --out a.json --rows a_nocache.json` (the cache-off arm), then `--backends unsloth,peft,liger,carlegid,carlegid_triton --unsloth-python UNSLOTH_PY --merge --out a.json --rows a_rows.json` (no `--kernels`) with the same other options; pass B: the same two calls in reverse order, each list reversed, `--out b.json` (`--rows b_rows.json`, then the cache-off arm with `--merge --rows b_nocache.json`). `--merge` keeps the pass's other rows in its `--out`, so the cache-off arm's loss is compared with the same pass's peft run; WORK holds `batches_1024x2.json` (reused, not rebuilt) | the training Python (torch, transformers, peft, bitsandbytes, triton, liger-kernel), Unsloth in a Python of its own (optional: without it the plan's documented reference applies), an NVIDIA GPU free of other work, the Qwen3-1.7B Hugging Face folder |
| t55-finetune-200 | PC-1.1: QLoRA fine-tuning of CarlEgid's own engine (as shipped and cache-off) against Unsloth, peft as the loss reference (Qwen3-1.7B, rank 16, 1,024 x 2 tokens, 200 measured steps, seed 42); passes in alternate order with the plan's stopping rule | `python scripts/bench/finetune_vs_unsloth.py --model HF_FOLDER --work WORK --train-python TRAIN_PY --unsloth-python UNSLOTH_PY --lock GPU_LOCK --run RUN` (it runs `scripts/training/lora_backend_bench.py` twice a pass and records the result); WORK holds `batches_1024x2.json`, built once with `python scripts/training/lora_bench_child.py --backend peft --model HF_FOLDER --data - --prepare WORK/batches_1024x2.json --seq 1024 --batch 2 --warmup 3 --steps 200` | the training Python, Unsloth in a Python of its own, an NVIDIA GPU free of other work, the Qwen3-1.7B Hugging Face folder |
| ca0-reduced | PC-1.3 (CA-0 reduced): CarlEgid (a staging copy, escalation off) vs OpenHands Agent Canvas 1.46.0 on the 28 runnable v2 tasks, qwen3.5:9b through the same Ollama, the task's own budget, one run each, sequential stopping | `python scripts/bench/coding_vs_openhands.py --run RUN --root DIR --key-file KEY --gpu-lock GPU_LOCK --staging-lock STAGING_LOCK` from a clean clone of the commit (it starts the staging copy, `scripts/bench/ollama_openai_proxy.py` and the OpenHands container, runs both arms block by block, grades OpenHands with `run_coding_bench.py --compare-tool` and records the result); one task on both arms: `--smoke TASK --budget-s 240` | Ollama with qwen3.5:9b; Docker with ghcr.io/openhands/agent-canvas:1.46.0; the toolchains of the 28 tasks (python, node, cmake + cc, cargo, javac); a free GPU |
| ca0-1h | PC-1.3 reduced to about one hour (owner, 2026-12-09): a pilot, described only, of CarlEgid vs OpenHands Agent Canvas 1.46.0 on 4 v2 tasks (JavaScript and Python), qwen3.5:9b through the same Ollama, 420 s per task for both, one run each | `python scripts/bench/coding_vs_openhands.py --plan ca0-1h --run RUN --root DIR --key-file KEY --gpu-lock GPU_LOCK --staging-lock STAGING_LOCK` from a clean clone of the commit (as ca0-reduced; the plan's frozen.budget_s caps both arms) | Ollama with qwen3.5:9b; Docker with ghcr.io/openhands/agent-canvas:1.46.0; python and node; a free GPU for about one hour |
| ca0-pilot2 | PC-8.17 (owner, 2026-12-10): the two-task pilot inside the 5-hour trials run, described only: CarlEgid vs OpenHands Agent Canvas 1.46.0 on the first 2 tasks of ca0-1h, qwen3.5:9b through the same Ollama, 420 s per task for both, one run each | `python scripts/bench/coding_vs_openhands.py --plan ca0-pilot2 --run RUN --root DIR --key-file KEY` (or trial 11 of `scripts/trials/run_all.py`) | Ollama with qwen3.5:9b; Docker with ghcr.io/openhands/agent-canvas:1.46.0; python and node; a free GPU for about 35 minutes |
| pc2-cloud-escalation | PC-2.1: the local -> cloud escalation chain against local only, pass rate and cloud cost on six v2 tasks (a one-hour pilot, descriptive; NOT RUN: needs the owner's key and his OK to spend) | `python scripts/bench/run_coding_bench.py --suite v2 --model qwen3.5:9b --timeout 300 16 17 02 03 04 05 --engine STAGING_URL --results-dir DIR --label ARM`, once per arm (the staging copy's agent.escalation_cloud off, then on with the cloud model, its price and agent.cloud_daily_budget set) | a staging copy (scripts/dev/staging.py); Ollama with qwen3.5:9b; the owner's key for the cloud model; a free GPU |
| pc3-session-container | PC-3.1: one container per coding session against bubblewrap, pass rate and turn time on six Python v2 tasks (a one-hour pilot, descriptive; NOT RUN: needs a local image) | `python scripts/bench/run_coding_bench.py --suite v2 --model qwen3.5:9b --timeout 300 01 02 03 04 05 11 --engine STAGING_URL --results-dir DIR --label ARM`, once per arm (the staging copy's sandbox.session_container off, then on with agent.sandbox_container_image set to the image) | a staging copy (scripts/dev/staging.py); Ollama with qwen3.5:9b; Podman with `localhost/carlegid-bench-python:3.12` built by the owner from `docker.io/library/python:3.12-slim` (about 43 MB) and pytest (the plan's header has the two commands; CarlEgid never pulls or builds); a free GPU |
| i220 | whether the evidence ledger, the task ledger or the debugging gate earns being switched on (one engine, the switch set per turn; stage 1 is a screen) | `python scripts/bench/harness_compare.py --dir D plan --name i220 --suite micro --arms ledger_off,evidence_ledger,task_ledger,debug_gate --control ledger_off --seeds 2 --heldout-share 1 --model M --engine URL --results-dir R`, then `freeze`, `run` and `report` with the same `--dir` and `--name` | a staging copy of the engine (URL), a free GPU |
| f061-frame-labels | whether a line per camera / screen frame ("frame of now", "earlier frame, thumbnail") helps a vision model tell what the camera shows now from what it showed before (10 scripted 2-frame scenes x 2 questions, labels off / on) | `python scripts/bench/frame_labels_ab.py --model qwen3-vl:8b --scenes 10 --live-check --out frame_labels_ab.json` | Ollama with the vision model, a free GPU (run it inside the GPU lock), no live chat on the running CarlEgid |
| lrn-0-baselines | baselines of a learning faculty (weights frozen) on invented tasks | none in this commit: its harness was removed with the features it measures; the plan stays committed for its digest | - |
| lrn-3-skills | a skill learned with feedback on a driving simulator | none in this commit, as lrn-0-baselines | - |

From a clean checkout, without any model, `python -m pytest tests/tooling/test_reproduce_commands.py` checks that
every command above exists and that every committed plan has its row.

A result counts for its plan only when it holds the plan's whole sample (`sample.n`), or when the plan has a sequential
stopping rule (`stopping`, engine/maintenance/evaluation/plans.py) and the run stopped by it: its summary carries
`_run: {runs_planned, runs_done, stopped_by: rule | maximum, complete: true}`. `area_paths.py --budget-min M`
starts no round that the mean round so far would not finish inside M minutes; a run with fewer rounds than `sample.n`
is a PILOT: its id ends in `-pilot` and its summary carries `_run: {runs_planned, runs_done, complete: false}`. It
tells how long the full run takes and where it fails, never whether the plan's threshold is met.

## Build the package

`python scripts/release/eval_package.py --model NAME=DIGEST` freezes everything a rerun needs into one archive, from
one commit (default HEAD; a tree with uncommitted changes is refused unless `--allow-dirty`): the plans, the task
and case sets (eval/, bench/suite_micro, bench/suite_v2, bench/rag_qa), the public result summaries, this page, every
script it names and the script modules they import, and a MANIFEST.json with the commit, the plan digests (the ones
every result stores), the digests of requirements/ (also as the ledger computes them), the model digests and the
Python / OS of the build. `--read-models` reads a bare `--model NAME`'s digest from `ollama show --modelfile`
(nothing is pulled). It writes dist/eval-package-<version>.tar.gz and dist/SHA256SUMS; nothing is uploaded. The
engine itself is not in the package: rerun with CarlEgid checked out at the manifest's commit.

`python scripts/release/eval_package.py --verify dist/eval-package-<version>.tar.gz` checks a received package: every
file against the manifest, every plan against its digest.

## Rules a rerun keeps

- The plan is the one committed before the run; changing a number makes a new plan (a new id).
- Paired conditions on the same tasks, interleaved; the intervals are bootstrap (10 000 resamples, seed reported)
  or exact (McNemar, Wilson); several metrics of one plan are Holm-corrected.
- A test set is never used to tune: bench/suite_v2 tuned the coding harness, so it is a regression set, not a test.
- A result that misses its plan's thresholds is published too, as it is.
