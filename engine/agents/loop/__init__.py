"""
Building blocks of the agentic loop (engine/agents/loop/agent_loop.py).

AgentLoop keeps the main loop (run, _run_steps) and the state of the turn (__init__); the rest lives here as mixin
classes it inherits from, one per concern. The mixins have no state of their own: every attribute they read is set
in AgentLoop.__init__.
  - common.py: constants, notes, module helpers, AgentConfig and ModelTurn (re-exported by agent_loop.py)
  - prompting.py: messages and options of a step, side questions, initial analysis, requirements, step notes
  - thinking.py: adaptive thinking decisions per step
  - progress.py: progress check, strategy reset, lessons, code changes, project hooks and verification gate
  - recall.py: virtual context (automatic recall, recall_context tool)
  - model_call.py: the model call (streaming) and its recoveries, escalation to a bigger model
  - robustness.py: turn trace, context-full warning, truncated calls, mid-turn compaction, slow first token
  - tools.py: tool execution (sequential / parallel), permissions, bookkeeping of every call
  - recitation.py: goal + plan + attempts recited as a step note every K steps of a long turn
  - turn_notices.py: wrap-up note near the end of the step limit / time budget, exited background processes
  - narration_repeats.py: the model repeats its narration / the same call across steps: a note, then the turn ends
  - finish_rules.py: a repeated "done" text with only harmless calls is the final answer; test re-runs without a change
  - args_only_calls.py: an answer holding only one tool's bare arguments as JSON runs as that call (opt-in)
"""
