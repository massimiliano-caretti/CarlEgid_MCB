# Prompt diet: what CarlEgid's coding prompt is made of, and what it can lose for free (2026-12-22)

Goal (owner, top priority): beat OpenHands at coding with the same 9B model and the same 300 s cap. Item 9 of the
study `docs/research/2026-12-22-beat-openhands-study.md`: CarlEgid's coding requests average about 13.7k prompt
tokens per model call, OpenHands' 11.0k. This note measures where the tokens go, cuts what the model already has, and
reports what the cut is worth. The cut sits behind one setting, `agent.prompt_diet`, which is off by default.
Item 7 of the same study is built too, behind `agent.debug_stuck_handoff` (off); see the last section.

No model ran for this note. Everything comes from the recorded files, read by `scripts/bench/prompt_diet.py`.

## Sources and method

- **Data.** The night trial `~/CarlEgid_staging/ca0-new3arm-r1/`. Only the 12 tuning tasks of
  `eval/plans/ca0-rematch.yaml` were read (`--plan ca0-rematch`). The 7 clean tasks were not read.
  - CarlEgid: runs `20261220_021543` and `20261220_041718`, 153 step calls with a measured prompt. The 2 calls cut
    short have no count, so the average here is 13,866, not the forensics' 13,687 over 155.
  - OpenHands: `work/proxy.jsonl` and `proxy_bodies.jsonl`, 158 requests.
- **Requests.** Every request is rebuilt from the trace's diffs (`shared_prefix` plus `messages`, `tools` when they
  changed) and split into sections:
  - system: the system message without its method sections;
  - method: the method sections of the system message (`## Working method`, `## Coding mode`, `## Examples of correct
    tool use`) plus the step notes before the first step (requirements, editing tip, protocol, failing test,
    localization, test-first notes);
  - tool schemas;
  - request: the user's message with the turn's context;
  - history: the model's own messages;
  - tool results;
  - notes: the user-role notes after the first step.
- **Tokens.** There is no tokenizer here. A least-squares fit of each whole prompt (`prompt_eval_count`) on the
  characters of each kind of text, plus a fixed cost per message and per tool call, gives these rates (R² 0.9986):

  | kind | tokens per character |
  |---|---:|
  | prose | 0.253 |
  | tool schemas | 0.279 |
  | tool results | 0.321 |
  | model text | 0.422 |
  | tool-call arguments | 0.227 |
  | per message or tool call | 20.9 tokens |

  Each call's estimate is then scaled to its measured count. OpenHands' requests use the same rates.
- **Prompt reading.** Seconds = 0.07 + new tokens / 1,335, fitted on the clean calls. A clean call has no reload and
  no render break; the render-break rule is `scripts/bench/prefix_reuse.py`'s, from Ollama's qwen3.5 renderer.

## 1. Where the tokens go

`python scripts/bench/prompt_diet.py --carlegid RUN1 RUN2 --openhands WORK --plan ca0-rematch --replay`

The columns:
- "per call" is what every request carries;
- "read per task" counts each token once, when it is first sent (and again at a reload). This is what the backend
  really reads.

| section | CarlEgid per call | OpenHands per call | CarlEgid read per task | OpenHands read per task |
|---|---:|---:|---:|---:|
| system | 1,131 | 3,683 | 1,539 | 4,473 |
| method | 2,314 | (in its system) | 3,108 | (in its system) |
| tool schemas | 3,795 | 3,238 | 5,234 | 3,932 |
| request | 865 | 113 | 1,384 | 135 |
| history | 2,471 | 1,379 | 5,829 | 3,029 |
| tool results | 2,628 | 2,613 | 5,890 | 5,896 |
| notes | 662 | 0 | 1,723 | 0 |
| **total** | **13,866** | **11,026** | **24,706 (18.5 s)** | **17,465 (13.1 s)** |

The gap of 2.8k tokens per call is mostly not waste:

| part of the gap | tokens per call | what it is |
|---|---:|---|
| history | +1,092 | the model's own writing: test files and edits that re-send unchanged lines. `agent.decode_diet` and `agent.acceptance_minimal` already address it. |
| request | +752 | the turn's context: time, project map, environment and Python path. OpenHands' model finds these by exploring, which costs whole steps. |
| notes | +662 | the debugging stages, recitation, step back, test reports and review rounds |
| tool schemas | +557 | the request's extra tools. They are not touched here (`tests/support/schema_tokens_baseline.json`). |
| system + method | −238 | CarlEgid's fixed instructions are already shorter than OpenHands' |

