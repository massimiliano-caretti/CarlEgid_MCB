"""
The Model Arena (UNS-6, docs/MODEL_ARENA.md): one prompt to two local models, side by side, measured and voted.
Not the coding Arena (engine/coding/strategies/arena*, which compares coding strategies on one task).

  request.py     the owner's question and options (system prompt, temperature, max tokens, reasoning, blind), checked
  turns.py       one model's answer: the Ollama options, the throttled deltas and the measurements (TTFT, tok/s,
                 tokens, load time, the planner's VRAM, /api/ps and nvidia-smi peaks)
  memory.py      the one-after-the-other policy on a small GPU (residency.can_coexist), the room each model needs, and
                 the restoration of what was loaded before (the chat's resident model, its context)
  duel.py        the whole run as a stream of events, stopped early when a chat turn starts
  session.py     one run at a time, in its own task: a closed page stops it, never its restoration
  votes.py       the votes (A, B, tie) in their own small table, and the wins per model pair
  ratings.py     the leaderboard: Bradley-Terry ratings on the Elo scale, a bootstrap 95% interval, a vote gate

Nothing here is imported at the engine's start: the route imports it at the first call.
"""
