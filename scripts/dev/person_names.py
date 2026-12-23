"""
The legacy profiles' names never leave with the export (the owner, 2026-11-18: the profiles belong to the users,
not to CarlEgid). Every card under data/accounts/ (person.json, at any depth: a user's folder or the old top level;
also under the folder's old name (accounts_folder.LEGACY_NAME) while it is a real folder: engine/core/accounts_folder.py) gives its
first name, surname, id and the name in its wake word; a line of an exported text file that
holds one of them as a whole word is a hit. Names count with their case ("Rosa" the person, not "rosa" the colour),
an id in any case ("main_person", "MAIN_PERSON"). A further legacy card is covered with no change here: it is read like the others.

    python scripts/dev/person_names.py              # the dev tree's exported files on disk, against this data/
    python scripts/dev/person_names.py --export     # the export repo (sync_export --check-private runs it)

The few words that are also a technical or a scientist's term stay allowed in their own phrase only (TERMS): the
platform name "Darwin" of macOS (quoted, or a shell case label), a Darwin Core archive, the Darwin Goedel Machine,
the Wallace rule of melting temperatures, a film director in the interest catalogue. A name hidden in an encoding
counts too (encoded()): a list of code points (chr), \\x / \\u escapes, a base64 token, a name written backwards.
Read-only: the cards are only read.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import sys
from pathlib import Path

GREETINGS = {"ehi", "hey", "ehy", "ok", "okay", "ciao", "hi", "hello", "hallo", "hola", "salut", "oi", "ei"}
TERMS = re.compile(r"[\"']Darwin[\"']|^\s*Darwin\)|Darwin Core|Darwin G[öo]del Machine|Wallace rule|Wallace 2\(A\+T\)"
                   r"|Alfred Hitchcock")
PROJECT_DIR = Path(__file__).resolve().parents[2]
TEXT = re.compile(r"\.(?:py|md|txt|json|ya?ml|js|mjs|ts|html|css|toml|ini|cfg|sh|ps1|cmd|command|desktop)$")


def cards(data: Path) -> list[dict]:
    """Every person.json under <data>/accounts (accounts_folder.roots; unreadable ones skipped)."""
    if str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))
    from engine.core import accounts_folder

    found = []
    for path in sorted(path for root in accounts_folder.roots(data) for path in root.rglob("person.json")):
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(card, dict):
            found.append(card)
    return found


def words(data: Path) -> tuple[set[str], set[str]]:
    """(names matched with their case, ids matched in any case) of every card."""
    names: set[str] = set()
    ids: set[str] = set()
    for card in cards(data):
        for key in ("first_name", "last_name"):
            names |= {part for part in str(card.get(key) or "").split() if len(part) >= 2}
        names |= {part for part in str(card.get("wake_word") or "").split()
                  if len(part) >= 2 and part.lower().strip(",!.") not in GREETINGS}
        if len(str(card.get("id") or "")) >= 2:
            ids.add(str(card["id"]).lower())
    return names, ids


def pattern(data: Path) -> re.Pattern | None:
    """One regex of every name and id, None when there is no card."""
    return pattern_of(*words(data))


def pattern_of(names: set[str], ids: set[str]) -> re.Pattern | None:
    parts = [re.escape(name) for name in sorted(names)]
    parts += [f"(?i:{re.escape(person_id)})" for person_id in sorted(ids)]
    return re.compile(r"(?<![\w])(?:" + "|".join(parts) + r")(?![\w])") if parts else None


CODES = re.compile(r"(?<![\w.])\d{2,5}(?:\s*,\s*\d{2,5}){1,}")          # 69, 118, 97 -> chr() of each
ESCAPES = re.compile(r"(?:\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}){2,}")
BASE64 = re.compile(r"(?<![\w+/])[A-Za-z0-9+/]{4,}={0,2}(?![\w+/=])")


def encoded(line: str) -> list[str]:
    """The texts a line may hide a name in: its code-point lists, its escapes, its base64 tokens."""
    texts = []
    for run in CODES.findall(line):
        try:
            texts.append("".join(chr(int(code)) for code in re.findall(r"\d+", run)))
        except (ValueError, OverflowError):
            continue
    for run in ESCAPES.findall(line):
        texts.append(run.encode("ascii").decode("unicode_escape", errors="ignore"))
    for token in BASE64.findall(line):
        if len(token) % 4 == 0 and len(token) >= 4:
            try:
                text = base64.b64decode(token, validate=True).decode("utf-8")
            except (binascii.Error, ValueError):
                continue
            if text.isprintable():
                texts.append(text)
    return texts


def hits(root: Path, paths: list[str], data: Path) -> list[str]:
    """"path:line: text" of the files' lines that name a person of data/ (TERMS left out)."""
    found = pattern(data)
    if found is None:
        return []
    names, ids = words(data)
    backwards = pattern_of({name for name in names if len(name) >= 3}, {pid for pid in ids if len(pid) >= 4})
    out = []
    for path in paths:
        if not TEXT.search(path):
            continue
        try:
            lines = (Path(root) / path).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(lines, 1):
            plain = TERMS.sub("", line)
            if found.search(plain):
                out.append(f"{path}:{number}: {line.strip()[:120]}")
            elif any(found.search(text) for text in encoded(plain)) or (backwards and backwards.search(plain[::-1])):
                out.append(f"{path}:{number}: encoded: {line.strip()[:110]}")
    return out


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sync_export import DEV, EXP, exported, git

    root = EXP if "--export" in sys.argv else DEV
    paths = [p for p in git("ls-files", "--cached", "--others", "--exclude-standard", cwd=root).splitlines()
             if exported(p)]
    found = hits(root, paths, DEV / "data")
    for hit in found:
        print("PERSON NAME?", hit)
    print(f"{len(found)} lines name a legacy profile" if found else "person names check clean")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
