"""
A kind's page-independent code as files beside its page instead of inline in every page: the kind's scripts and the
translations of its labels (every language) in `_vendor/carlegid-<kind>.<sha>.js`, its style sheet in
`_vendor/carlegid-<kind>.<sha>.css`, and what the page loads later (the in-page editor, a tool's code on its first use:
edit_kit.py) in `_vendor/carlegid-<kind>-<part>.<sha>.js`. Every kind's page is built so (each module's page_code(); a
kind whose page varies, a quiz with a timer, gives every variant in shared_codes()); the page keeps only its own data
(and the theme's tokens, inline for the first paint). A page renders standalone (everything inline) for the exports
and whenever a caller renders it alone (a PDF, a picture of the page).

The bytes are the same for every page of the kind in one CarlEgid version, so: the content-addressed store keeps one
blob for all of them; the browser keeps them as immutable (the name carries their sha256, a new CarlEgid version gives
a new name); on the artifacts origin the owner's pages load them from the one shared address (serving.SHARED_VENDOR),
so a second notebook, or a new version of the same one, downloads only its own page; and the browser keeps their
compiled code (an external script's code cache), which an inline script never gets. A page still opens offline (they
are files of its version) and the standalone .html export inlines them again (inline()).

  Code                          the files (path, bytes) of a kind's page: the script, the style sheet, and the parts a
                                page loads later (the in-page editor, a tool's code on its first use: edit_kit.py), all
                                the same for every page of the kind
  build(kind, script, css, labels, common, parts)   the files: the script after a few lines that put the translations
                                into the page as the #carlegid-texts island the kinds' scripts read (as page_text.island
                                did inline), the style sheet when there is CSS
  page(code, title, body, data, css, script, standalone)   theme.page with the code attached (or written inline when
                                standalone: an export, a PDF); `css` and `script` this page's own, after the shared ones
  attach(html, code)            the page with the style sheet linked at the end of <head> and the script loaded at the
                                end of <body> (after the page's data islands and inline code, where the inline script was)
  inline(html, code)            the same page with both written inline (one self-contained file)
  inline_files(html, version, scripts)   a stored page with them written inline from its version's files (scripts=False:
                                the style sheets only, for a page shown without running it)
  linked(html, scripts)         the paths of those files a stored page loads
  files(code)                   {path: bytes} to add to a version
  shared_file(name)             (bytes, media type) of the current file of that name, None for any other name: the
                                shared address serves it (only the kinds of SHARED, built as their pages build them:
                                the module's shared_codes(), every variant of its page, or its page_code())
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape

from engine.assistant.artifacts.kinds.page_text import translations
from engine.assistant.artifacts.kinds.theme import json_island
from engine.assistant.artifacts.kinds.theme import page as theme_page
from engine.assistant.artifacts.kinds.vendored import PREFIX

# kind -> the module (under kinds/) whose shared_codes() or page_code() gives its Code (imported only when one of its
# files is asked for)
SHARED = {kind: f"engine.assistant.artifacts.kinds.{module}" for kind, module in (
    ("document", "document"), ("slides", "slides_page"), ("dashboard", "dashboard"), ("design", "design"),
    ("react", "react"), ("mermaid", "mermaid"), ("svg", "svg"), ("code", "code"), ("spreadsheet", "spreadsheet"),
    ("whiteboard", "whiteboard"), ("voice", "voice"), ("tracker", "tracker"), ("quiz", "quiz"),
    ("infographic", "infographic"), ("conceptmap", "conceptmap"), ("timeline", "timeline"), ("form", "form"),
    ("board", "kanban"), ("projectmap", "projectmap"), ("audiosummary", "audiosummary"), ("explainer", "explainer"),
    ("notebook", "notebook"))}
# carlegid-<kind>.<sha>.<js|css>, or carlegid-<kind>-<part>.<sha>.js (the editor, a tool loaded on its first use)
_NAME = re.compile(r"carlegid-([a-z]+)(?:-[a-z]+)?\.[0-9a-f]{16}\.(js|css)\Z")
TEXTS = ("(function (d) {{ if (d.getElementById(\"carlegid-texts\")) return; var s = d.createElement(\"script\");\n"
         "  s.type = \"application/json\"; s.id = \"carlegid-texts\"; s.textContent = {text};\n"
         "  (d.body || d.documentElement).appendChild(s); }})(document);\n")


@dataclass(frozen=True)
class Code:
    script: tuple[str, bytes]
    style: tuple[str, bytes] | None = None
    parts: tuple[tuple[str, bytes], ...] = ()      # loaded later by the page (edit_kit.py: the editor, a tool)


def named(kind: str, extension: str, data: bytes, part: str = "") -> tuple[str, bytes]:
    """(_vendor/carlegid-<kind>[-<part>].<sha>.<extension>, data)."""
    stem = f"{kind}-{part}" if part else kind
    return f"{PREFIX}carlegid-{stem}.{hashlib.sha256(data).hexdigest()[:16]}.{extension}", data


def build(kind: str, script: str, css: str = "", labels: tuple[str, ...] = (), common: bool = True,
          parts: tuple[tuple[str, bytes], ...] = ()) -> Code:
    """The kind's files; `labels` (with page_text.COMMON unless common=False) ride translated in the script."""
    texts = ""
    if labels:
        found = json_island(json.dumps(translations(tuple(labels), common), ensure_ascii=False, separators=(",", ":")))
        texts = TEXTS.format(text=json.dumps(found, ensure_ascii=False))
    code = named(kind, "js", (texts + script + "\n").encode("utf-8"))
    return Code(code, named(kind, "css", css.encode("utf-8")) if css else None, tuple(parts))


