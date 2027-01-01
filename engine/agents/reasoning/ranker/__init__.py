"""
The learned chooser of the single hint slot (RSN-M3 offline, RSN-M4 on the turn behind reasoning.method_ranker, OFF):
which technical idea, if any, enters the slot: an admissible method card (RSN-2), an admissible subtask experience
(RSN-8) or silence. Training on real data is DEFERRED until RSN-M2's pilot shows that different hints change which
problems the main model solves; until then the code, the contract and a synthetic proof only.

  contract.py     the versioned feature contract: structure features, candidate features, their interactions
  challengers.py  fixed rule (D), best constant kind, nearest successful example, pairwise logistic, small MLP
  training.py     the split by repository and family, the comparisons, each challenger on validation, the winner
  weights.py      the saved winner, versioned and sealed by a digest; load() refuses anything else
  choose.py       the turn's call: the winner's choice, or D on any missing input, mismatch, error or timeout

The training CLI: scripts/eval/reasoning_ranker.py (on RSN-DATA's rows).
"""
