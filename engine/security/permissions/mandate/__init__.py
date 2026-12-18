"""
Action-time check of sensitive actions against the user's mandate (SEC-16a, agent.mandate_check).

The injection guard (engine/security/guards/injection_guard.py) raises its strongest protection only when external
text LOOKS like an attack. This check does not look at how the text reads: at the moment of a sensitive action it
compares WHERE the action goes and WHAT it carries with what the user asked in this turn, and asks for consent when the
destination came from content a tool read instead of from the user.

  model.py    the Mandate: destinations, recipients, paths, hosts and words named in the user's OWN messages of the
              turn (never in tool results), and whether a target is covered by it
  targets.py  the targets of one call, by kind: writes outside the project and the chat folders, programs run on this
              computer (a download piped into an interpreter), data sent off this computer (recipients, hosts, an
              address carrying data, a secret in the arguments), credential files
  judge.py    the verdict: a target the mandate does not cover and that appears in the text of a tool result (or one
              that always needs consent: a startup or credential file, a downloaded program, a secret sent outward)
              is a Finding, with the tool result it came from
  words.py    the multilingual data: reply verbs, mail header names, folder aliases, startup files

Pure: no I/O, no engine services. The agent loop's side (engine/agents/loop/mandate_check.py) builds the mandate from
the turn, the corpus of tool results and the zone, and turns a Finding into an always-asked permission dialog (held in
away mode, refused by an unattended run) whose warning names the source.
"""

from engine.security.permissions.mandate.judge import Finding, judge  # noqa: F401
from engine.security.permissions.mandate.model import Mandate, Target, mandate_of  # noqa: F401