def _link(code: Code) -> str:
    return f'<link rel="stylesheet" href="{escape(code.style[0])}">\n' if code.style else ""


def _tag(code: Code) -> str:
    return f'<script src="{escape(code.script[0])}"></script>\n'


def attach(html: str, code: Code) -> str:
    head, end, rest = html.partition("</head>")
    html = head + _link(code) + end + rest if end else html
    before, end, after = html.rpartition("</body>")
    return before + _tag(code) + end + after if end else html + _tag(code)


def page(code: Code, title: str, body: str, data: str = "", css: str = "", script: str = "",
         standalone: bool = False, **options) -> str:
    """The kind's page (theme.page, `options` passed on) with its shared code attached, or written inline when
    `standalone`; `css` and `script` are this page's own, placed after the shared style sheet and script."""
    html = attach(theme_page(title, body, "", "", data, **options), code)
    if css:
        html = html.replace("</head>", f"<style>\n{css}</style>\n</head>", 1)
    if script:
        head, end, tail = html.rpartition("</body>")
        html = head + f"<script>\n{script}\n</script>\n" + end + tail
    return inline(html, code) if standalone else html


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


def inline_files(html: str, version: Mapping[str, bytes], scripts: bool = True) -> str:
    """A stored page with its kind code written inline from the version's files (a page printed alone, without its
    folder: the PDF snapshot of a channel; scripts=False: its style sheets only, a page shown without running it);
    tags whose file is not given stay."""
    def written(found: re.Match) -> str:
        path = found.group(1) or found.group(2)
        if path not in version or (found.group(1) and not scripts):
            return found.group(0)
        kind = "script" if found.group(1) else "style"
        text = re.sub(rf"</({kind})", r"<\\/\1", version[path].decode("utf-8"), flags=re.IGNORECASE)
        return f"<{kind}>\n{text}</{kind}>\n"
    return _FILE_TAG.sub(written, html)


def linked(html: str, scripts: bool = True) -> list[str]:
    """The paths of the kind code a stored page loads (its style sheets, and its scripts unless scripts=False)."""
    return [found.group(2) or found.group(1) for found in _FILE_TAG.finditer(html)
            if found.group(2) or (scripts and found.group(1))]


def files(code: Code) -> dict[str, bytes]:
    return dict(item for item in (code.script, code.style, *code.parts) if item)


def codes_of(kind: str) -> tuple[Code, ...]:
    """Every Code the pages of a kind of SHARED are built with (the module's shared_codes(), else its page_code())."""
    module = importlib.import_module(SHARED[kind])
    every = getattr(module, "shared_codes", None)
    return tuple(every()) if every is not None else (module.page_code(),)


def shared_file(name: str) -> tuple[bytes, str] | None:
    """(bytes, media type) of a kind's current file named `name` ("carlegid-notebook.<sha>.js"), else None."""
    found = _NAME.fullmatch(name)
    if found is None or found.group(1) not in SHARED:
        return None
    for code in codes_of(found.group(1)):
        data = files(code).get(PREFIX + name)
        if data is not None:
            return data, "text/css" if name.endswith(".css") else "text/javascript"
    return None
