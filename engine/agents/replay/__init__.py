"""
SG-4, "redo the same request and compare" (owner 2026-12-18): a past turn of the user's own chat runs again, identical,
in a NEW chat on the current version with the same model, and the two results are compared side by side; pinned
requests become a personal regression suite (the ground of LAB-1: verified correct solutions per hour).

  turn_source.py       the turn a replay starts from: its request, model, options, the chat's settings, attachments
                       and the original permission outcomes (ReplaySource, serializable: a pinned case keeps one)
  snapshot.py          what a turn showed, compact and comparable: answer, tool calls, files, timings, tokens,
                       problems, visual-check scores and check cards
  permission_policy.py what a permission dialog of a replay gets: "ask" (the person answers) or "same as the original
                       turn" (re-applied, anything new denied); irreversible actions refused unless allowed
  compare.py           the verdict per dimension (better / same / worse / not comparable) with its evidence, by code;
                       the answer's correctness by a model judge only where code cannot decide (marked "model")
  replay_run.py        one replay: the new chat, the turn through ChatRunner.stream_turn (the web chat's own path),
                       the dialogs by the policy, the record, the comparison and its card on the new answer
  records.py           the replay records and the suite's files under <data_dir>/replay/<user>/ (user-owned)
  suite.py             the conquered cases (cases.jsonl), a suite run, its results (results.jsonl), regressions and
                       the headline metric "verified correct solutions per hour" (docs/REPLAY.md: the formats)

Cost: nothing runs unless the user asks for a replay; an ordinary turn never imports this package.
"""
