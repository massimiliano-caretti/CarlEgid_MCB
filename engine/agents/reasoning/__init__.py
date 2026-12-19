"""
The reasoning layer (TODO_LIST 1.0b, the owner 2026-12-19): smarter with the same model, on hard turns only, folded
into the existing intent call (no extra model call, no GPU, nothing at start-up). Every switch (reasoning.*) is OFF
until the RSN-BENCH A/B (scripts/eval/reasoning_bench.py) shows a gain at equal tokens and time; off, and on every
simple turn, the prompts are byte for byte as before. The system never edits its own rules.

  representation.py  RSN-1: the problem's structure from the intent side question, schema-checked
  methods/           RSN-2: the method library (versioned cards) and the deterministic structural matcher
  slot.py            the single hint slot of the Intent note and its precedence rule (every source below shares it)
  exposure.py        what the layer did on a turn (RSN-M1's counters and failure kinds; RSN-M3's inputs)
  counters.py        RSN-M1: activation and bypass, the hint kept in the prompt, the decision changed, the failure kinds
  simulation.py      RSN-3: an admissible card's solver run in the sandbox on the problem's numbers, and its "what if"
  rules.py           RSN-4: a rule from the request's input -> output examples (DSL enumerator + the model's candidates)
  backward.py        RSN-5: the precondition graph from the goal back to what exists, in the project planner's format
  causal.py          RSN-6: cause / effect / mechanism hypotheses in Investigations and the one most informative question
  edge_probes.py     RSN-7: the structure's edge cases added to the coding turn's runtime probes
  assistant.py       RSN-10: the client of a small CPU model's schema-checked hint or abstain (an experiment arm)
  experience/        RSN-8: subtask experiences (store, retrieval); RSN-9: their idle distillation and promotion
  learning_data.py   RSN-DATA: the versioned learning rows from lab and pilot runs, with the held-out guard
  ranker/            RSN-M3: the learned chooser of the slot (offline training, its contract and saved weights)
  turn.py            the loop's one entry point after the Intent Contract is built
"""
