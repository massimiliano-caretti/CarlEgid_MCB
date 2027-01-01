"""
The cloud step of the escalation chain (PC-2.1, OFF by default: agent.escalation_cloud).

A coding turn that gets stuck climbs the chain agent.escalation_models: a bigger local model first
(engine/coding/assist/escalation.py), then, only when the local steps are done (handed over, declined: none fits,
or none bigger) and the local model is stuck again, the LAST entry when it names a remote model
("<model>@<endpoint>", an endpoint of remote_models or a panel connection with its key in the secret store or its
environment variable; never in the settings file). The rest of the turn runs on that model, then back to the local
model it took over from after agent.cloud_max_steps steps or when today's budget cannot pay for one more call.

Before anything is sent, in this order (each skip says why in the turn, the run record and the log):
  - the owner's turn only, the main turn only (never a sub-agent's, never a user connected from the network);
  - never leaves this computer (engine/security/privacy/never_leaves.py: the global switch agent.never_leaves, the
    project's switch, CarlEgid.md's front matter): wins over everything, the step is skipped and the turn says why;
  - health data with medimaging.remote_calls: refuse is never sent;
  - the model is set up (its endpoint switched on), a price is declared for it (agent.cloud_prices, or the
    Statistics' integrations.usage_prices in USD: prices are never guessed), a daily budget is set
    (agent.cloud_daily_budget > 0) and today's spend (data/cloud_spend.json, ledger.py) is under it;
  - the approval (agent.cloud_approval "ask", the default): the permission dialog shows the model, why, the price,
    today's spend and the masked request; a chat that read health / legal / financial files always asks, with the
    warning, and its personal identifiers are masked.
Every request of the step (outbound.py, the remote backend's watch) is masked like the expert calls' payloads, checked
against the budget first, shown on a card, logged in data/expert_calls.jsonl, and its reported tokens priced and added
to today's spend. The answer shows a badge (the turn statistics' "cloud" part): the model, why, the tokens, the cost.

  config.py    the settings read in one place
  ledger.py    today's spend and the last days (data/cloud_spend.json)
  outbound.py  every request of the step: budget, masking, card, log, cost
  step.py      when it is due, the checks, the approval, the hand-over and the way back
"""
# ruff: noqa: F401

from engine.agents.strategy.cloud_step.step import CloudStep, after_step

__all__ = ["CloudStep", "after_step"]
