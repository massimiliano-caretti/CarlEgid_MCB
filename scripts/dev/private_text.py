"""
What of the persons' real lives would leave with the export (TODO_LIST R28.1; the owner, 2026-11-10: the corrections
of the synthetic persons go to GitHub, their talks never do). sync_export --check-private sees the owner's name and
places (PRIVATE); this sees the rest:

  - a REAL LINE: any run of SHINGLE words (lower case, punctuation left out) of an exported text file that is also
    in a real text of this machine: the persons' talks with each other, their PERSONAL chats (a coding chat carries
    the repository's own code), their memories, their dreams and their memories' gists. A docstring quoting "their
    talk of 9 November: ..." word for word is one. In a Python file only comments and docstrings are read (a string the
    program says, an introduction, is in the talks because the program said it). On the real side a line of code
    (CODE_LINE: pasted into a chat) is left out: code is no one's life.
  - a NAME: an account's or a contact's name (users.display_name, contacts.name of every database under data/) as a
    whole word; a name that is also a dictionary word ("prova", "Rosa") only quoted ("\"prova\"'s Alfred"). The
    default persons (persons.DEFAULTS, read from local data; person_names.py guards them) and the owner's name (PRIVATE's) are
    not counted here.

    python scripts/dev/private_text.py            # the dev tree's exported files at HEAD (what the next export carries)
    python scripts/dev/private_text.py --disk     # the same files as they are on disk, before a commit
    python scripts/dev/private_text.py --export [folder]   # the export repo (sync_export --check-private's)

Read-only: the databases are opened read-only, nothing is written. Exit 1 when anything is found.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

DEV = Path(__file__).resolve().parents[2]
DATA = DEV / "data"
SHINGLE = 8                                  # words in a row: shorter runs are common phrases ("mi fa molto piacere")
TEXT_FILES = re.compile(r"\.(?:py|md|txt|json|ya?ml|js|mjs|ts|html|css|toml|ini|cfg|sh|ps1)$")
WORD = re.compile(r"[a-zà-ÿ0-9]+(?:['’][a-zà-ÿ]+)?")
PROGRAM_TEXT = re.compile(r"^interface/i18n/")     # the interface's own words, shown in every chat: no one's life
MIND_KEYS = ("mind/imagination/dreams", "mind/memory/gists", "mind/memory/live")
PERSONAL = ("SELECT m.content FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE m.role IN ('user', 'assistant') AND COALESCE(c.code_folder, '') = '' "
            "AND m.conversation_id NOT IN (SELECT conversation_id FROM task_runs WHERE coding = 1)")
CODE_LINE = re.compile(r"[=(){}\[\]\\]|\b(?:def|class|import|return|lambda|self)\b|^\s*[#@]")


def _words(text: str) -> list[str]:
    return WORD.findall(str(text or "").lower())


def _shingles(words: list[str]) -> set[int]:
    return {hash(tuple(words[i:i + SHINGLE])) for i in range(len(words) - SHINGLE + 1)}


def _rows(database: Path, sql: str) -> list:
    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return []


def _strings(value, out: list[str]) -> None:
    """Every string of a JSON value long enough to be a sentence."""
    if isinstance(value, str):
        if len(value) >= 40:
            out.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            _strings(item, out)
    elif isinstance(value, list):
        for item in value:
            _strings(item, out)


def real_texts(data: Path) -> list[str]:
    """The real texts of this machine's persons and chats (see the module docstring)."""
    texts: list[str] = []
    for database in sorted(data.rglob("*.sqlite3")):
        if "backups" in database.parts or database.name.endswith(".before_rename.sqlite3"):
            continue
        texts += [row[0] for row in _rows(database, "SELECT text FROM lines") if row[0]]
        # the personal chats only: a coding chat carries the repository's own code and docs, which are no one's life
        texts += [row[0] for row in _rows(database, PERSONAL) if row[0]]
        texts += [row[0] for row in _rows(database, "SELECT content FROM memories") if row[0]]
        for key, value in _rows(database, "SELECT key, value FROM state"):
            if key in MIND_KEYS:
                try:
                    _strings(json.loads(value), texts)
                except (TypeError, ValueError):
                    continue
    return texts


