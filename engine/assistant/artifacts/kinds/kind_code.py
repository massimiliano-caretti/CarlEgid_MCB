"""
A kind's page-independent code as two files beside its page instead of inline in every page: the kind's scripts and
the translations of its labels (every language) in `_vendor/carlegid-<kind>.<sha>.js`, its style sheet in
`_vendor/carlegid-<kind>.<sha>.css`. The page keeps only its own data (and the style the first paint needs inline).

The bytes are the same for every page of the kind in one CarlEgid version, so: the content-addressed store keeps one
blob for all of them; the browser keeps them as immutable (the name carries their sha256, a new CarlEgid version gives
a new name); on the artifacts origin the owner's pages load them from the one shared address (serving.SHARED_VENDOR),
so a second notebook, or a new version of the same one, downloads only its own page; and the browser keeps their
compiled code (an external script's code cache), which an inline script never gets. A page still opens offline (they
are files of its version) and the standalone .html export inlines them again (inline()).

  Code                          the two files (path, bytes) of a kind's page
  build(kind, script, css, labels, common)   the files: the script after a few lines that put the translations into
                                the page as the #carlegid-texts island the kinds' scripts read (as page_text.island
                                did inline), the style sheet when there is CSS
  attach(html, code)            the page with the style sheet linked at the end of <head> and the script loaded at the
                                end of <body> (after the page's data islands and inline code, where the inline script was)
  inline(html, code)            the same page with both written inline (one self-contained file)
  inline_files(html, version)   a stored page with them written inline from its version's files
  files(code)                   {path: bytes} to add to a version
  shared_file(name)             (bytes, media type) of the current file of that name, None for any other name: the
                                shared address serves it (only the kinds of SHARED, built as their pages build them)
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
from dataclasses import dataclass
from html import escape

from engine.assistant.artifacts.kinds.page_text import translations
from engine.assistant.artifacts.kinds.theme import json_island
from engine.assistant.artifacts.kinds.vendored import PREFIX

# kind -> the module whose page_code() returns its Code (imported only when its file is asked for)
SHARED = {"spreadsheet": "engine.assistant.artifacts.kinds.spreadsheet",
          "notebook": "engine.assistant.artifacts.kinds.notebook"}
_NAME = re.compile(r"carlegid-([a-z]+)\.[0-9a-f]{16}\.(js|css)\Z")
TEXTS = ("(function (d) {{ if (d.getElementById(\"carlegid-texts\")) return; var s = d.createElement(\"script\");\n"
         "  s.type = \"application/json\"; s.id = \"carlegid-texts\"; s.textContent = {text};\n"
         "  (d.body || d.documentElement).appendChild(s); }})(document);\n")


@dataclass(frozen=True)
class Code:
    script: tuple[str, bytes]
    style: tuple[str, bytes] | None = None


def _named(kind: str, extension: str, data: bytes) -> tuple[str, bytes]:
    return f"{PREFIX}carlegid-{kind}.{hashlib.sha256(data).hexdigest()[:16]}.{extension}", data


def build(kind: str, script: str, css: str = "", labels: tuple[str, ...] = (), common: bool = True) -> Code:
    """The kind's files; `labels` (with page_text.COMMON unless common=False) ride translated in the script."""
    texts = ""
    if labels:
        found = json_island(json.dumps(translations(tuple(labels), common), ensure_ascii=False, separators=(",", ":")))
        texts = TEXTS.format(text=json.dumps(found, ensure_ascii=False))
    code = _named(kind, "js", (texts + script + "\n").encode("utf-8"))
    return Code(code, _named(kind, "css", css.encode("utf-8")) if css else None)


def _link(code: Code) -> str:
    return f'<link rel="stylesheet" href="{escape(code.style[0])}">\n' if code.style else ""


def _tag(code: Code) -> str:
    return f'<script src="{escape(code.script[0])}"></script>\n'


def attach(html: str, code: Code) -> str:
    head, end, rest = html.partition("</head>")
    html = head + _link(code) + end + rest if end else html
    before, end, after = html.rpartition("</body>")
    return before + _tag(code) + end + after if end else html + _tag(code)


def inline(html: str, code: Code) -> str:
    """The page of attach() with the style sheet and the script written inline (`</script` / `</style` escaped)."""
    script = re.sub(r"</(script)", r"<\\/\1", code.script[1].decode("utf-8"), flags=re.IGNORECASE)
    html = html.replace(_tag(code), "<script>\n" + script + "</script>\n", 1)
    if code.style:
        style = re.sub(r"</(style)", r"<\\/\1", code.style[1].decode("utf-8"), flags=re.IGNORECASE)
        html = html.replace(_link(code), "<style>\n" + style + "</style>\n", 1)
    return html


_FILE_TAG = re.compile(r'<script src="(_vendor/carlegid-[^"]+\.js)"></script>\n?|<link rel="stylesheet" href="'
                       r'(_vendor/carlegid-[^"]+\.css)">\n?')


def inline_files(html: str, version: dict[str, bytes]) -> str:
    """A stored page with its kind code written inline from the version's files (a page printed alone, without its
    folder: the PDF snapshot of a channel); tags whose file is not given stay."""
    def written(found: re.Match) -> str:
        path = found.group(1) or found.group(2)
        if path not in version:
            return found.group(0)
        kind = "script" if found.group(1) else "style"
        text = re.sub(rf"</({kind})", r"<\\/\1", version[path].decode("utf-8"), flags=re.IGNORECASE)
        return f"<{kind}>\n{text}</{kind}>\n"
    return _FILE_TAG.sub(written, html)


def files(code: Code) -> dict[str, bytes]:
    return dict(item for item in (code.script, code.style) if item)


def shared_file(name: str) -> tuple[bytes, str] | None:
    """(bytes, media type) of a kind's current file named `name` ("carlegid-notebook.<sha>.js"), else None."""
    found = _NAME.fullmatch(name)
    if found is None or found.group(1) not in SHARED:
        return None
    code = importlib.import_module(SHARED[found.group(1)]).page_code()
    for item, mime in ((code.script, "text/javascript"), (code.style, "text/css")):
        if item and item[0] == PREFIX + name:
            return item[1], mime
    return None
