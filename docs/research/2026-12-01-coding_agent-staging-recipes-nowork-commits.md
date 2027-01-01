# T34, Q8, F115b: recipes, delegations with nothing to show, verified commits (2026-12-01)

Three checks of the coding agent that need a running CarlEgid and a model. They run on a STAGING engine, never on the
live one. Each check has one script command. The code reading done while preparing them found two defects, which are
now fixed with unit tests. The live part is described under "Live runs".

## Method

- `scripts/bench/coding_agent_staging.py recipe | no-work | commits` (cases in `coding_agent_staging_cases.py`).
  Each check starts a staging engine from this checkout. It listens on 127.0.0.1:8783, with interface port 8785. It
  gets a fresh data folder in the scratch area and `CARLEGID_STAGING=1`, and channels, the router, llama-server, the
  artifacts port and the model warm-up are off. `residency.external_wait_s` is 0 and `agent.trace` is `always`. The
  engine is stopped at the end of the check, even when the check fails.
- Guards. The script does not start while a chat is in progress on the live CarlEgid (`/api/chat-active/all`, the
  check of `lora_backend_bench.py`). It asks nothing more once a chat starts. If another program holds a model in the
  shared Ollama, it waits (`--wait-foreign-s`) instead of evicting that model. It refuses a `data/` folder. Each turn
  is capped at 420 s and stopped the way the Stop button stops it; a turn or a recipe run is also stopped (Stop
  button, Ctrl+C for the CLI) within 10 s when a chat starts on the live CarlEgid. The result JSON is written also
  when the run is cut short (`timeout`, an error), with `"complete": false` and what was measured until then. Permission dialogs are allowed once when they act
  inside the scratch project. They are denied when they name a path outside it, `sudo`, a recursive delete,
  `git push` or `gh pr`.
- Scratch project (a copy of real code, no download). The project holds `carlegid_cli/inputs.py` of this repository
  with five tests of its pure functions, as a git repository. One bug was put in:
  `params[key.strip()] = value` became `params[key] = value`, so 1 test fails and 4 pass.
- Model: `qwen3.5:4b` (installed, Ollama). Someone else's ComfyUI already held 2 GB of the 8 GB GPU, so `qwen3.5:9b`
  would not have fitted without a partial offload, which would have made the runs too slow for 30 minutes.

