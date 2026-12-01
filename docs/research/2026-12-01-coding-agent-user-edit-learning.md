# Learning from the user's own edits: cost of the deterministic part (2026-12-01)

TODO I209, coding review 2026-10-12 B5. Module: `engine/coding/knowledge/user_edit_learning.py`, setting
`agent.learn_from_user_edits` (default `false`).

## What runs, and when

- Setting off (the default): nothing. The two call sites (`turn_phases/prepare.py`, `turn_phases/finalize.py`) check
  the setting before importing the module, so no file is read or written and every prompt is unchanged. The test
  `test_whole_turn_off_stores_nothing` runs two real turns through `/api/chat` and checks that no store file is created
  and that turn 2 gets no note.
- Setting on, end of a coding turn that edited files: the text CarlEgid left in each file and the lines it wrote (a diff
  against the turn's restore point) go to `data/checkpoints/<chat>/user_edits.json` (at most 20 files of 200 KB).
- Setting on, start of the next coding turn: the remembered files are compared with the disk. Rewritten lines give a
  one-line note in this turn. After the turn, one side call on the auxiliary model, run in the background, turns the
  rewrite into a Decisions proposal that is written only after the user confirms it. A change the user undid
  (`reverts.json`) and that the new request names again gives an Incidents proposal, with no model call.

- CarlEgid's own changes are never taken for the user's. A remembered file that CarlEgid changed again in a turn that
  did not remember it (a stopped or failed turn, or the setting off then) is recorded in that turn's restore point, so
  at the next start its differences are followed, not reported. A remembered file changed during a turn without the
  edit tools (a formatter or `sed` run as a command) is followed at the end of that turn. A file CarlEgid edits again
  keeps its earlier lines next to the new ones.

## Method

These are micro-benchmarks of the deterministic part in Python 3.12.14 (chatbot_llm env) on the i7-12700H, with a
temporary folder and no model. Each figure is the median of 5 runs. The scripts were one-off scratch files and are
not kept.

- Typical case: 20 remembered files. Each is a real 591-line engine file with 30 lines inserted by the "agent"
  (621 lines).
- Worst case: one file with every other line rewritten by the user, so the line diff matches very little.

## Numbers

| Case | Before the bound | After |
|---|---|---|
| `remember_written`, 20 files x 621 lines (end of turn) | 30.2 ms | 15.5 ms |
| `observe`, 20 files, none changed (start of turn) | 7.5 ms | 6.3 ms |
| `observe`, 20 files, 3 rewritten | 10.1 ms | 9.2 ms |
| `observe`, 5,500 lines, every other line rewritten | 2,276 ms | 3 ms (one block) |
| `observe`, 600 lines, every other line rewritten (at the bound) | - | 18 ms |
| Store size, 20 files x 621 lines | 724 KiB | 724 KiB |

After the own-change guard (same machine, median of 5): `follow_own_changes` at the end of a turn, 20 unchanged files,
4.3 ms; `observe` with 20 unchanged files and 30 restore points, 5.7 ms; `remember_written` of 20 files CarlEgid had
already written (their earlier lines carried over), 27.2 ms. All of it runs in a worker thread, only with the setting on.

The every-other-line case showed that `difflib.SequenceMatcher` is quadratic on long changed regions. The diff now
sets aside the common start and end of the two texts. Only a changed middle of at most `MAX_DIFF_LINES` (600) lines
gets a line diff; a longer one counts as one replaced block. A property test checks the bounded diff against
difflib: it rebuilds the new text, and it never keeps fewer equal lines than difflib.

## Not measured: the live effect

Two things are still unknown: how often proposals are accepted, and whether the user has to correct the same thing
again in a later turn. Both need a week of live use with the setting on, which is the owner's decision D-e. The
status in `eval/off_status.yaml` is "waiting for its live check".
