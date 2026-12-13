# Comparing CarlEgid with OpenHands on the same tasks

The coding benchmark (`scripts/bench/run_coding_bench.py`) grades any tool's answers with the same hidden checks it
uses for CarlEgid (`--compare-tool`). This is the recipe for OpenHands with the same model, so the comparison
holds at equal conditions.

## 1. Same model, same hardware

OpenHands is now *Agent Canvas* (`OpenHands/OpenHands`, v1.46.0, 2026-11-25; the old CLI is unmaintained) plus the
Software Agent SDK (`openhands-sdk` 1.64.1). Pin the version you compare against and write it in the result label.
Run it against the local Ollama with the model CarlEgid uses (`qwen3.5:9b` on the 8 GB reference machine), on this
computer:

```bash
docker run -it --rm -p 8000:8000 -v /var/run/docker.sock:/var/run/docker.sock \
  -v ~/.openhands:/.openhands --add-host host.docker.internal:host-gateway \
  ghcr.io/openhands/agent-canvas:1.46.0          # UI on http://localhost:8000/canvas
```

In its LLM settings: model `openai/qwen3.5:9b`, base URL `http://host.docker.internal:11434/v1`, any API key. Serve
Ollama with the same context length CarlEgid uses (`OLLAMA_CONTEXT_LENGTH`, at least the 22k OpenHands requires).
Leave the critic (Settings > Verification) off: it calls a hosted model, which breaks the equal-conditions round. Use it
only in the separate "best documented configuration" round. A headless run of every task can use the SDK
(`pip install openhands-sdk==1.64.1`), with one conversation per task working on the copied folder.

Keep the GPU free of other work (the benchmark refuses a busy GPU) and use the same effort-equivalent settings:
one attempt per task, no retries, the same time budget per task as `bench/suite_v2/<task>/task.yaml`.

## 2. The tasks

Every v2 task is a folder with the prompt and its fixture files:

```bash
python scripts/bench/run_coding_bench.py --suite v2 --list          # the tasks and their categories
```

For each task, give OpenHands the working copy (`bench/suite_v2/<id>/project`, copied to a scratch folder) and the
prompt of `task.yaml`; let it finish within the task's time budget.

## 3. Collecting the answers

Save what OpenHands left as one folder per task, either the whole working copy or a patch:

```
~/openhands-runs/
  <task id>/            the working copy as OpenHands left it, or
  <task id>.diff        a git diff of its changes
```

(`ext.find_answer` accepts both forms; a JSON/JSONL predictions file with `{"instance_id", "model_patch"}` works for
SWE-bench style suites.)

## 4. Grading at equal conditions

```bash
python scripts/bench/run_coding_bench.py --suite v2 --compare-tool ~/openhands-runs --tool-name openhands --label openhands-1
python scripts/bench/run_coding_bench.py --suite v2 --model qwen3-coder:30b --label carlegid-1 --html data/bench/carlegid-1.html
python scripts/bench/run_coding_bench.py --suite v2 --compare-only --baseline openhands-1 --label carlegid-1
```

The same hidden checks, constraints (protected files, scope), regression detection and the summary per category
and per language apply to both. The CarlEgid rows also carry the quality extras (shell commands, secrets in the
diff, patch validity, rollback check, peak RAM / VRAM) that `--compare-tool` cannot measure for another tool.

## 5. The lean arm (G2.1)

`eval/plans/ca0-lean3.yaml` runs three arms on ca0-trials4's 4 tasks at 240 s each: `carlegid_lean` (the lean
coding mode on for every turn: terminal, editor, finish over CarlEgid's guarded tools), `carlegid` (the full harness,
the mode named off) and `openhands`. The arms are the plan's conditions; the primary interval is lean - full, the
other pairs are described beside it.

```bash
python scripts/bench/coding_vs_openhands.py --plan ca0-lean3 --run RUN --root DIR --key-file KEY
python scripts/bench/run_coding_bench.py --suite v2 --model qwen3.5:9b --coding-lean-mode on --label lean-1   # one arm
```

Written before any run and NOT launched: it needs the GPU for about 52 minutes and the owner's word. The trials'
runner has a reduced version (trial `lean-mode`, "if time remains": the lean arm alone, paired with the full arm of
trial pc8-openhands); it decides `agent.coding_lean_mode` (off until then).

## 6. The release gate

`scripts/release/release_gate.sh <label> [baseline] [min-pass-rate]` runs the whole suite three times (variance), compares
it with the previous label and requires the overall pass rate: the three gates of a release in one command.