The 5.4 s of prompt reading per task between the arms (18.5 against 13.1) splits the same way: history, request,
notes and the four reloads of the trial. `performance.grow_when_needed` already removes the reloads.

**What the prompt already had.** This was measured on the last request of each task. A line is counted when the
same line (16+ characters) was earlier in the request:
- tool results: 668 tokens per task (re-reads, and edit results that show lines again);
- notes: 384 tokens per task;
- other sections: under 10.

Separately, read_file results of a file that the turn changed later are stale: 469 tokens per call. They stay. They
sit in the cached history, and removing them would rewrite the prefix: every later token would be read again.

## 2. The cuts (`agent.prompt_diet`: off | auto = small models | on)

The rules of every cut:
- a cut is made when a text is first sent, never in a message already sent;
- nothing is truncated;
- no tool schema or description changes.

| cut | where | why it loses nothing | characters (12 tasks) |
|---|---|---|---:|
| The general `## Working method` replaced by `CODING_SANDBOX` | system prompt, coding turns (`prompts.build_orchestrator_prompt`) | `CODING_MODE` says it replaces that method. The sentences it lacks are kept: the sandbox, `install_package`, a denied permission. The answer rules stay. | 845 per call |
| Lines a note quotes from the tool result right above it become `[the same N lines as the run_tests result above]` | notes, at the step boundary (`prompting._flush_notes` -> `prompt_diet.notes`) | The block (3+ lines, 120+ characters) is verbatim in a result of the same step, and that result is the message just before the note. `find_tools`' rewritten result is never a source. | 4,017 |
| The project root dropped from the paths a note names | same | The project's paths are relative to the root (system prompt). A path inside a URL or inside a longer path is left as it is. | 863 |
| The attempts the previous step back listed become one counted line | `AttemptsLog.step_back_note(since_previous=True)` | The previous step back is in the history. The count is exact, by the attempts' turn-wide numbers. After a resume, everything is listed again. | 1,223 |
| pytest's own frames (`_pytest`, `pluggy`) and its warnings summary leave the pre-fetched failure | `failing_test_prefetch.failure_text(quiet=True)` | These are pytest's machinery, not the project's. Every frame of the project and of the libraries stays. The 2,500 characters the note may show then go to the project's frames: on v2/11 the shown part held 3 pytest frames and 13 warning lines, and no frame of the project. | 1,789 |

What was **not** cut, and why:
- **The recitation's requirements and the repeated review and test reports.** They repeat on purpose: they re-surface
  the goal at the end of the context. That is a method question, not waste.
- **Stale and re-read tool results.** Removing them breaks the prefix. A model often re-reads in order to copy
  `old_text` exactly.
- **The memory guide and the few-shot examples.** A user can still ask to remember something in a coding chat. The
  examples are the small model's own help. Removing either one needs an A/B.
- **The extra tools of a coding request** (e.g. `edit_image`, `extend_video`). They are tool-set questions under the
  schema rule.

## 3. Replay and the prefix check

On every recorded request, each message is put through the diet from scratch. The diet is causal: a message depends
only on the messages before it.

| section | tokens per call before | after | cut |
|---|---:|---:|---:|
| system | 1,131 | 1,131 | 0 |
| method | 2,314 | 2,056 | 259 |
| tool schemas | 3,795 | 3,795 | 0 |
| request | 865 | 865 | 0 |
| history | 2,471 | 2,471 | 0 |
| tool results | 2,628 | 2,628 | 0 |
| notes | 662 | 582 | 79 |
| **total** | 13,866 | 13,528 | **338 (2.4%)** |

| task | calls | tokens per call before | after | reading s saved |
|---|---:|---:|---:|---:|
| v2/06 | 15 | 17,106 | 16,891 | 0.33 |
| v2/11 | 15 | 11,561 | 10,651 | 0.87 |
| v2/13 | 14 | 18,278 | 18,049 | 0.36 |
| v2/15 | 9 | 10,519 | 10,305 | 0.18 |
| v2/16 | 10 | 10,780 | 10,564 | 0.17 |
| v2/17 | 17 | 14,916 | 14,601 | 0.32 |
| v2/20 | 10 | 12,985 | 12,744 | 0.20 |
| v2/22 | 13 | 13,422 | 13,210 | 0.17 |
| v2/02 | 19 | 13,471 | 13,103 | 0.41 |
| v2/03 | 16 | 11,969 | 11,620 | 0.38 |
| v2/14 | 12 | 16,711 | 16,393 | 0.84 |
| v2/18 | 3 | 9,072 | 8,857 | 0.16 |
| **per task** | 12.8 | 13,866 | 13,528 | **0.36** |

