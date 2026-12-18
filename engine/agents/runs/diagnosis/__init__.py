"""
Self-diagnosis (SG-3, owner 2026-12-18): "why did it come out wrong?" answered from what CarlEgid already keeps about
a past turn, never guessed.

The owner asks "perché è venuto male?" about a video, a picture, a script, a page. The evidence is all on disk: the
chat's transcript (the request, every tool call with its arguments and its result, the answer), the run record of
the task store (model calls with tokens and time, tool durations, refusals, the loop's decisions: argument_refused,
visual_check, final_rewrite...), the turn trace files when the store has no run, the step notes CarlEgid gave the
model, the engine log lines of that chat in that turn's time, and the work files a tool declares as diagnostic
(Tool.diagnostic_files, e.g. create_3d_scene's plan.json / control.json). That is how the invisible horse of
2026-12-17 was found (the camera planned 88 m away; the sky path not expanded).

  turn_record.py  the turns of a chat and the record of one (transcript + run record or trace files + step notes)
  evidence.py     the log lines of the turn, the declared work files (excerpts), the facts of the files it made
  divergence.py   deterministic findings, no model: request vs arguments (a length, a resolution, a frame rate),
                  refusals and their fixes on retry, quality lowered / not loaded / fallback lines, the visual check's
                  verdicts, SG-2 receipts when present, a turn that ended badly, a cut or overfull model call
  digest.py       the turn the user means (by their words, or n turns back), and the bounded, masked digest with the
                  short method the model follows (compare, find the first divergence, name it with its evidence,
                  propose a general fix, say when the evidence is not enough)
  cause.py        the cause class named by code from the findings (EV-2: tool failure, stale context, capability
                  unavailable, wrong answer, unknown; causation "uncertain" unless one class alone has evidence) and
                  the card that offers to pin the turn as a regression case of the lab, on the user's click only

Read-only: nothing is written (a pin is the user's own click on the card, through SG-4's pin route). The tool
(engine/tools/personal/diagnose.py) reads only the user's own chats (the permission rule of the chat history: another
user's chat is "not found") and is offered only when the request is about a past failure (tool_selector/
request_words.py): an ordinary turn costs nothing.
"""

from engine.agents.runs.diagnosis.digest import DEFAULT_MAX_TOKENS, HARD_MAX_TOKENS, Diagnosis, diagnose  # noqa: F401
