"""
Subtask experience memory (RSN-8, switch reasoning.subtask_memory) and its idle-time distillation (RSN-9, switch
reasoning.idle_distillation): both OFF until the RSN-BENCH A/B. An experience is one abstracted lesson of a subtask
(category, localized intent, principle, prerequisite, counterexample; never a patch, never a hidden-test detail),
written only from CarlEgid's own verified lab runs, retrieved by RSN-1's structure and the subtask's intent, and
offered in the single hint slot when no method card took it.

  entry.py      the entry's schema, its structural signature and the leak guard
  store.py      table subtask_experiences (candidate -> active | retired), as the Workflow Examples' table
  retrieve.py   the deterministic retrieval and the precedence rule of the single hint slot
  sources.py    the verified lab runs that may teach (the lab's runs.jsonl records; never a chat, never held out)
  distill.py    RSN-9: the main model's candidates from those runs, in a strict schema (scripts/eval/reasoning_distill.py)
  promotion.py  RSN-9: a candidate made active only by LAB-2c on held-out development tasks
"""