**Prefix check.** The same before and after:
- requests that extend the previous one byte for byte: 141 of 141 before, 141 of 141 after. Each request is dieted
  from scratch here, so the equality also shows that the diet of a message depends only on the messages before it.
- render breaks (think blocks redrawn by the qwen3.5 renderer): 30 before, 30 after. The diet changes no role and adds
  or removes no message.

In the engine, the notes are dieted once, before the transcript keeps them, so every later request sends them as
they were.

**Estimate.**
- The diet saves 338 prompt tokens per call (2.4%) and **0.36 s of prompt reading per task**: about 4.3 s over the 12
  tasks.
- That is about 7% of the 5.4 s between the arms.
- The rest of the gap is the model's own writing (the decode diet's ground), the turn's context and the deliberate
  method notes.

So the study's ranking stands: item 9 is low. The cut is worth having because it is free and prefix-safe. It also
puts more of the 2,500-character failure budget on the project's frames, and the 9B reads fewer lines that only
repeat. Only a GPU run can say that it does not change behaviour: the pointer lines are new model-visible text.

## 4. The paired plan

`eval/plans/ca0-promptdiet.yaml` is the rematch plus `agent.prompt_diet="auto"`. It has the rematch's CarlEgid arm as
its "off". It is NOT LAUNCHED: 3.2 h of caps, 4.3 h at the very most, and it runs only on the owner's word. It has a
REPRODUCE row, and `tests/tooling/test_bench_honest.py` checks that it equals the rematch except for the one setting.

Success criteria:
- fewer prompt tokens per call;
- no fewer resolved tasks;
- no new false done;
- no more steps per task.

The gain is small, so run it together with another night, never alone.

## 5. Item 7: the stuck decision of a debugging investigation (`agent.debug_stuck_handoff`, off)

**The problem.** A probe (a print-only debug script) is never progress. So three probe steps bring the stuck counter's
"step back: do NOT try a variation", even in the middle of the protocol's own INSTRUMENT stage, which asks for probes.
The witness is v2/03 CALL 11: the model had just seen the two orders get the same id. Item 2, a confirmed
reproduction counted as progress, covers only part of it. OpenHands' stuck detector reacts to repeats only.

**The change.** It is small: `engine/agents/modes/debug_mode/stuck_handoff.py` plus 3 lines in `progress._check_stuck`.
With the setting on, while the protocol is in HYPOTHESES or INSTRUMENT and no fix is in, a step without progress in
which a probe ran, and none was refused, is neutral for the stuck counter.

The repeat-based counters still decide:
- the probe counter's nudge at 2 probes and its cap at 3 (a step with a refused probe counts again);
- the repeated-call note;
- the persistent-error trigger of the attempts log;
- at most 4 neutral steps per turn.

The study's caveat stands: its only witness is a tuning task. It needs its own CarlEgid arm against the rematch's, and
the 7 clean tasks decide (the `on_when` in `eval/off_status.yaml`). It is not in `ca0-promptdiet` so that each plan
changes one setting.

## Files

- `scripts/bench/prompt_diet.py`: the measure, the replay and the prefix check (no model call).
- `engine/coding/assist/prompt_diet.py`: the pure cuts and the loop glue.
- Hooks:
  - `prompts.py`: `CODING_SANDBOX`, `PromptContext.prompt_diet`;
  - `turn_phases/context.py`;
  - `prompting._flush_notes`;
  - `attempts.py`: `attempts_since_note`;
  - `progress.py`;
  - `failing_test_prefetch.py`.
- Registered in:
  - `config/settings.yaml`, `engine/core/settings/agent_coding.py`;
  - `eval/off_status.yaml` ("waiting for its GPU run");
  - `eval/trials/coverage_gpu.yaml`, `scripts/trials/screens_code.py` (judged elsewhere);
  - `docs/OFF_FEATURES.md` and `docs/DEPENDENCY_MAP.md`, regenerated.
- Tests:
  - `tests/unit/coding/assist/test_prompt_diet.py`;
  - `tests/unit/agents/modes/test_stuck_handoff.py`;
  - `tests/tooling/test_prompt_diet_script.py`;
  - `tests/tooling/test_bench_honest.py`.
