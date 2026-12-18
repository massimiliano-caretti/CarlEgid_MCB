"""
LAB-1, the evaluation lab (owner 2026-12-18): "the highest number of correct, verified, regression-free solutions per
hour of use of the same language model". Built on SG-4 (engine/agents/replay: replays, pinned cases, the suite, the
comparison by code, the Arena judge), never beside it (docs/LAB.md):

  lab_files.py      the lab's files of one user under <data_dir>/lab/<user>/ (gate runs, A/B verdicts, idle runs,
                    the dismissed offers, the user's own scripted cases)
  scripted.py       scripted cases: an SG-4 case (source + baseline) with the model's replies written down, so the
                    turn runs offline and deterministically through the real ChatRunner; the scripted model
  ledger.py         the conquered capabilities: the scripted cases (deterministic) and the pinned SG-4 cases
                    (model-dependent), and the offers to pin a replay that did better (the user's click, never silent)
  metric.py         verified correct solutions per hour over time (per run and model), regressions
  gate.py           the release gate: the deterministic cases run and compared by code, a lost case blocks, the
                    model-dependent ones are listed "needs a live run"
  ab.py             propose -> A/B -> keep only if better: a switch off and on, the same cases, model and seeds, the
                    verdict (quality never worse on any dimension; cost apart)
  idle.py           unattended idle runs (off by default): the night window, the budget, and the supervisor that stops
                    the run at once when the chat is used

Cost: nothing here is imported by an ordinary turn; the lab's routes and scripts import it.
"""
