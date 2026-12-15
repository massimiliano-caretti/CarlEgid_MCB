"""
The "status" kind of an interface mod (RG-9): a status-line segment, one short line of plain text in the top bar
(interface/js/components/interface_mods_status.js), never in or under the message box. Its template names values
the interface already knows, from a fixed list; there is no code and no HTML in it, and the interface writes the
filled-in text as text (textContent), never as markup.

    manifest  {"name": "context", "kind": "status", "version": "1.0", "template": "{model} · {context} · {time}"}

  VALUES        the fixed list a template may name (the same list as VALUES in interface_mods_status.js):
                  model    the model of the chat's last answer, else the one chosen in the top bar
                  tokens   the tokens of the open chat in the context (the last model call)
                  context  the context in use, in percent of the model's window
                  time     the time now (HH:MM)
                  date     today (YYYY-MM-DD)
                  branch   the git branch of the open chat's code project
                  agents   the number of agents running in the open chat's turn
                  todos    the number of open "To do for you" items
  MAX_TEMPLATE  characters of a template
  check(raw)    the template, normalised; ValueError with the reason: empty, too long, more than one line, a control
                character, < or > (no markup), a { or } that is not one of the values, no value at all
"""

from __future__ import annotations

import re

VALUES = ("model", "tokens", "context", "time", "date", "branch", "agents", "todos")
MAX_TEMPLATE = 120
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][\w-]*)\}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")


def check(raw: dict) -> str:
    template = raw.get("template")
    if not isinstance(template, str) or not template.strip():
        raise ValueError("a status segment needs its template")
    template = template.strip()
    if len(template) > MAX_TEMPLATE:
        raise ValueError(f"the template is longer than {MAX_TEMPLATE} characters")
    if _CONTROL.search(template):
        raise ValueError("the template is one line of plain text (no line break, no control character)")
    if "<" in template or ">" in template:
        raise ValueError("the template is plain text: no < or >")
    names = _PLACEHOLDER.findall(template)
    unknown = sorted({name for name in names if name not in VALUES})
    if unknown:
        raise ValueError(f"unknown value {{{unknown[0]}}}: only {', '.join('{' + v + '}' for v in VALUES)}")
    if "{" in _PLACEHOLDER.sub("", template) or "}" in _PLACEHOLDER.sub("", template):
        raise ValueError("a { or } only around one of the values, like {model}")
    if not names:
        raise ValueError(f"the template shows at least one value: {', '.join('{' + v + '}' for v in VALUES)}")
    return template
