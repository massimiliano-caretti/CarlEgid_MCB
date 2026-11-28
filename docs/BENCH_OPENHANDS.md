# Comparing CarlEgid with OpenHands on the same tasks

The coding benchmark (`scripts/bench/run_coding_bench.py`) grades any tool's answers with the same hidden checks it
uses for CarlEgid (`--compare-tool`). This is the recipe for OpenHands with the same model, so the comparison
holds at equal conditions.

## 1. Same model, same hardware

Run OpenHands against the local Ollama (the model CarlEgid uses, e.g. `qwen3-coder:30b`), on this computer:

```bash
docker run -it --rm --pull=always \
  -e SANDBOX_RUNTIME_CONTAINER_IMAGE=docker.all-hands.dev/all-hands-ai/runtime:0.30-nikolaik \
  -e LLM_MODEL=ollama/qwen3-coder:30b -e LLM_BASE_URL=http://host.docker.internal:11434 \
  -e LLM_API_KEY=ollama -v /var/run/docker.sock:/var/run/docker.sock \
  -v ~/.openhands:/.openhands --add-host host.docker.internal:host-gateway \
  -p 3000:3000 docker.all-hands.dev/all-hands-ai/openhands:0.30
```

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

## 5. The release gate

`scripts/release/release_gate.sh <label> [baseline] [min-pass-rate]` runs the whole suite three times (variance), compares
it with the previous label and requires the overall pass rate: the three gates of a release in one command.