def names(data: Path) -> list[str]:
    """The accounts' and contacts' names of every database under data/, but the framework's own persons."""
    found: set[str] = set()
    for database in sorted(data.rglob("*.sqlite3")):
        if "backups" in database.parts:
            continue
        for sql in ("SELECT display_name FROM users", "SELECT name FROM contacts"):
            found |= {" ".join(str(row[0]).split()) for row in _rows(database, sql) if row[0] and str(row[0]).strip()}
    try:
        sys.path.insert(0, str(DEV))
        from engine.core import persons

        shipped = {person["first_name"].lower() for person in persons.DEFAULTS.values()} | {
            f"{person['first_name']} {person['last_name']}".lower() for person in persons.DEFAULTS.values()}
    except Exception:                                  # noqa: BLE001 -- no engine on the path: count every name
        shipped = set()
    sys.path.insert(0, str(DEV / "scripts" / "dev"))
    from sync_export import PRIVATE

    return sorted(name for name in found if len(name) >= 3 and name.lower() not in shipped and not PRIVATE.search(name))


def _is_word(name: str) -> bool:
    try:
        from engine.assistant.style.italian_words import known

        return " " not in name and bool(known(name.lower()))
    except Exception:                                  # noqa: BLE001
        return False


def _prose_lines(source: str) -> dict[int, str]:
    """{line: its comment or docstring text} of a Python file: where a real line is QUOTED. A string the program
    says (a template, an introduction) may well be in the talks: the program said it there, no life left with it."""
    import io
    import tokenize

    found: dict[int, str] = {}
    previous = tokenize.NEWLINE
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                found[token.start[0]] = found.get(token.start[0], "") + " " + token.string
            elif token.type == tokenize.STRING and previous in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
                                                                 tokenize.NL, tokenize.ENCODING):
                for offset, part in enumerate(token.string.splitlines()):
                    found[token.start[0] + offset] = found.get(token.start[0] + offset, "") + " " + part
            if token.type not in (tokenize.COMMENT, tokenize.NL):
                previous = token.type
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return {number: line for number, line in enumerate(source.splitlines(), 1)}
    return found


def leaks(root: Path, paths: list[str], data: Path, read=None) -> list[str]:
    """"path:line: kind: text" of each real line or name the files would carry (`read(path)` gives a file's text;
    by default the file under `root`)."""
    real: set[int] = set()
    for text in real_texts(data):
        for piece in str(text).splitlines():
            if not CODE_LINE.search(piece):
                real |= _shingles(_words(piece))
    people = names(data)
    patterns = [(name, re.compile((r"[\"'“«]" + re.escape(name) + r"[\"'”»]") if _is_word(name) else
                                  (r"(?<![\w])" + re.escape(name) + r"(?![\w])"), 0 if _is_word(name) else re.I))
                for name in people]
    hits: list[str] = []
    for path in paths:
        if not TEXT_FILES.search(path) or PROGRAM_TEXT.search(path):
            continue
        try:
            text = read(path) if read else (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, subprocess.CalledProcessError):
            continue
        stream: list[tuple[str, int]] = []           # the prose words of the file in order, with their line
        prose = _prose_lines(text) if path.endswith(".py") else None
        for number, line in enumerate(text.splitlines(), 1):
            piece = line if prose is None else prose.get(number, "")
            if piece:
                stream += [(word, number) for word in _words(piece)]
            for name, pattern in patterns:
                if (path.endswith((".py", ".md")) or not _is_word(name)) and pattern.search(line):
                    hits.append(f"{path}:{number}: name {name!r}: {line.strip()[:100]}")
        lines = text.splitlines()
        reported: set[int] = set()
        for i in range(len(stream) - SHINGLE + 1):  # a quote wrapped over lines is one run of words
            if hash(tuple(word for word, _ in stream[i:i + SHINGLE])) in real:
                number = stream[i][1]
                if number not in reported:
                    reported.add(number)
                    hits.append(f"{path}:{number}: real line: {lines[number - 1].strip()[:110]}")
    return hits


def main() -> int:
    sys.path.insert(0, str(DEV / "scripts" / "dev"))
    from sync_export import EXP, exported, git

    if "--export" in sys.argv:
        after = sys.argv[sys.argv.index("--export") + 1:]
        export = Path(after[0]) if after else EXP      # another export folder (a worktree's EXP is its sibling)
        paths = [p for p in git("ls-files", "--cached", "--others", "--exclude-standard", cwd=export).splitlines()
                 if exported(p)]
        hits = leaks(export, paths, DATA)
    else:
        paths = [p for p in git("ls-tree", "-r", "--name-only", "HEAD").splitlines() if exported(p)]
        on_disk = "--disk" in sys.argv                 # the working tree as it is, before a commit
        hits = leaks(DEV, paths, DATA, read=None if on_disk else (lambda path: git("show", f"HEAD:{path}")))
    for hit in hits:
        print("PRIVATE TEXT?", hit)
    print(f"{len(hits)} lines carry a real line or a name" if hits else "private text check clean")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
