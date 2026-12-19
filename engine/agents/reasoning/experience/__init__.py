"""
Subtask experience memory (RSN-8, switch reasoning.subtask_memory) and its idle-time distillation (RSN-9, switch
reasoning.idle_distillation): both OFF until the RSN-BENCH A/B. An experience is one abstracted lesson of a subtask
(category, localized intent, principle, prerequisite, counterexample; never a patch, never a hidden-test detail),
written only from CarlEgid's own verified lab runs, retrieved by RSN-1's structure and the subtask's intent, and
offered in the single hint slot when no method card took it.

  entry.py      the entry's schema, its structural signature and the leak guard
  store.py      table subtask_experiences (candidate -> active | retired), as the Workflow Examples' table
  retrieve.py   the deterministic retrieval and the precedence rule of the single hint slot
"""
