"""
Settings of the cloud step of the escalation chain and of the "never leaves this computer" flag (PC-2.1,
engine/agents/strategy/cloud_step). A base class of AgentSettings (agent.py), read as `settings.agent.<name>` like
every other agent setting. Everything here is off by default: with escalation_cloud off nothing is ever sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CloudStepSettings:
    # escalation_cloud: off | on. On, the LAST entry of agent.escalation_models may be a remote model
    # "<model>@<provider>" (the owner's choice, 2026-12-10: OpenRouter, "<model>@openrouter"; claude-...@anthropic or
    # a model of an own endpoint such as gpt-...@openai work too): a coding turn
    # reaches it only after every local step of the chain failed or is stuck. Same approval, card, log and masking as
    # the expert calls; owner's turns only. Off = the chain stays local, as before
    escalation_cloud: str = "off"
    cloud_approval: str = "ask"              # ask = the dialog before the hand-over | auto (a confidential chat asks)
    cloud_max_steps: int = 12                # steps the remote model may take in one turn, then the local model goes on
    # The daily budget of the cloud step, in cloud_currency; 0 = no budget set: the cloud step never runs
    cloud_daily_budget: float = 0.0
    cloud_currency: str = "USD"
    # Prices per million input and output tokens, in cloud_currency: {"<model>@<provider>" or a pattern: [in, out]}.
    # Empty on purpose: no price is ever guessed. A model without a price is never called. With cloud_currency USD
    # the prices of integrations.usage_prices.models count too
    cloud_prices: dict[str, list[float]] = field(default_factory=dict)
    # never_leaves: nothing of any chat leaves this computer (wins over the cloud step, expert calls and their roles,
    # remote models). A project has the same flag (the project dialog, or `never_leaves: true` in CarlEgid.md)
    never_leaves: bool = False
