"""
Intent Contract of a request (agent.intent_contract): the requirements checklist extended with goal, action class,
constraints, answer format, read-only intent, quoted commands, examples, vague comparatives, and the model's
unknowns / assumptions / success criteria from the same side question.

  detectors.py  deterministic detectors (multilingual, no model call)
  contract.py   the IntentContract data model and its single step note
  builder.py    assembly: detectors + model fields + continuity with the previous turn
  links.py      the user's links read first: one reminder after a web search made before reading them
"""

from engine.agents.intent.builder import build_contract, inherit, previous_contract  # noqa: F401
from engine.agents.intent.contract import IntentContract, note_budget  # noqa: F401
