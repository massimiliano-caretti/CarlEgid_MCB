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
  tone.py         hurry / tiredness cues from the words and (opt-in) from the voice; never a diagnosis
  person_reading.py  what happened to the person (an outcome against their goals), their text baseline, text and
                  voice fused into one cue (R15.5, read by the self's person_appraisal.py); never a diagnosis
  support_words.py   which support the message asks for in so many words: advice, to be heard, reassurance,
                  practical help (R15.6, read by the self's support_planner.py, which owns the plan)
  judgement_words.py  what the words say about blame: a check the self skipped, "not your fault", their own
                  self-blame (R16.9, read by the self's judgement.py)
  moral_words.py  the sides of a moral dilemma the message names and whether they ask (R15.11, read by the self's
                  moral_cases.py, which owns the casebook)
  talk_words.py   they would rather not talk about it; a heavy topic is on the table (R15.13, R15.10: read by the
                  self's person_questions.py and humour.py, which own the questions and the humour)
  emotion_causes.py  the causes of a feeling the words tell: a desire got or missed, a wish, a reminder, calm words,
                  mixed feelings, a belief (R16.6, read by the self's emotion_understanding.py: the Pons components)
  dialogues.py    a test set of everyday dialogues and its scores: improvement is MEASURED, not judged by feel

Settings: `presence` (engine/core/settings/ PresenceSettings); everything that changes a prompt or acts by itself
is off by default.
"""
