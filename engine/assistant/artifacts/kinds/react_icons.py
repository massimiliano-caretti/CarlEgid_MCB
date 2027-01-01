"""
lucide-react in a react page with only the icons its component imports, instead of the whole vendored bundle
(579 KB, about 1,700 icons): a page that draws three icons ships a few kilobytes.

The vendored UMD bundle (vendor/lucide-react-0.577.0.min.js, checked against its pinned sha256) is split once, in
memory, into its parts, each a verbatim slice of the bundle (no code is rewritten, so an icon draws exactly as before):

  HEAD     the license banner, the UMD wrapper and the shared code (the Icon component, createLucideIcon)
  ICONS    {variable: 'variable=a("kebab-name",[...the icon's SVG nodes...])'}, the ~1,700 icon definitions
  NAMES    {exported name: variable}: Camera, CameraIcon and LucideCamera all name the same icon's variable
  CANON    {name in the `icons` object: variable}

  imported_names(codes)   the names the component's files import from "lucide-react", or None when one of them uses
                          the library in another way (a default or namespace import, require, a re-export, `icons`,
                          the module name written elsewhere): the page then ships the whole bundle as before
  subset(names)           ("_build/lucide.<sha>.js", bytes): the bundle with those icons only (Icon, createLucideIcon
                          and an `icons` object of them included), named by its sha256 like the compiled component
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache, lru_cache

from engine.assistant.artifacts.kinds import vendored

LIBRARY = "lucide-react"
_FIRST = '=a("a-arrow-down",'                       # the first icon of the bundle (sorted by name)
_TABLE = ";var XN=Object.freeze({__proto__:null,"  # the `icons` object, after the last icon
_DEFINITION = re.compile(r'([\w$]+)=a\("([a-z0-9-]+)",\[.*\]\)\Z', re.S)
_SPLIT = re.compile(r',(?=[\w$]+=a\(")')
_EXPORT = re.compile(r"e\.([\w$]+)=([\w$]+)")
_PAIR = re.compile(r"([\w$]+):([\w$]+)")
# the library's own exports that are not icons, by the bundle's variable names
_OWN = {"Icon": "UN", "createLucideIcon": "a"}
# a component's import of the library, named imports only; and any other mention of the module's name
_COMMENTS = re.compile(r"/\*.*?\*/|(?<![:\"'\w])//[^\n]*", re.S)
_NAMED = re.compile(r"""(?:^|(?<=[;}]))\s*import\s+(type\s+)?\{([^}]*)\}\s*from\s*["']lucide-react["']""", re.M)
_MENTION = re.compile(r"""["'`]lucide-react["'`]""")


@dataclass(frozen=True)
class Split:
    head: str                      # ends inside the `const` declaration the icons continue (no trailing comma)
    icons: dict[str, str]          # variable -> its definition
    names: dict[str, str]          # exported name -> variable
    canon: dict[str, str]          # name in the `icons` object -> variable


@cache
def split() -> Split:
    """The vendored bundle in its parts (verbatim slices); ValueError when its layout is not the expected one."""
    text = vendored.data(LIBRARY).decode("utf-8")
    first = text.find(_FIRST)
    table = text.find(_TABLE)
    start = text.rfind(",", 0, first) + 1
    if first < 0 or table < first or start <= 0:
        raise ValueError("the vendored lucide-react bundle does not have the expected layout")
    icons = {}
    for part in _SPLIT.split(text[start:table]):
        found = _DEFINITION.match(part)
        if found is None:
            raise ValueError(f"unexpected icon definition in lucide-react: {part[:80]}")
        icons[found.group(1)] = part
    close = text.index("});", table)
    canon = dict(_PAIR.findall(text[table + len(_TABLE):close]))
    names = {name: variable for name, variable in _EXPORT.findall(text[close + 3:])
             if variable in icons or name in _OWN}
    if not icons or not canon or set(canon.values()) - set(icons) or "Icon" not in names:
        raise ValueError("the vendored lucide-react bundle does not have the expected exports")
    return Split(text[:start - 1], icons, names, canon)


def imported_names(codes) -> frozenset[str] | None:
    """The names imported from lucide-react by these files' named imports, None when a file uses the library in any
    other way (then only the whole bundle is safe)."""
    wanted: set[str] = set()
    for code in codes:
        text = _COMMENTS.sub(" ", code)
        found = list(_NAMED.finditer(text))
        if len(_MENTION.findall(text)) != len(found):
            return None
        for match in found:
            if match.group(1):                                  # import type { ... }: nothing at run time
                continue
            for item in match.group(2).split(","):
                name = item.strip().split(" as ")[0].strip()
                if name and not name.startswith("type "):
                    wanted.add(name)
    if "icons" in wanted:                                       # every icon by its name: the whole bundle
        return None
    return frozenset(wanted)


@lru_cache(maxsize=64)
def subset(names: frozenset[str]) -> tuple[str, bytes]:
    """("_build/lucide.<sha>.js", bytes) of the bundle with only the icons these names need (names it does not
    export, like the type LucideProps, are left out: undefined in the page, as with the whole bundle)."""
    parts = split()
    exported = {name: parts.names[name] for name in sorted(names) if name in parts.names}
    exported.update(_OWN)
    needed = set(exported.values())
    variables = [variable for variable in parts.icons if variable in needed]
    definitions = "".join("," + parts.icons[variable] for variable in variables)
    listed = ",".join(f"{name}:{variable}" for name, variable in parts.canon.items() if variable in variables)
    code = (parts.head + definitions + ";var XN=Object.freeze({__proto__:null" + ("," + listed if listed else "")
            + "});" + ",".join(f"e.{name}={variable}" for name, variable in exported.items())
            + ",e.icons=XN}));\n")
    data = code.encode("utf-8")
    return f"{vendored.BUILD}lucide.{hashlib.sha256(data).hexdigest()[:16]}.js", data


def for_files(codes) -> tuple[str, bytes] | None:
    """The subset file for a component's files that import lucide-react, None when the whole bundle is needed."""
    names = imported_names(codes)
    try:
        return None if names is None else subset(names)
    except ValueError:                  # another bundle layout (a new version): the whole bundle, as before
        return None