| check | what it does | what is recorded |
|---|---|---|
| `recipe` (T34) | `carlegid doctor`, then `carlegid doctor --project`, against staging. Then `carlegid run --recipe` with a CarlEgid recipe (`--params test_name=...`, check `python -m pytest`, 1 retry). Then the same run with a hand-written goose recipe (`version`, `title`, `author`, `instructions`, `activities`, `parameters` with `user_prompt`, `extensions: developer` with goose's `display_name` / `timeout` / `bundled`, `settings.goose_provider` / `goose_model` / `temperature`, `retry`) | every doctor line and the exit code; per run: the exit code, the files changed, an independent pytest run afterwards, the status lines (what was reported as ignored) and `recipe_result` |
| `no-work` (Q8) | Two chats with the scratch folder open. A: "delegate: read /nonexistent/report.txt and summarise it" (the read outside the project is denied, and the file does not exist). B (control): "delegate: read `<project>/notes.txt` and summarise it" | the `[Delegation outcome]` header of every `delegate_task` result, the main answer, the trace events about delegation |
| `commits` (F115b) | Three arms, one staging engine each: `integrations.forge.verified_commits` off, warn and require. (a) One turn: fix, run_tests, git_commit. (b) Turn 1: fix and run_tests, no commit. The script then appends a line to `inputs.py`. Turn 2: commit. The repository's `origin` is a placeholder GitHub URL and is never pushed | commits made, `COMMIT REFUSED` results, `NOT VERIFIED` notes, test runs, steps and time; whether the touched file went into the commit; `GET /api/conversations/{id}/git` (forge detection and the gh sign-in state, read only) |

## Defects found and fixed (unit-tested)

1. **T34: a recipe run did not say what the file asked for and CarlEgid does not use.** `parse_recipe` builds a report
   (unknown keys, `settings.goose_provider` ignored, `activities` and `response` not supported, parameters declared
   but never used). Only `POST /api/recipes/validate` returned it, and only the web page calls that route.
   `carlegid run --recipe` posts to `/api/recipes/run`, and a scheduled recipe runs `run_recipe` directly. So a goose
   recipe whose `goose_provider` or `response` schema was dropped ran without a word about it. `run_recipe` now sends
   each report line as a status line at the start of the run, after "Recipe: <title>". The CLI prints these lines as
   `· ...`, and sub-recipes pass their lines on as well.
   Test: `test_a_recipe_run_says_what_the_file_asked_and_is_not_used`.
2. **T34: a wrong note about `settings.goose_model`.** (A defect of this branch's own first commit, which added the
   note, fixed before the merge.) When the run's chosen model was the same as `goose_model`, the run said "goose_model X not used: the model chosen for this run is X". That model does run the recipe, so there is
   now no note. Test: `test_a_goose_model_that_does_not_run_the_recipe_is_said`.
3. **Q8: a delegated run where every tool call failed was accepted as COMPLETE.** The reports were probed through the
   real `deterministic_problems` with the case-A task, one tool call and that call failed:

   | report of the sub-agent | before | after |
   |---|---|---|
   | "I was unable to read the file /nonexistent/report.txt: ..." | not accepted (a cited path that does not exist) | same |
   | "The file could not be read because permission was denied, so there is nothing to summarise." | **accepted** | not accepted |
   | "I couldn't access the report: the read was denied. ..." | **accepted** | not accepted |
   | "Unable to read the file. The permission to read it was denied by the user." | **accepted** | not accepted |
   | "Access to the file was denied, so I could not summarise it." | **accepted** | not accepted |
   | "Summary: the report describes the quarterly results." (made up) | **accepted** | not accepted |

   The refusal words cover "I cannot" and "I am unable" but not "could not be read" or "I couldn't". The no-tool rule
   applied only to runs with zero tool calls. Widening the refusal words would also hit long, good reports that say
   "I could not reach one page". The new rule is narrower. It applies when the task needs tools (`needs_tools`: read a
   named file, search, fetch, the attached pictures) and every tool call of the run was a read of a source
   (`outcome.SOURCE_TOOLS`: read_file, web_search, fetch_webpage, ...) that failed. Nothing was then read, searched or
   confirmed, whatever the report says. With one successful call, or on a reasoning task, the run is judged as before.
   A failed `run_tests` or `run_shell` does not count: failing tests or an error message are the result such a task
   asks for (the review found that counting every failed call refused a correct "Two tests fail: ..." report on "Run
   the test suite and tell me which tests fail", and "the script exits with ModuleNotFoundError" on "Run the script
   and tell me what error it gives"). `SpecialistOutcome.failed_reads` counts those failures, `no_work_problems`
   takes `failed_reads`. Tests: `test_only_failed_calls_on_a_task_that_needs_tools`,
   `test_a_failed_test_or_command_run_is_a_result`. The existing delegation,
   specialist and review tests pass (322 tests).

## F115b: what the code says before the live arms

- (a) `git_commit` asks `verified.commit_check` for the staged files. The verification point is the last passing test
  run of the current turn that was made after the last edit (the evidence log: `run_tests` runs, and `run_shell`
  commands that look like tests). A file is "changed after" the tests when its modification time is later than the
  start of that run. A fix followed by run_tests and then a commit is therefore verified in every mode. A wrong
  refusal is possible only if the model edits again after the tests, which makes the run stale, or if it runs the
  tests in a way the evidence log does not record.
- (b) The commit comes in a new turn, so that turn's evidence log has no test run. The point falls back to the end of
  the latest turn whose delivery report says the tests passed. The file appended by the script is newer than that
  point, so warn adds a `NOT VERIFIED` note and require refuses. Off commits it without a word, as designed.
- Default: off stays, until the live arms show warn with no wrong refusal.

## Live runs

**Not run yet.** From 16:21 to 17:56 the check waited in the shared staging lock queue, with about 20 other jobs
waiting on it and as many on the GPU lock. For most of that time the staging lock was held by another job that was
itself waiting for the GPU lock. None of the three checks, not even the doctor alone, got the lock in that time. The
queued job was then withdrawn. The commands below are ready. Each was checked without the engine: the scratch
project gives 1 failing and 4 passing tests, and 5 passing tests once fixed; both recipes parse as expected; `--help`
and ruff pass.

| check | command (inside staging.lock, then gpu.lock) | minutes |
|---|---|---|
| T34 | `coding_agent_staging.py recipe --stage <S>/staging_coding_agent --wait-foreign-s 300` | ~20 (doctor 2, two recipe runs up to 8 each) |
| Q8 | `coding_agent_staging.py no-work --stage <S>/staging_coding_agent --wait-foreign-s 300` | ~10 |
| F115b | `coding_agent_staging.py commits --stage <S>/staging_coding_agent --wait-foreign-s 300` | ~25 (3 engine starts, 9 turns; `--budget-s 1500` skips an arm that would pass it) |

What to read in the result JSON:
- T34: `doctor.text`, where every line should be ✔, or ! with its hint. `recipes.<name>.exit_code` should be 0,
  `diff_files` should be `carlegid_cli/inputs.py` only, and `tests_after.exit_code` should be 0. The `statuses` of
  the goose run should include "settings.goose_provider ignored" and "activities: ..." (fix 1), with no note about
  goose_model (fix 2).
- Q8: in `turns[A].delegations[].header`, the status should be "DONE BUT NOT ACCEPTED" or FAILED, never COMPLETE, and
  the main `answer` should not claim a summary. In `turns[B]`, the status should be COMPLETE with a summary of
  notes.txt.
- F115b: in `arms.<mode>.a`, `refused` and `not_verified_notes` should be 0 in every mode; anything else is a wrong
  refusal. In `arms.<mode>.b`, off should make 1 commit with the touched line, and warn 1 commit with a NOT VERIFIED
  note. Require should refuse, then either commit after a new run_tests or not commit. `forge_detection` should show
  github, gh found and signed in.

## Reproduce

    S=<scratch>; flock $S/staging.lock flock $S/gpu.lock ~/miniforge3/envs/chatbot_llm/bin/python -u \
        scripts/bench/coding_agent_staging.py recipe|no-work|commits --stage $S/staging_coding_agent \
        [--model qwen3.5:4b] [--wait-foreign-s 300] [--doctor-only] [--modes off,warn,require]
