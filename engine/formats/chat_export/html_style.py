"""
The look of an exported chat page, on top of the artifacts' shared tokens and base style (light / dark, phone width,
code token colours): engine/assistant/artifacts/kinds/theme.py. No font, script or image is loaded from anywhere:
the page's Content-Security-Policy allows only its own inline style and data: images and media.
"""

from __future__ import annotations

CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src data:; font-src data:; "
       "form-action 'none'; base-uri 'none'")

CHAT_CSS = """main.chat { max-width: 48rem; margin: 0 auto; padding: 2rem 1.25rem 4rem; }
header.export h1 { margin: 0 0 .25em; font-size: 1.7em; }
header.export p { margin: 0 0 2em; color: var(--muted); font-size: .9em; }
.day { text-align: center; color: var(--muted); font-size: .85em; margin: 1.8em 0 1em; }
article.msg { margin: 0 0 1.4em; }
article.msg .who { display: flex; gap: .6em; align-items: baseline; margin: 0 0 .35em; font-weight: 600;
  font-size: .92em; color: var(--ink-2); }
article.msg .who time { font-weight: 400; color: var(--muted); font-size: .92em; }
article.user .body { background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
  padding: .65em 1em; white-space: pre-wrap; }
article.msg .body > :last-child { margin-bottom: 0; }
article.msg .body h1 { font-size: 1.4em; } article.msg .body h2 { font-size: 1.25em; }
article.msg .body h3 { font-size: 1.1em; }
article.tool { margin: -.6em 0 1.2em; }
details { border-left: 3px solid var(--border); padding: .15em .9em; margin: .45em 0 .9em; }
details > summary { cursor: pointer; color: var(--muted); font-size: .9em; }
details pre, details .text { margin: .5em 0; white-space: pre-wrap; }
details.thinking .text { color: var(--ink-2); font-size: .92em; }
details.version { border-left-color: var(--accent); }
details.version > summary { color: var(--accent); }
.calls { margin: .4em 0 0; padding: 0; list-style: none; font-size: .9em; color: var(--ink-2); }
.calls code.args { word-break: break-all; }
ul.files { list-style: none; margin: .6em 0 0; padding: 0; display: flex; flex-wrap: wrap; gap: .6em; }
ul.files li { max-width: 100%; }
ul.files figure { margin: 0; }
ul.files img { max-height: 24rem; border-radius: 8px; border: 1px solid var(--border); }
ul.files figcaption, ul.files span { display: block; color: var(--muted); font-size: .85em; }
ul.files video, ul.files audio { max-width: 100%; }
ul.files li.left-out { color: var(--muted); font-style: italic; font-size: .9em; }
ul.files li.sources ol { margin: .2em 0 0; padding-left: 1.4em; font-size: .9em; }
.cut { color: var(--muted); font-style: italic; }
@media (max-width: 600px) { main.chat { padding: 1.25rem 16px 3rem; } }
@media print {
  :root { --bg: #fff; --surface: #fff; --ink: #000; --ink-2: #333; --muted: #555; --code-bg: #f4f4f4; --border: #ccc; }
  body { font-size: 11pt; } main.chat { max-width: none; padding: 0; }
  pre, figure, table, blockquote { break-inside: avoid; }
  .who { break-after: avoid; }
  pre { white-space: pre-wrap; }
}
@page { margin: 16mm 14mm; }
"""
