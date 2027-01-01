"""
The "Presence" agent's engine: a conversation partner that FEELS present, built locally and mostly without the model.

No model is conscious; the goal is a partner that knows the time, the place and what is going on, remembers today's
talk, understands what is implied and speaks up at the right moment. Everything here is rules and stored data:

  pragmatics.py   everyday speech by fast rules (Italian + English): self-corrections, unfinished sentences,
                  references to earlier talk, implied requests, irony, topic changes; when unsure: ask
  reflection.py   the short check BEFORE answering (know / assume / ask, "I'm sure" vs "I think") and the learning
                  AFTER (preferences and corrections said by the user, kept as proposals the user confirms)
  diary.py        the diary of the day (episodic memory): what was said, promises, people named; Markdown / JSON
  here_now.py     the "here and now" note: the moment, commitments, reminders, running work, today's talk
  proactive.py    speaking up at the right moment: only in pauses, rate-limited, a notification
  dialogues.py    a test set of everyday dialogues and its scores: improvement is MEASURED, not judged by feel

Settings: `presence` (engine/core/settings/ PresenceSettings); everything that changes a prompt or acts by itself
is off by default.
"""
