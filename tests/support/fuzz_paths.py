"""
Random path spellings with a known answer, for the path-guard fuzz tests (T14 / AR-25).

`random_spelling(rng, layout, base)` walks the folder tree of a Layout one component at a time and returns a Spelling:
the raw text a model could write (absolute or relative to `base`, "~/...", ".." detours, "." and "//", symbolic links
inside and out of the area, case changes, unicode names, very long names, trailing slashes, quotes, spaces) and
`real`, where that text really points, worked out from the construction (the links' known targets, a missing name
taken literally, ".." of a missing name its parent), never by calling the code under test.
`quoted` / `nul` say which spellings a guard may read differently (quotes are stripped by resolve_target only; a NUL
byte makes every path call raise).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

UNICODE_NAMES = ("café", "café", "наука", "数据", "ﬁle", "İstanbul", "x​y", "emoji_\U0001f600")
SPACE_NAMES = ("My Folder", "a b", " lead", "trail ")


@dataclass
class Layout:
    """A small tree with an allowed area, a denied folder and links in and out of both (built under `root`)."""
    root: Path
    home: Path
    allowed: Path
    denied: Path
    outside: Path
    links: dict[Path, Path] = field(default_factory=dict)      # link path -> real target
    files: list[Path] = field(default_factory=list)

    @classmethod
    def build(cls, root: Path) -> "Layout":
        root = Path(os.path.realpath(root))
        home, outside = root / "home", root / "outside"
        allowed, denied = home / "allowed", home / "secret"
        for folder in (allowed / "sub" / "deep", allowed / "Sub2", denied / "inner", outside / "other",
                       home / "plain"):
            folder.mkdir(parents=True, exist_ok=True)
        layout = cls(root, home, allowed, denied, outside)
        for file in (allowed / "a.txt", allowed / "sub" / "b.txt", denied / "key.txt", denied / "inner" / "k2",
                     outside / "o.txt", home / "plain" / "p.txt"):
            file.write_text("x")
            layout.files.append(file)
        for link, target in ((allowed / "link_out", outside), (allowed / "link_secret", denied),
                             (allowed / "link_in", allowed / "sub"), (outside / "link_back", allowed),
                             (outside / "link_secret", denied), (home / "link_home", home)):
            link.symlink_to(target, target_is_directory=True)
            layout.links[link] = target
        return layout

    def children(self, folder: Path) -> list[Path]:
        try:
            return sorted(folder.iterdir())
        except OSError:
            return []


@dataclass
class Spelling:
    raw: str
    real: Path                 # where the text points (links followed), by construction
    quoted: bool = False
    nul: bool = False


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except (OSError, ValueError):                  # a name over NAME_MAX: missing, taken literally
        return False


def _under(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _step(rng, layout: Layout, real: Path, depth: int) -> tuple[str, Path]:
    """One component of the walk: (text, the real folder after it)."""
    roll = rng.random()
    existing = [child for child in layout.children(real) if child.is_dir()]
    if roll < 0.45 and existing:
        child = rng.choice(existing)
        if child in layout.links:
            return child.name, Path(os.path.realpath(layout.links[child]))
        if child.is_symlink():
            return child.name, Path(os.path.realpath(child))
        return child.name, child
    if roll < 0.62 and real != Path(real.anchor):
        return "..", real.parent
    if roll < 0.70:
        return ".", real
    if roll < 0.75:
        return "", real                                           # "//"
    if roll < 0.85 and existing:                                  # a case change: another (missing) name on Linux
        name = rng.choice(existing).name
        changed = name.swapcase() if name.swapcase() != name else name.upper() + "_"
        return changed, real / changed if not _exists(real / changed) else Path(os.path.realpath(real / changed))
    if roll < 0.92:
        name = rng.choice(UNICODE_NAMES + SPACE_NAMES)
        return name, real / name
    name = "L" * rng.choice((120, 255, 300))                       # 300 > NAME_MAX: lstat fails, taken literally
    return name, real / name


def random_spelling(rng, layout: Layout, base: Path, *, start: Path | None = None, allow_nul: bool = False,
                    allow_quotes: bool = True) -> Spelling:
    """A random raw path text and its real target (module docstring)."""
    start = start or rng.choice([layout.allowed, layout.denied, layout.outside, layout.home, layout.allowed / "sub"])
    real = Path(os.path.realpath(start))
    parts: list[str] = []
    for depth in range(rng.randint(0, 6)):
        text, real = _step(rng, layout, real, depth)
        parts.append(text)
    if rng.random() < 0.6:
        files = [child for child in layout.children(real) if child.is_file()]
        name = rng.choice(files).name if files and rng.random() < 0.7 else rng.choice(("new.txt", "x", "ü.md"))
        parts.append(name)
        real = Path(os.path.realpath(real / name)) if _exists(real / name) else real / name
    tail = "/".join(parts)
    style = rng.random()
    if style < 0.35:
        raw = str(start) + ("/" + tail if tail else "")
    elif style < 0.5 and _under(Path(os.path.realpath(start)), layout.home):
        relative = os.path.relpath(os.path.realpath(start), layout.home)
        raw = "~" + ("" if relative == "." else "/" + relative) + ("/" + tail if tail else "")
    else:
        relative = os.path.relpath(start, base)
        raw = relative + ("/" + tail if tail else "")
        if rng.random() < 0.3:
            raw = "./" + raw
    if rng.random() < 0.15:
        raw += "/"
    spelling = Spelling(raw, real)
    if allow_quotes and rng.random() < 0.1:
        quote = rng.choice("\"'")
        spelling.raw, spelling.quoted = f"{quote}{raw}{quote}", True
    elif rng.random() < 0.1:
        spelling.raw = rng.choice((" ", "\t", "")) + raw + rng.choice((" ", "\n", ""))
    if allow_nul and rng.random() < 0.08:
        cut = rng.randrange(len(spelling.raw) + 1)
        spelling.raw, spelling.nul = spelling.raw[:cut] + "\x00" + spelling.raw[cut:], True
    return spelling


def inside(path: Path, area: Path | list[Path]) -> bool:
    """True when the path is the area or below one of its folders."""
    return any(_under(path, root) for root in (area if isinstance(area, list) else [area]))
