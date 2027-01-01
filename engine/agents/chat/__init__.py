"""
Parts of the chat turn orchestrator (engine/agents/chat/runner.py: ChatRunner and its _run_turn).

  request.py        ChatTurnRequest (the options of one turn), ChatAccessError, frozen_index
  streaming.py      public API of the runner: validation, SSE streaming and reconnection, the turn queue,
                    messages written while the agent works, stop and shutdown
  preparation.py    before the agent loop: conversation, user message, model routing, automatic effort
  turn_context.py   what the prompt and the turn note of the turn are made of: documents, project, standing
                    instructions, environment facts, to-do items, the embedding of the request, the planned context
  verification.py   after the agent loop: coding review & honesty layer, result verification, heavy mode
  post_turn.py      cards attached to the answer, run and usage records, and the background work after the turn
                    (title, corrections, memory extraction, recall indexing, lessons, short-term summary)
  turn_hooks.py     chat_start / prompt_submit / turn_stop hooks of the turn (engine/coding/workspace/project_hooks.py)

The parts are mixins of ChatRunner: they share its state (self._services, self._active, ...), set in
ChatRunner.__init__. engine/agents/chat/runner.py re-exports every public name, so callers import from there.
"""
