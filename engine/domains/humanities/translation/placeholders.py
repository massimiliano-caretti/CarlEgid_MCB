"""
Placeholders, inline tags and escapes of localisation strings: found, protected before machine translation, checked
after any translation.

Recognised (one regex, longest kinds first):
  tags          <b>, </b>, <br/>, <a href="...">, <x id="1"/>, <ph> ... (compared by name and kind: an attribute such
                as alt / title may be translated)
  entities      &amp; &nbsp; &#160; &#xA0;
  braces        {name} {0} {name, number} {{name}} ${name} %{name} and the head of an ICU message
                "{count, plural," / "select" / "selectordinal" (its argument and keyword must stay)
  printf        %s %d %1$s %.2f %5.1lf %@ %1$@ %(name)s %% (no space flag: "50% di" is not a placeholder)
  Qt            %1 %L1 %n
  escapes       \\n \\t \\r \\" \\' \\\\ written as two characters (.strings, .properties, strings.xml, JSON sources)
  references    @string/name @android:string/name

protect() replaces each one with a numbered marker ⟦n⟧ that machine translation leaves alone; restore() puts them
back and reports the markers the engine lost. check() compares source and target: missing / extra tokens, and the
order of NON-positional printf placeholders (%s %d: their order is their meaning; %1$s and %(name)s may move).
"""

from __future__ import annotations

import re
from collections import Counter

TOKEN = re.compile(
    r"</?[A-Za-z][\w:.-]*(?:\s+[^<>]*?)?\s*/?>"                       # tags
    r"|&(?:[A-Za-z][A-Za-z0-9]{1,15}|#\d{1,7}|#[xX][0-9A-Fa-f]{1,6});"     # entities
    r"|\{\{\s*[\w.\-]+\s*\}\}"                                          # {{name}}
    r"|[$%]\{[\w.\-]+\}"                                               # ${name} %{name}
    r"|\{\s*[\w.\-]+\s*,\s*(?:plural|select|selectordinal)\s*,"         # ICU head
    r"|\{\s*[\w.\-]*\s*(?:,\s*\w+\s*(?:,\s*[^{}]*)?)?\}"                # {name} {0} {} {n, number}
    r"|%\([\w.\-]+\)[-+0#]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]"              # %(name)s
    r"|%(?:\d+\$)?[-+0#']*(?:\d+|\*)?(?:\.\d+)?(?:hh|h|ll|l|L|q|j|z|t)?[diouxXeEfFgGaAcspn@]"  # printf
    r"|%%"
    r"|%L?\d+"                                                         # Qt %1 %L1
    r"|\\[ntr\"'\\]"                                                   # escapes as two characters
    r"|@(?:android:)?string/[A-Za-z_][\w.]*")
TAG = re.compile(r"^<(/?)([A-Za-z][\w:.-]*)(?:\s[^<>]*?)?\s*(/?)>$")
POSITIONAL = re.compile(r"^%(?:\d+\$|\()")
NON_POSITIONAL_PRINTF = re.compile(r"^%[-+0#']*(?:\d+|\*)?(?:\.\d+)?(?:hh|h|ll|l|L|q|j|z|t)?[diouxXeEfFgGaAcsp@]$")
MARKER = re.compile(r"⟦\s*(\d+)\s*⟧")
WORD = re.compile(r"[^\W\d_](?:[\w'’-]*\w)?", re.UNICODE)
CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯]")


def tokens(text: str) -> list[str]:
    """The placeholders / tags / escapes of a string, in order."""
    return TOKEN.findall(text or "")


def normalise(token: str) -> str:
    """A token as compared between source and target (tags by kind and name, braces without inner spaces)."""
    match = TAG.match(token)
    if match:
        closing, name, empty = match.groups()
        return f"<{closing}{name.lower()}{'/' if empty else ''}>"
    return re.sub(r"\s+", "", token)


def protect(text: str) -> tuple[str, list[str]]:
    """The text with every token replaced by ⟦1⟧, ⟦2⟧... and the tokens in order."""
    found: list[str] = []

    def mark(match: re.Match) -> str:
        found.append(match.group(0))
        return f"⟦{len(found)}⟧"

    return TOKEN.sub(mark, text or ""), found


def restore(text: str, found: list[str]) -> tuple[str, list[str]]:
    """The markers put back; the tokens whose marker the engine lost are returned (to be fixed by a person)."""
    used: set[int] = set()

    def back(match: re.Match) -> str:
        index = int(match.group(1)) - 1
        if 0 <= index < len(found):
            used.add(index)
            return found[index]
        return match.group(0)

    restored = MARKER.sub(back, text or "")
    return restored, [token for i, token in enumerate(found) if i not in used]


def check(source: str, target: str) -> list[str]:
    """Problems of the target's tokens against the source's ([] = all placeholders and tags kept)."""
    if not (target or "").strip():
        return []
    src = [normalise(t) for t in tokens(source)]
    tgt = [normalise(t) for t in tokens(target)]
    problems = []
    missing = Counter(src) - Counter(tgt)
    extra = Counter(tgt) - Counter(src)
    if missing:
        problems.append("missing in the target: " + " ".join(sorted(missing.elements())))
    if extra:
        problems.append("not in the source: " + " ".join(sorted(extra.elements())))
    plain_src = [t for t in src if NON_POSITIONAL_PRINTF.match(t)]
    plain_tgt = [t for t in tgt if NON_POSITIONAL_PRINTF.match(t)]
    if not missing and not extra and len(plain_src) > 1 and plain_src != plain_tgt:
        problems.append("the order of the non-positional placeholders changed (" + " ".join(plain_src) + " -> "
                        + " ".join(plain_tgt) + "): use positional ones such as %1$s")
    opened = []
    for token in tgt:
        match = TAG.match(token)
        if not match or match.group(3):
            continue
        name = match.group(2).lower()
        if match.group(1):
            if opened and opened[-1] == name:
                opened.pop()
            elif name in opened:
                problems.append(f"tags crossed in the target: </{name}>")
                opened.remove(name)
        else:
            opened.append(name)
    return problems


def word_count(text: str) -> int:
    """Words of a string without its placeholders and tags (CJK: one word per character, as CAT tools count)."""
    plain = TOKEN.sub(" ", text or "")
    return len(WORD.findall(CJK.sub(" ", plain))) + len(CJK.findall(plain))
