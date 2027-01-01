"""
Rules that become automatic checks (SG-5): a learned rule of the form "every time X, do Y / never Z" is offered as a
hook, installed only with the user's explicit OK, instead of being only a sentence in the instructions.

  vocabulary.py   the words read (data: markers, verbs, programs, languages, checks)
  spec.py         the closed set of hook kinds (guard / check / run) and their validation
  compiler.py     rule text -> HookSpec or the reason it stays a sentence (no model call)
  checks.py       the in-process checks of written files (Python type hints, docstrings, a text never written)
  store.py        the installed hooks (data/rule_hooks.json), compiled once, matched with dict lookups
  enforce.py      where they act: permission rules of a turn, checks after a write, project hooks to run
  offers.py       the proposal card "Make this rule an automatic check?" and its confirmation
"""
