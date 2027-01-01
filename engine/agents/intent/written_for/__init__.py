"""
"Written for" (SG-10): a piece made for other people (an email, a post, slides, a report, a pull request
description, a document for a team) is fitted to its audience, and the answer opens with one correctable line outside
the piece, "Scritto per: <audience>." in the person's language.

  cues.py      the words, as cue lists every catalog translates (no model call), and the visible strings
  detect.py    a piece for others in the message: new, a correction of the audience, a revision
  line.py      the line: made in the person's language, found in any language
  turn.py      the turn's detection and its one turn note (agent.written_for)
  standing.py  a correction meant to last, proposed as a rule through the correction learner (Save / Edit / Dismiss)

The answer side (the line added when the model forgot it, moved out of a file or an AppliCE) is
engine/agents/loop/written_for_line.py.
"""
