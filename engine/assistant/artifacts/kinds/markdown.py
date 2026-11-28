"""
Markdown to safe HTML for the artifact kinds (documents, slide bodies). Untrusted input: raw HTML is never passed
through (it is shown as text), link and image addresses are checked against a scheme allowlist, every text escaped.

  Blocks   ATX headings (with unique ids), paragraphs, fenced code (highlighted), $$ display math $$, block quotes,
           ordered / unordered / task lists (nested by indentation), GFM pipe tables with alignment, rules
  Inline   `code`, $math$, **strong**, *em*, ~~del~~, ==mark==, ++underline++, [links](url "title"), ![images](src),
           <autolinks>, bare http(s) links, backslash escapes, hard breaks (two spaces or a backslash at the line end)

  render_markdown(text) -> (html, headings)   headings: [(level, id, plain text)] for an outline
  render_inline(text)   -> html               one line of inline Markdown
"""

from __future__ import annotations

import re
from html import escape

from engine.assistant.artifacts.kinds.highlight import highlight
from engine.assistant.artifacts.kinds.mathml import to_mathml

SAFE_SCHEMES = ("http", "https", "mailto", "tel")
SAFE_IMAGE_DATA = re.compile(r"^data:image/(?:png|jpeg|gif|webp|avif);base64,[A-Za-z0-9+/=\s]+$", re.I)
MAX_NESTING = 12

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([\w+#.-]*)[^`]*$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:\s+(.*?))?(?:\s+#+)?\s*$")
_RULE = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")
_LIST = re.compile(r"^( *)([-*+]|\d{1,9}[.)])(?:\s+(.*))?$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_TASK = re.compile(r"^\[([ xX])\]\s+")

_INLINE = re.compile(
    r"(?P<esc>\\[\\`*_{}\[\]()#+\-.!|$~<>=])"
    r"|(?P<code>(`+)(?P<code_text>.+?)(?<!`)\3(?!`))"
    r"|(?P<math>\$(?!\s)(?P<math_text>[^$\n]+?)(?<![\s\\])\$(?!\d))"
    r"|(?P<image>!\[(?P<alt>[^\]]*)\]\((?P<src>[^)\s]*)(?:\s+\"(?P<img_title>[^\"]*)\")?\))"
    r"|(?P<link>\[(?P<label>(?:[^\[\]]|\[[^\]]*\])*)\]\((?P<href>[^)\s]*)(?:\s+\"(?P<link_title>[^\"]*)\")?\))"
    r"|(?P<auto><(?P<auto_url>(?:https?://|mailto:)[^>\s]+)>)"
    r"|(?P<bare>(?<![\w/])https?://[^\s<>()\"']+[^\s<>()\"'.,;:!?])",
    re.S)
_EMPHASIS = (
    (re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.S), "strong"),
    (re.compile(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", re.S), "strong"),
    (re.compile(r"\*(?=[^\s*])(.+?)(?<=[^\s*])\*", re.S), "em"),
    (re.compile(r"(?<!\w)_(?=[^\s_])(.+?)(?<=[^\s_])_(?!\w)", re.S), "em"),
    (re.compile(r"~~(?=\S)(.+?)(?<=\S)~~", re.S), "del"),
    (re.compile(r"==(?=\S)(.+?)(?<=\S)==", re.S), "mark"),
    (re.compile(r"\+\+(?=\S)(.+?)(?<=\S)\+\+", re.S), "ins"),
)
_HOLE = re.compile("\x00(\\d+)\x00")


def safe_url(url: str, image: bool = False) -> str | None:
    """The address when it is relative or uses an allowed scheme (a data: image only for images), else None."""
    cleaned = re.sub(r"[\x00-\x20\x7f]+", "", url)
    if image and SAFE_IMAGE_DATA.match(url.strip()):
        return url.strip()
    scheme = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", cleaned)
    if scheme and scheme.group(1).lower() not in SAFE_SCHEMES:
        return None
    return cleaned


def _attribute(value: str) -> str:
    return escape(value, quote=True)


def render_inline(text: str, depth: int = 0) -> str:
    """One run of inline Markdown as safe HTML."""
    holes: list[str] = []

    def hold(html: str) -> str:
        holes.append(html)
        return f"\x00{len(holes) - 1}\x00"

    def replace(match: re.Match) -> str:
        kind = match.lastgroup if match.lastgroup in ("esc", "bare") else next(
            name for name in ("code", "math", "image", "link", "auto") if match.group(name))
        if kind == "esc":
            return hold(escape(match.group("esc")[1]))
        if kind == "code":
            return hold(f"<code>{escape(match.group('code_text').strip(' ') or match.group('code_text'))}</code>")
        if kind == "math":
            return hold(to_mathml(match.group("math_text")))
        if kind == "image":
            src = safe_url(match.group("src"), image=True)
            alt = match.group("alt")
            if src is None:
                return hold(escape(alt))
            title = match.group("img_title")
            extra = f' title="{_attribute(title)}"' if title else ""
            return hold(f'<img src="{_attribute(src)}" alt="{_attribute(alt)}"{extra} loading="lazy">')
        if kind == "link":
            href = safe_url(match.group("href"))
            label = render_inline(match.group("label"), depth + 1) if depth < MAX_NESTING else escape(match.group("label"))
            if href is None:
                return hold(label)
            title = match.group("link_title")
            extra = f' title="{_attribute(title)}"' if title else ""
            return hold(f'<a href="{_attribute(href)}"{extra} rel="noopener noreferrer">{label}</a>')
        url = match.group("auto_url") if kind == "auto" else match.group("bare")
        return hold(f'<a href="{_attribute(url)}" rel="noopener noreferrer">{escape(url)}</a>')

    text = text.replace("\x00", "")
    text = _INLINE.sub(replace, text)
    text = escape(text, quote=False)
    for pattern, tag in _EMPHASIS:
        text = pattern.sub(lambda match, tag=tag: f"<{tag}>{match.group(1)}</{tag}>", text)
    text = re.sub(r"(?: {2,}|\\)\n", "<br>\n", text)
    while _HOLE.search(text):
        text = _HOLE.sub(lambda match: holes[int(match.group(1))], text)
    return text


def _plain(text: str) -> str:
    """Heading text without its Markdown marks (for ids and the outline)."""
    return re.sub(r"[*_`~=\[\]]|\]\([^)]*\)|\$", "", text).strip()


class _Blocks:
    def __init__(self, headings: list, ids: set) -> None:
        self.headings = headings
        self.ids = ids

    def render(self, lines: list[str], depth: int = 0) -> str:
        out: list[str] = []
        at = 0
        while at < len(lines):
            line = lines[at]
            if not line.strip():
                at += 1
                continue
            for handler in (self._fence, self._math, self._heading, self._rule, self._quote, self._table, self._list):
                result = handler(lines, at, depth)
                if result:
                    html, at = result
                    out.append(html)
                    break
            else:
                html, at = self._paragraph(lines, at)
                out.append(html)
        return "\n".join(out)

    def _starts_block(self, lines: list[str], at: int) -> bool:
        line = lines[at]
        return bool(_FENCE.match(line) or _HEADING.match(line) or _RULE.match(line) or line.lstrip().startswith(">")
                    or line.strip().startswith("$$") or _LIST.match(line) and _LIST.match(line).group(3)
                    or self._table(lines, at, 0))

    def _fence(self, lines, at, depth):
        match = _FENCE.match(lines[at])
        if not match:
            return None
        marker, language = match.group(1), match.group(2)
        end = at + 1
        while end < len(lines) and not lines[end].strip().startswith(marker[0] * len(marker)):
            end += 1
        code = "\n".join(lines[at + 1:end])
        css = f' class="language-{_attribute(language)}"' if language else ""
        return f"<pre><code{css}>{highlight(code, language)}</code></pre>", end + 1

    def _math(self, lines, at, depth):
        stripped = lines[at].strip()
        if not stripped.startswith("$$"):
            return None
        if len(stripped) > 4 and stripped.endswith("$$"):
            return to_mathml(stripped[2:-2].strip(), display=True), at + 1
        end = at + 1
        while end < len(lines) and not lines[end].strip().endswith("$$"):
            end += 1
        body = "\n".join([stripped[2:], *lines[at + 1:end], lines[end].strip()[:-2] if end < len(lines) else ""])
        return to_mathml(body.strip(), display=True), end + 1

    def _heading(self, lines, at, depth):
        match = _HEADING.match(lines[at])
        if not match:
            return None
        level, text = len(match.group(1)), match.group(2) or ""
        plain = _plain(text)
        base = re.sub(r"[^\w]+", "-", plain.lower(), flags=re.UNICODE).strip("-") or "section"
        anchor, number = base, 2
        while anchor in self.ids:
            anchor, number = f"{base}-{number}", number + 1
        self.ids.add(anchor)
        self.headings.append((level, anchor, plain))
        return f'<h{level} id="{_attribute(anchor)}">{render_inline(text)}</h{level}>', at + 1

    def _rule(self, lines, at, depth):
        return ("<hr>", at + 1) if _RULE.match(lines[at]) else None

    def _quote(self, lines, at, depth):
        if not lines[at].lstrip().startswith(">"):
            return None
        end, inner = at, []
        while end < len(lines) and lines[end].strip() and (lines[end].lstrip().startswith(">") or inner):
            if _FENCE.match(lines[end]) or _HEADING.match(lines[end]) and not lines[end].lstrip().startswith(">"):
                break
            inner.append(re.sub(r"^\s*> ?", "", lines[end]))
            end += 1
        body = self.render(inner, depth + 1) if depth < MAX_NESTING else escape("\n".join(inner))
        return f"<blockquote>\n{body}\n</blockquote>", end

    def _table(self, lines, at, depth):
        if "|" not in lines[at] or at + 1 >= len(lines) or not _TABLE_SEP.match(lines[at + 1]) \
                or "-" not in lines[at + 1]:
            return None
        header = _cells(lines[at])
        aligns = [("center" if cell.startswith(":") and cell.endswith(":") else "right" if cell.endswith(":")
                   else "left" if cell.startswith(":") else "") for cell in _cells(lines[at + 1])]
        if len(aligns) != len(header):
            return None

        styles = [f' style="text-align:{align}"' if align else "" for align in aligns]

        def row(cells, tag):
            padded = (cells + [""] * len(header))[:len(header)]
            return "<tr>" + "".join(f"<{tag}{style}>{render_inline(cell)}</{tag}>"
                                    for style, cell in zip(styles, padded)) + "</tr>"

        end, body = at + 2, []
        while end < len(lines) and lines[end].strip() and "|" in lines[end]:
            body.append(row(_cells(lines[end]), "td"))
            end += 1
        return (f'<div class="table-wrap"><table>\n<thead>{row(header, "th")}</thead>\n'
                f"<tbody>\n{chr(10).join(body)}\n</tbody></table></div>"), end

    def _list(self, lines, at, depth):
        first = _LIST.match(lines[at])
        if not first:
            return None
        indent = len(first.group(1))
        ordered = first.group(2)[0].isdigit()
        items, end, loose = [], at, False
        while end < len(lines):
            match = _LIST.match(lines[end])
            if not match or len(match.group(1)) != indent or match.group(2)[0].isdigit() != ordered:
                break
            width = len(match.group(1)) + len(match.group(2)) + 1
            body = [match.group(3) or ""]
            end += 1
            while end < len(lines):
                line = lines[end]
                if not line.strip():
                    following = lines[end + 1] if end + 1 < len(lines) else ""
                    if following.startswith(" " * width) and following.strip():
                        loose = True
                        body.append("")
                        end += 1
                        continue
                    break
                if line.startswith(" " * width) or (not _LIST.match(line) and not self._starts_block(lines, end)
                                                     and len(line) - len(line.lstrip()) > indent):
                    body.append(line[width:] if line.startswith(" " * width) else line.strip())
                    end += 1
                    continue
                break
            items.append(body)
            if end < len(lines) and not lines[end].strip():
                after = end + 1
                next_item = _LIST.match(lines[after]) if after < len(lines) else None
                if next_item and len(next_item.group(1)) == indent and next_item.group(2)[0].isdigit() == ordered:
                    loose, end = True, after
        start = first.group(2)[:-1] if ordered else ""
        tag = "ol" if ordered else "ul"
        opening = f'<ol start="{int(start)}">' if ordered and start and int(start) != 1 else f"<{tag}>"
        return opening + "".join(self._item(body, loose, depth) for body in items) + f"</{tag}>", end

    def _item(self, body: list[str], loose: bool, depth: int) -> str:
        box = ""
        task = _TASK.match(body[0])
        if task:
            checked = " checked" if task.group(1) in "xX" else ""
            box = f'<input type="checkbox" disabled{checked}> '
            body = [body[0][task.end():], *body[1:]]
        if depth >= MAX_NESTING:
            return f"<li>{box}{escape(' '.join(body))}</li>"
        html = self.render(body, depth + 1)
        if not loose and html.startswith("<p>"):
            html = re.sub(r"^<p>(.*?)</p>", r"\1", html, count=1, flags=re.S)
        return f"<li>{box}{html}</li>"

    def _paragraph(self, lines, at):
        end, parts = at, []
        while end < len(lines) and lines[end].strip() and (end == at or not self._starts_block(lines, end)):
            parts.append(lines[end].strip() if not lines[end].endswith("  ") else lines[end].lstrip())
            end += 1
        return f"<p>{render_inline(chr(10).join(parts))}</p>", end


def _cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", text)]


def render_markdown(text: str) -> tuple[str, list[tuple[int, str, str]]]:
    """The whole Markdown text as safe HTML, and its headings (level, id, text)."""
    headings: list[tuple[int, str, str]] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").split("\n")
    return _Blocks(headings, set()).render(lines), headings
