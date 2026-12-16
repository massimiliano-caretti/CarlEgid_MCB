"""
The shared look of every artifact kind: CSS colour tokens (light and dark), the base page style and the page shell.

  TOKENS        the custom properties every kind's CSS and the chart script read (--bg, --ink, --s1..--s8...)
                --accent is the links' and outlines' colour (4.5:1 on --bg), --accent-fill the background under
                white text (a primary button, a badge: 4.5:1 with white in both themes)
  BASE_CSS      body, typography, tables, code and the phone-width rules shared by the kinds
  page          a complete, self-contained HTML page: no link, no external script, everything inline

Dark mode follows prefers-color-scheme unless the page carries data-theme="light"; data-theme="dark" forces it.
In CarlEgid's viewer the runtime bridge (runtime/bridge.py) sets data-theme to the interface's own theme.
The series colours are a validated categorical order: every one at least 3:1 on --bg and --surface, neighbours told
apart for normal vision and under protanopia, deuteranopia and tritanopia (engine/assistant/artifacts/charts/, tested
by tests/unit/assistant/artifacts/charts/test_chart_palette.py).
"""

from __future__ import annotations

import re
from html import escape

_LIGHT = """--bg: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink-2: #52514e; --muted: #73726d;
  --border: #dedcd6; --grid: #ebe9e4; --accent: #256fca; --accent-fill: #256fca; --code-bg: #f0efec; --mark: #fff3c4;
  --s1: #2a78d6; --s2: #eb6834; --s3: #06a571; --s4: #bf8100; --s5: #b64e78; --s6: #21931e; --s7: #6250d6;
  --s8: #e34948;
  --tk-key: #6250d6; --tk-str: #007400; --tk-num: #a84800; --tk-com: #64635e; --tk-fn: #1c5cab;"""
_DARK = """--bg: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #9a998f;
  --border: #383835; --grid: #2a2a28; --accent: #3987e5; --accent-fill: #2b6cc4; --code-bg: #242422; --mark: #4a3f10;
  --s1: #3987e5; --s2: #d95926; --s3: #199e70; --s4: #c98500; --s5: #d55181; --s6: #0ca30c; --s7: #9085e9;
  --s8: #e66767;
  --tk-key: #b0a8f0; --tk-str: #7fcf7f; --tk-num: #f0a060; --tk-com: #9a998f; --tk-fn: #86b6ef;"""

TOKENS = f""":root {{ color-scheme: light dark; {_LIGHT} }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ {_DARK} }} }}
:root[data-theme="dark"] {{ {_DARK} }}
"""

SERIES = 8   # --s1..--s8: a ninth series folds into "Other" (dashboard)
# The light theme's colours by name ({"bg": "#f9f9f7", "s1": ...}): a file exported without CSS writes them out
LIGHT_COLOURS = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", _LIGHT))
DARK_COLOURS = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", _DARK))

BASE_CSS = """*, *::before, *::after { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--ink); line-height: 1.55;
  font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif; overflow-wrap: anywhere; }
a { color: var(--accent); }
h1, h2, h3, h4, h5, h6 { line-height: 1.25; margin: 1.4em 0 .5em; }
h1 { font-size: 2em; margin-top: .4em; } h2 { font-size: 1.5em; } h3 { font-size: 1.2em; }
p, ul, ol, blockquote, pre, table { margin: 0 0 1em; }
blockquote { border-left: 4px solid var(--border); margin-left: 0; padding: .2em 1em; color: var(--ink-2); }
hr { border: 0; border-top: 1px solid var(--border); margin: 2em 0; }
img, svg, video { max-width: 100%; height: auto; }
code, pre, kbd { font-family: ui-monospace, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace; font-size: .9em; }
:not(pre) > code { background: var(--code-bg); padding: .1em .35em; border-radius: 4px; }
pre { background: var(--code-bg); padding: .9em 1em; border-radius: 8px; overflow-x: auto; line-height: 1.45; }
.table-wrap { overflow-x: auto; margin: 0 0 1em; }
table { border-collapse: collapse; min-width: 50%; }
th, td { border-bottom: 1px solid var(--border); padding: .4em .7em; text-align: left; vertical-align: top; }
th { color: var(--ink-2); font-weight: 600; }
mark { background: var(--mark); color: inherit; }
.math { font-family: "Latin Modern Math", "STIX Two Math", "Cambria Math", serif; }
div.math-block { display: block; text-align: center; margin: 1em 0; overflow-x: auto; }
math.math-block { display: block math; margin: 1em 0; overflow-x: auto; }
.tk-k { color: var(--tk-key); } .tk-s { color: var(--tk-str); } .tk-n { color: var(--tk-num); }
.tk-c { color: var(--tk-com); font-style: italic; } .tk-f { color: var(--tk-fn); }
button { font: inherit; color: var(--ink); background: var(--surface); border: 1px solid var(--border);
  border-radius: 6px; padding: .35em .8em; cursor: pointer; }
button:hover { border-color: var(--accent); }
.muted { color: var(--muted); }
@media (max-width: 600px) { body { font-size: 15px; } h1 { font-size: 1.6em; } h2 { font-size: 1.3em; } }
"""


def page(title: str, body: str, css: str = "", script: str = "", data: str = "", lang: str = "en",
         base: bool = True) -> str:
    """A whole HTML page; `body` is already-safe HTML, `data` an already-escaped JSON island (see json_island).
    base=False leaves out BASE_CSS (a page that brings its own reset, e.g. a react component styled with Tailwind)."""
    island = f'<script type="application/json" id="carlegid-source">{data}</script>\n' if data else ""
    code = f"<script>\n{script}\n</script>\n" if script else ""
    return (f'<!doctype html>\n<html lang="{escape(lang)}">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{escape(title or 'Untitled')}</title>\n<style>\n{TOKENS}{BASE_CSS if base else ''}{css}</style>\n</head>\n"
            f"<body>\n{body}\n{island}{code}</body>\n</html>\n")


def json_island(value: str) -> str:
    """JSON text made safe inside a <script type="application/json">: no `</script>`, no comment or HTML opener."""
    return (value.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
