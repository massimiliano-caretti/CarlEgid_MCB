# Coding: the points left after 0805, decided on the recorded runs (2026-12-26)

Source: the 169 recorded CarlEgid runs of the development nights 2026-12-23..25 (qwen3.5:9b, Ollama, 300 s per task, tasks
of bench/suite_v2 that the analyses may read). No model was asked anything for this note: replays and counts only.

## Built

| What | Evidence | State |
|---|---|---|
| Changed classes compared with their version before the turn (`engine/coding/assist/probes/class_probe.py`) | v2/06: 4 recorded refactors changed the constructors' errors or could not be imported any more. Replay on 17 recorded runs and the reference solution: 4 of 4 found, no finding on the reference, on the 11 runs that passed nor on the 2 that failed for the class structure alone; 0.6-2.5 s per run | part of `agent.kept_behaviour_check`, off until its GPU run |
| At most 1.5 s for the request's embedding (`agent.coding_embed_wait_cap`) | 154 turns waited 9.7 s on average before step 1 (median 11.5 s); 26 waited 20 s and went on without it. What it brought: 1-3 extra tools, some useful (`mutation_test`, `python_session`, `try_candidates`), many unrelated (`edit_image`, `extend_video`, `read_feed`). In 59 ordinary turns of an installed copy: median 1.7 s, p90 5.2 s | off until its GPU run |
| argparse texts that raise when the help is printed (`engine/coding/analysis/write_smells.py`) | v2/23: optparse's `%default` kept in 2 of 10 recorded runs, visible tests green. Same verdict as argparse on 13 texts, no finding on 627 real files | on (a certain fact, no model call) |
| Changed Python functions run on close neighbours of the request's and the tests' examples (`agent.near_variant_checks`, `engine/coding/assist/probes/near_variants/`) | visible tests green and hidden test red. Replay on the recorded diffs: it speaks on 16 of 47 that failed, all from two tasks only (v2/11 and v2/16), and on 0 of 49 that passed. Python functions only; the effect on the model's next step is not known | off until its trial |
| A new file cut at the output limit goes on from the part already written (`agent.cut_write_resume`) | 14 answers cut at the output limit in the failure analysis of 2026-12-24; checked with tests, not with a model | off until its trial |
| Programs that keep the processor busy named in the slow-mode note (`engine/llm/residency/cpu_load.py`) | at a load of 30-45 on 20 cores the note gave no reason | on (a sentence of a note) |
| Trials of settings, repeated, and of the ceiling (`scripts/bench/coding_engine_ab.py` without stage 1, `eval/plans/ca0-ceiling.yaml`) | six development tasks were never resolved in 300 s: 02, 03, 07, 11, 13, 14 | plan ready, not run |

## Dropped, with the data

- **Restoring the best earlier state when the time ends.** In 169 runs the end was worse than an earlier state in one or two;
  none of the about 22 runs with a regression had an earlier state that solved the task; restoring the last tested state would
  have undone the untested last edits of up to 7 runs that passed.
- **Low priority for the project's commands.** Measured at a load of 32 on 20 cores, two processes at a time, four rounds:
  2.0-2.8 s at nice 0, 1.9-3.2 s at nice 10. Every command starts its own session, so the scheduler already groups it apart
  (`sched_autogroup_enabled`), and nice only orders the processes inside one group.

## Not repeated here

Points already built and waiting for their own trial: editing by line number (`agent.edit_line_ranges`), the thinking carried
past its budget (`agent.think_budget_carry`), candidate fixes and the second opinion, the impact preview. Measured and not
adopted before: `agent.finish_when_green`, `agent.targeted_checks`.
