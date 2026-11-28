"""
Model-gap assists: deterministic help that lets a small model code closer to a large one.

Every capability a large model keeps "in its head" is moved outside the model, whatever the model:
  knowledge     -> cards injected next to the edit (api_cards, usage_examples, deprecations)
  simulation    -> real execution of the changed code (probes: edge cases, complexity, old/new differential)
  constraints   -> machine checks (signature_watch, dependency_card, import_constraints, auto_format, scope_check)
  decisions     -> fewer, guided steps (next_step, recap, repetition_guard, escalation, model_profile)
  review        -> the turn's own diff read once before the final answer (self_review)

The glue with the agent loop is loop_hooks.py (one-line hooks in engine/agents/loop/agent_loop.py).
"""
