"""
Names and references of a request resolved BEFORE the turn (Intent Contract, deterministic, no model call).

  check_names          P7: files / functions / classes named in a coding request with an open project, looked up in
                       the repository index (never built here; without an index: a bounded file-name search). Found
                       ones become compact context refs ("`parse_date` = ledger/parsing.py:12"), missing ones with a
                       close match ONE unknown ("did you mean ...?"), missing ones without a close match a plain
                       remark ("not found in the project"), never a question.
  resolve_references   P12: "this function / questa funzione / this file / the previous error / l'errore di prima /
                       like yesterday / come ieri / this app / the file" resolved from the editor context (active file,
                       selection, function at the cursor), the recent messages of the chat (last error / traceback,
                       code, files, attachments), the open project; "yesterday / last time" only gets a pointer to
                       recall_context / search_conversations (no search now). Unresolved references become an unknown
                       only when the request cannot be done without them.

Everything returned is English model-facing text (it goes into the contract's single step note).
"""

from __future__ import annotations

import difflib
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from engine.agents.modes.requirements import files_in, prose_of
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

MAX_NAMES = 8                 # names of a request checked against the index
MAX_REFS = 6                  # context refs kept per request
CLOSE_CUTOFF = 0.8            # difflib ratio of a "did you mean" candidate
MAX_CANDIDATES = 20000        # indexed names compared with difflib (prefiltered by first letter and length)
SCAN_MAX_ENTRIES = 5000       # bounded file-name search without an index
SCAN_MAX_S = 0.3
REF_CHARS = 120
RECENT_MESSAGES = 12          # messages of the chat read for "the previous error", "this file"...
SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", "env", "dist", "build", "target", "vendor", "site-packages"}

DOING = ("modify", "create", "act_outside")


@dataclass
class Resolution:
    refs: list[str] = field(default_factory=list)          # "what X is" (compact), go to contract.context_refs
    unknowns: list[str] = field(default_factory=list)      # material: the request cannot be done without them
    anchors: int = 0                                       # concrete things the request names that exist

    def extend(self, other: "Resolution") -> None:
        for ref in other.refs:
            if ref not in self.refs:
                self.refs.append(ref)
        for unknown in other.unknowns:
            if unknown not in self.unknowns:
                self.unknowns.append(unknown)
        self.anchors += other.anchors


def _short(text: Any, limit: int = REF_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


# --------------------------------------------------------------------------- #
# P7: names of the request checked against the repository index
# --------------------------------------------------------------------------- #

# Identifier-like names: `backticked`, name(), snake_case, camelCase, PascalCase with an inner capital
_BACKTICK = re.compile(r"`([A-Za-z_][\w.]*)(?:\([^`]*\))?`")
_SYMBOL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\(\)|\b([a-z]+_[a-z0-9_]+|[a-z]+[A-Z]\w+|"
                     r"[A-Z][a-z]+[A-Z]\w+)\b")
# The name is being CREATED by the request ("add a function `square`", "create stats.py", "rename x to y"): not looked up
_NEW_NAME_BEFORE = re.compile(
    r"(?:\b(?:add|create|write|implement|define|introduce|generate|make|aggiungi|crea|scrivi|implementa|definisci|"
    r"genera|ajoute|crée|écris|añade|crea|escribe|füge|erstelle|schreib\w*|adicione|crie|escreva)\s+"
    r"(?:(?:a|an|the|new|un|una|uno|il|lo|la|nuov[oa]|une|le|ein|eine|einen|neue[nr]?|um|uma|o)\s+)*"
    r"(?:(?:\w+\s+){0,2}(?:function|method|class|helper|test|file|module|funzione|metodo|classe|modulo|fonction|"
    r"función|clase|funktion|methode|klasse|função)\s+)?(?:called\s+|named\s+|chiamat[oa]\s+|di nome\s+)?"
    r"|\b(?:a|an|new|another|una|un|uno|nuov[oa]|un'altra|un altro)\s+(?:\w+\s+){0,2}(?:function|method|class|helper|"
    r"test|funzione|metodo|classe)\s+(?:called\s+|named\s+|chiamat[oa]\s+|di nome\s+)?"
    r"|\b(?:called|named|chiamat[oa]|di nome)\s+"
    r"|\b(?:renam\w*|rinomin\w*)\b[^.;\n]{0,60}\b(?:to|into|as|in|come)\s+)[`'\"]?$",
    re.IGNORECASE)
_COMMON_WORDS = {"e_mail", "snake_case", "camel_case", "camelCase", "PascalCase", "to_do", "JavaScript", "TypeScript",
                 "GitHub", "GitLab", "YouTube", "WhatsApp", "LinkedIn", "PowerPoint", "iPhone", "macOS", "iOS", "PyPI",
                 "OpenAI", "ChatGPT", "VSCode", "PyCharm", "IntelliJ", "WebSocket", "PostgreSQL", "MySQL", "SQLite",
                 "MongoDB", "FastAPI", "NumPy", "SciPy", "PyTorch", "TensorFlow", "LaTeX", "DevOps", "OAuth"}


@dataclass
class _Mention:
    name: str
    kind: str                 # file | symbol
    start: int


def _is_new(prose: str, start: int) -> bool:
    sentence_start = max(prose.rfind(sep, 0, start) for sep in (".\n", ". ", "\n", ";")) + 1
    return bool(_NEW_NAME_BEFORE.search(prose[max(sentence_start, start - 120):start]))


def mentions(request: str) -> list[_Mention]:
    """Files and identifier-like names of the request's prose (code blocks are context, not names), in order."""
    prose = prose_of(request)
    found: list[_Mention] = []
    seen: set[str] = set()
    files = files_in(prose)
    for name in files:
        start = prose.find(name)
        if name not in seen and not _is_new(prose, start):
            found.append(_Mention(name, "file", start))
        seen.add(name)
    stems = {PurePosixPath(f).name.rsplit(".", 1)[0] for f in files}
    file_spans = [(m.start(), m.end()) for f in files for m in re.finditer(re.escape(f), prose)]
    candidates = [(m.group(1), m.start(1)) for m in _BACKTICK.finditer(prose)]
    candidates += [(m.group(1) or m.group(2), m.start()) for m in _SYMBOL.finditer(prose)]
    for name, start in sorted(candidates, key=lambda item: item[1]):
        if not name or len(name) < 3 or name in seen or name in _COMMON_WORDS:
            continue
        if any(a <= start < b for a, b in file_spans) or name in stems or files_in(name):
            continue                                  # part of a file name ("math_utils" of math_utils.py)
        seen.add(name)
        if _is_new(prose, start):
            continue
        found.append(_Mention(name, "symbol", start))
    return found[:MAX_NAMES]


class _ProjectNames:
    """What the project has: from the repository index when a complete build exists, else a bounded file listing."""

    def __init__(self, root: Path, index: Any = None):
        self.root = Path(root)
        self.index = index
        self._files: list[str] | None = None

    def files(self) -> list[str]:
        if self._files is None:
            if self.index is not None:
                try:
                    self._files = [row[0] for row in self.index.query("SELECT path FROM files")]
                except Exception as exc:
                    logger.debug("Indexed files not read: %s", exc)
            if self._files is None:
                self._files = scan_files(self.root)
        return self._files

    def find_file(self, mention: str) -> str | None:
        mention = _without_dot_slash(mention)
        try:
            if (self.root / mention).is_file():
                return mention
        except OSError:
            pass
        name = PurePosixPath(mention).name
        matches = [f for f in self.files() if f == mention or f.endswith("/" + mention)]
        if not matches and "/" not in mention:
            matches = [f for f in self.files() if PurePosixPath(f).name == name]
        if not matches and self.index is not None:     # data files are not indexed: one bounded listing
            matches = [f for f in scan_files(self.root) if f == mention or f.endswith("/" + mention)]
        return sorted(matches, key=len)[0] if matches else None

    def find_symbol(self, name: str) -> tuple[str, int] | None:
        if self.index is None:
            return None
        bare = name.rsplit(".", 1)[-1]
        try:
            rows = self.index.query(
                "SELECT f.path, s.line FROM symbols s JOIN files f ON f.id = s.file_id WHERE s.name = ? "
                "ORDER BY f.is_test, length(f.path), s.line LIMIT 1", (bare,))
            if rows:
                return rows[0][0], int(rows[0][1] or 1)
            rows = self.index.query("SELECT path FROM files WHERE stem = ? ORDER BY is_test, length(path) LIMIT 1",
                                    (bare,))
            if rows:
                return rows[0][0], 0
        except Exception as exc:
            logger.debug("Symbol lookup failed: %s", exc)
        return None

    def find_module(self, name: str) -> str | None:
        """The package folder or the module file called `name` ("ledger_report", "pkg.parsing"): the shortest path."""
        parts = tuple(name.split("."))
        found = set()
        for path in self.files():
            pure = PurePosixPath(path)
            folders = pure.parent.parts
            for end in range(len(parts), len(folders) + 1):
                if folders[end - len(parts):end] == parts:
                    found.add("/".join(folders[:end]) + "/")
            if (*folders, pure.stem)[-len(parts):] == parts:
                found.add(path)
        return min(found, key=lambda path: (path.count("/"), len(path), path)) if found else None

    def close_symbol(self, name: str) -> tuple[str, str, int] | None:
        """(name, path, line) of the indexed name closest to name (difflib), None below CLOSE_CUTOFF."""
        if self.index is None:
            return None
        bare = name.rsplit(".", 1)[-1]
        try:
            rows = self.index.query(
                "SELECT DISTINCT name FROM symbols WHERE name LIKE ? AND length(name) BETWEEN ? AND ? LIMIT ?",
                (bare[0] + "%", max(1, len(bare) - 3), len(bare) + 3, MAX_CANDIDATES))
            names = [row[0] for row in rows if row[0] != bare]
        except Exception as exc:
            logger.debug("Close names not read: %s", exc)
            return None
        best = difflib.get_close_matches(bare, names, n=1, cutoff=CLOSE_CUTOFF)
        if not best:
            return None
        where = self.find_symbol(best[0])
        return (best[0], where[0], where[1]) if where else None

    def close_file(self, mention: str) -> str | None:
        name = PurePosixPath(mention).name
        by_name: dict[str, str] = {}
        for path in self.files():
            by_name.setdefault(PurePosixPath(path).name, path)
        best = difflib.get_close_matches(name, list(by_name), n=1, cutoff=CLOSE_CUTOFF)
        return by_name[best[0]] if best else None


def _without_dot_slash(path: str) -> str:
    """Only the leading "./" prefixes removed: ".env" and ".github/x" keep their dot."""
    return re.sub(r"^(?:\./)+", "", path)


def scan_files(root: Path, max_entries: int = SCAN_MAX_ENTRIES, max_s: float = SCAN_MAX_S) -> list[str]:
    """Relative paths of the project's files (hidden and dependency folders skipped), bounded in count and time."""
    found: list[str] = []
    deadline = time.monotonic() + max_s
    try:
        for directory, subdirs, names in foreign_dirs.walk(root):
            subdirs[:] = sorted(d for d in subdirs if not d.startswith(".") and d not in SKIP_DIRS
                                and not d.endswith(".egg-info"))
            relative = Path(directory).relative_to(root).as_posix()
            for name in sorted(names):
                if name.startswith("."):
                    continue
                found.append(name if relative == "." else f"{relative}/{name}")
                if len(found) >= max_entries:
                    return found
            if time.monotonic() > deadline:
                break
    except (OSError, ValueError) as exc:
        logger.debug("Project files not listed: %s", exc)
    return found


def _index_of(root: Path) -> Any:
    try:
        from engine.coding.repo_index import existing_index
        return existing_index(root)                    # never builds
    except Exception as exc:
        logger.debug("Repository index not available: %s", exc)
        return None


def check_names(request: str, project_root: Path | str | None, index: Any = None) -> Resolution:
    """P7: the files / symbols named by a coding request, checked against the open project (see the module doc)."""
    result = Resolution()
    if project_root is None:
        return result
    root = Path(project_root)
    if not root.is_dir():
        return result
    names = mentions(request)
    if not names:
        return result
    project = _ProjectNames(root, index if index is not None else _index_of(root))
    did_you_mean: list[str] = []
    for mention in names:
        if mention.kind == "file":
            path = project.find_file(mention.name)
            if path is not None:
                result.anchors += 1
                if path != _without_dot_slash(mention.name):
                    result.refs.append(f"`{mention.name}` = {path}")
                continue
            close = project.close_file(mention.name)
            if close:
                did_you_mean.append(f"`{mention.name}` not found — did you mean `{close}`?")
            else:
                result.refs.append(f"`{mention.name}`: not found in the project")
            continue
        if project.index is None:
            continue                                   # no index: only file names are checked (bounded)
        where = project.find_symbol(mention.name)
        if where is not None:
            result.anchors += 1
            result.refs.append(f"`{mention.name}` = {where[0]}:{where[1]}" if where[1] else f"`{mention.name}` = {where[0]}")
            continue
        module = project.find_module(mention.name)      # `python -m ledger_report`: a package, not a symbol
        if module is not None:
            result.anchors += 1
            result.refs.append(f"`{mention.name}` = {module}")
            continue
        close = project.close_symbol(mention.name)
        if close:
            did_you_mean.append(f"`{mention.name}` not found — did you mean `{close[0]}` ({close[1]})?")
        elif "." not in mention.name:
            result.refs.append(f"`{mention.name}`: not found in the project")
    if did_you_mean:
        result.unknowns.append(" ".join(did_you_mean))   # ONE unknown, whatever the number of names
    result.refs = result.refs[:MAX_REFS]
    return result


# --------------------------------------------------------------------------- #
# P12: references to something outside the request
# --------------------------------------------------------------------------- #

CODE_REF = re.compile(
    r"\b(?:this|that|the selected|the current|the highlighted)\s+(function|method|class|file|code|snippet|module|"
    r"line|component|test)\b"
    r"|\b(?:questa|quella)\s+(funzione|classe|riga|linea|parte)\b|\b(?:questo|quel)\s+(metodo|file|codice|modulo|test|"
    r"componente|pezzo di codice|snippet)\b|\b(?:il codice|la funzione|il file|la classe)\s+(selezionat[oa]|corrente|aperto)\b"
    r"|\bla (selezione)\b|\bthe (selection)\b"
    r"|\b(?:cette|ce)\s+(fonction|classe|fichier|code)\b|\b(?:esta|este)\s+(función|clase|archivo|código)\b"
    r"|\b(?:diese[rns]?)\s+(funktion|klasse|datei|code)\b|\b(?:esta|este)\s+(função|classe|arquivo|código)\b",
    re.IGNORECASE)
_FILE_NOUNS = {"file", "module", "modulo", "fichier", "archivo", "datei", "arquivo", "aperto", "corrente"}
_FUNCTION_NOUNS = {"function", "method", "funzione", "metodo", "fonction", "función", "funktion", "função"}
_CLASS_NOUNS = {"class", "classe", "clase", "klasse", "component", "componente"}

ERROR_REF = re.compile(
    r"\b(?:the|that|this)\s+(?:previous|last|earlier|same|above|old)\s+(?:error|exception|traceback|failure|crash|"
    r"stack ?trace)\b|\bthe (?:error|exception|traceback|failure|crash)\s+(?:from\s+)?(?:before|earlier|above)\b"
    r"|\bthat (?:error|exception|traceback|crash|failure)\b|\bthe (?:error|exception) (?:i|we) (?:got|get|see|saw|had)\b"
    r"|\bthis (?:error|exception|traceback|crash)\b"
    r"|\bl'(?:errore|eccezione) (?:di prima|precedente|di sopra|di poco fa|di ieri|che (?:ho|vedo|mi d[àa]|ti ho)\w*)"
    r"|\bquell'(?:errore|eccezione)\b|\b(?:lo stesso|l'ultimo|questo|quest') ?(?:errore|eccezione)\b"
    r"|\bl'erreur (?:précédente|de tout à l'heure)\b|\bcette erreur\b|\bel error (?:anterior|de antes)\b|\beste error\b"
    r"|\bder (?:vorherige|letzte) fehler\b|\bdiesen? fehler\b|\bo erro (?:anterior|de antes)\b|\beste erro\b",
    re.IGNORECASE)
# "like yesterday": a past chat (pointer to the recall tools); "as we discussed": this chat first
PAST_REF = re.compile(
    r"\b(?:like|as)\s+(?:yesterday|last time|the other day|last week)\b|\bcome (?:ieri|l'altra volta|la volta scorsa|"
    r"l'ultima volta|la settimana scorsa|l'altro giorno)\b|\bcomme (?:hier|la dernière fois)\b|\bcomo (?:ayer|la última vez|"
    r"ontem|da última vez)\b|\bwie (?:gestern|letztes mal)\b",
    re.IGNORECASE)
DISCUSSED_REF = re.compile(
    r"\bas (?:we )?(?:discussed|agreed|decided|said)\b|\bas i (?:said|told you|mentioned|asked)\b|\blike we (?:said|discussed)\b"
    r"|\bcome (?:abbiamo |avevamo )?(?:detto|deciso|concordato|discusso|stabilito)\b|\bcome (?:ti )?(?:ho|avevo) "
    r"(?:detto|chiesto|scritto)\b|\bcome d'accordo\b|\bcomme (?:convenu|on a dit|discuté)\b|\bcomo (?:acordamos|dijimos|"
    r"combinamos|falamos)\b|\bwie (?:besprochen|vereinbart)\b",
    re.IGNORECASE)
PROJECT_REF = re.compile(
    r"\b(?:this|my|our)\s+(app|application|api|project|repo|repository|codebase|code base|website|site|service|server|"
    r"backend|frontend|program|script|bot)\b"
    r"|\b(?:questa|quest'|la mia|la nostra)\s*(app|applicazione|api)\b|\b(?:questo|il mio|il nostro)\s+(progetto|repo|"
    r"repository|codice|sito|servizio|server|backend|frontend|programma|script|bot)\b"
    r"|\b(?:ce|mon|notre|cette|ma)\s+(projet|application|appli|api|site)\b|\b(?:este|mi|nuestro|esta)\s+(proyecto|"
    r"aplicación|app|api|sitio)\b|\b(?:dieses|mein|meine|unser)\s+(projekt|app|api|repo)\b"
    r"|\b(?:este|meu|esta|minha)\s+(projeto|aplicativo|app|api|site)\b",
    re.IGNORECASE)
THE_FILE_REF = re.compile(
    r"\b(?:the|that)\s+(file|document|spreadsheet|csv|pdf|attachment)\b(?!\s+(?:named\s+|called\s+)?[`'\"]?[\w./-]+\.\w{1,5}\b)"
    r"(?!\s*(?:system|systems|name|names|format|formats|type|types|size|sizes|manager|explorer|path|paths|extension|"
    r"descriptor|handle|permissions?)\b)"
    r"|\b(?:il|del|nel|al|dal|sul|quel)\s+(file|documento|foglio|csv|pdf|allegato)\b(?!\s+[`'\"]?[\w./-]+\.\w{1,5}\b)"
    r"(?!\s*(?:system|di sistema|nome|formato|tipo)\b)"
    r"|\bl'(allegato)\b",
    re.IGNORECASE)
TRACEBACK = re.compile(r"Traceback \(most recent call last\)|^\s+File \".+\", line \d+|^\s*at .+:\d+:\d+|"
                       r"^\s*(?:[\w.]+(?:Error|Exception)|error(?:\[\w+\])?|fatal|panic):\s", re.MULTILINE | re.IGNORECASE)
ERROR_LINE = re.compile(r"^\s*((?:[\w.]+(?:Error|Exception|Warning)|error(?:\[\w+\])?|fatal|panic|FAILED|E\s)\b.*\S)\s*$",
                        re.MULTILINE)
# The request carries the error itself ("fix this error: ModuleNotFoundError: ...", a quoted message)
ERROR_IN_TEXT = re.compile(r"\b[A-Z]\w*(?:Error|Exception)\b|\b(?:error|errore|erreur|fehler|erro)\s*:\s*\S|[\"«“][^\"»”]{8,}[\"»”]")
URL = re.compile(r"https?://\S+")
CODE_IN_TEXT = re.compile(r"```|^(?:    |\t)\S|\bdef \w+\(|\bfunction \w+\(|\bclass \w+[:(]", re.MULTILINE)


def _first(pattern: re.Pattern, text: str) -> tuple[str, str] | None:
    """(the matched phrase, the noun group) of the first match."""
    match = pattern.search(text)
    if not match:
        return None
    noun = next((g for g in match.groups() if g), "") if match.groups() else ""
    return match.group(0).strip(), noun.lower()


def _relative(path: str, root: Path | None) -> str:
    if not path:
        return ""
    if root is not None:
        try:
            return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
        except (ValueError, OSError):
            pass
    return path


def _symbol_at(index: Any, relative: str, line: int, classes: bool = False) -> str:
    """Name of the innermost function (or class) of relative containing line, "" when unknown."""
    if index is None or not relative or not line:
        return ""
    kinds = ("class", "interface", "struct") if classes else ("function", "method")
    try:
        rows = index.query(
            "SELECT s.name, s.kind FROM symbols s JOIN files f ON f.id = s.file_id WHERE f.path = ? AND s.line <= ? "
            "AND s.end_line >= ? ORDER BY s.line DESC", (relative, int(line), int(line)))
    except Exception as exc:
        logger.debug("Symbol at the cursor not found: %s", exc)
        return ""
    return next((row[0] for row in rows if row[1] in kinds), "")


def _message_text(message: dict) -> str:
    return str(message.get("content") or "")


def last_error(messages: Iterable[dict]) -> str:
    """The last error of the recent messages (failed tool output, traceback, error line), newest first; "" if none."""
    for message in reversed(list(messages)):
        text = _message_text(message)
        failed = message.get("role") == "tool" and message.get("tool_ok") is False
        if not text.strip() or not (failed or TRACEBACK.search(text)):
            continue
        lines = ERROR_LINE.findall(text)
        line = lines[-1] if lines else next((ln for ln in reversed(text.splitlines()) if ln.strip()), "")
        source = f"output of {message.get('tool_name')}" if message.get("role") == "tool" and message.get("tool_name") \
            else ("your earlier message" if message.get("role") == "user" else "earlier in this chat")
        return f"{_short(line, 110)} ({source})"
    return ""


def _last_file(messages: Iterable[dict]) -> str:
    for message in reversed(list(messages)):
        for attachment in message.get("attachments") or []:
            name = (attachment or {}).get("name") or (attachment or {}).get("path")
            if name and (attachment or {}).get("kind") not in ("image",) and "path" in (attachment or {}):
                return f"{PurePosixPath(str(name)).name} (attached)"
        files = files_in(_message_text(message))
        if files:
            return f"{files[-1]} (named earlier in this chat)"
    return ""


@dataclass
class ReferenceContext:
    """What a reference can be resolved against (all optional)."""
    editor: Any = None                       # engine.integrations.editor_context.EditorContext (fresh) or None
    recent: list[dict] = field(default_factory=list)       # recent messages of the chat, oldest first, request excluded
    attachments: list[dict] = field(default_factory=list)  # attachments of the request itself
    project_root: Path | None = None
    index: Any = None                        # the repository index when it exists (never built here)
    action: str = "answer"
    has_earlier_chat: bool = False


def resolve_references(request: str, context: ReferenceContext) -> Resolution:
    """P12: references of the request resolved before the turn (see the module doc)."""
    result = Resolution()
    prose = prose_of(request)
    in_request_code = request.count("```") >= 2 or bool(CODE_IN_TEXT.search(request))
    named = bool(files_in(prose) or _BACKTICK.search(prose) or _SYMBOL.search(prose) or URL.search(prose))
    editor = context.editor
    root = Path(context.project_root) if context.project_root else None
    project_files: list[str] | None = None

    def files_of_project() -> list[str]:
        nonlocal project_files
        if project_files is None:
            project_files = scan_files(root, max_entries=200, max_s=0.1) if root is not None and root.is_dir() else []
        return project_files

    # ---- "this function / questa funzione / this file / the selection"
    code = _first(CODE_REF, prose)
    if code is not None:
        phrase, noun = code
        kind = "file" if noun in _FILE_NOUNS else "class" if noun in _CLASS_NOUNS else \
            "function" if noun in _FUNCTION_NOUNS else "code"
        ref = ""
        if editor is not None and getattr(editor, "file", ""):
            relative = _relative(editor.file, root)
            selection = getattr(editor, "selection", None) or {}
            start = int(selection.get("start_line") or 0)
            if kind == "file":
                ref = f"'{phrase}' = {relative} (active in the editor)"
            else:
                symbol = _symbol_at(context.index, relative, start, classes=kind == "class") if start else ""
                if symbol:
                    where = "selection" if str(selection.get("text") or "").strip() else "cursor"
                    ref = f"'{phrase}' = {relative}:{symbol} ({where} in the editor)"
                elif str(selection.get("text") or "").strip():
                    ref = f"'{phrase}' = {relative}:{start}-{selection.get('end_line') or start} (editor selection)"
                else:
                    ref = f"'{phrase}' = in {relative} (active in the editor; no selection)"
        elif in_request_code:
            ref = f"'{phrase}' = the code in the request"
        elif named:
            ref = ""                                   # the request names what it means
        elif context.has_earlier_chat and any(CODE_IN_TEXT.search(_message_text(m)) for m in context.recent[-6:]):
            ref = f"'{phrase}' = the code earlier in this chat"
        elif kind == "file" and _last_file(context.recent):
            ref = f"'{phrase}' = {_last_file(context.recent)}"
        elif root is not None and len([f for f in files_of_project() if not f.lower().endswith((".md", ".txt"))]) == 1:
            only = next(f for f in files_of_project() if not f.lower().endswith((".md", ".txt")))
            ref = f"'{phrase}' = {'' if kind == 'file' else 'in '}{only} (the only source file of the project)"
        else:
            what = {"file": "file", "class": "class", "function": "function"}.get(kind, "code")
            result.unknowns.append(f"which {what} '{phrase}' refers to (no editor selection and nothing named in "
                                   f"the request)")
        if ref:
            result.refs.append(_short(ref))

    # ---- "the previous error / l'errore di prima"
    error = _first(ERROR_REF, prose)
    if error is not None and not TRACEBACK.search(request) and not ERROR_IN_TEXT.search(prose) and not in_request_code:
        phrase = error[0]
        found = last_error(context.recent)
        if not found and editor is not None:
            problems = [d for d in getattr(editor, "diagnostics", None) or [] if str(d.get("severity", "")).lower()
                        .startswith("err")]
            if problems:
                first = problems[0]
                found = (f"{_relative(str(first.get('file', '')), root)}:{first.get('line')}: "
                         f"{_short(first.get('message'), 80)} (reported by the editor)")
        if found:
            result.refs.append(_short(f"'{phrase}' = {found}", REF_CHARS + 40))
        else:
            result.unknowns.append(f"which error '{phrase}' refers to (no error earlier in this chat; its message is "
                                   f"needed)")

    # ---- "like yesterday / come ieri": a past chat, a pointer only (nothing is searched now)
    past = _first(PAST_REF, prose)
    if past is not None:
        result.refs.append(f"'{past[0]}' = a past chat: recall_context / search_conversations can find it")
    discussed = _first(DISCUSSED_REF, prose)
    if discussed is not None:
        if context.has_earlier_chat:
            result.refs.append(f"'{discussed[0]}' = earlier in this chat")
        else:
            result.refs.append(f"'{discussed[0]}' = not in this chat: search_conversations can look in past chats")
            if not named and not in_request_code and not re.search(r"[\"'«“][^\"'»”]{2,}[\"'»”]", prose):
                result.unknowns.append(f"what '{discussed[0]}' refers to (nothing earlier in this chat)")

    # ---- "this app / my project / questo progetto"
    project = _first(PROJECT_REF, prose)
    if project is not None:
        phrase = project[0]
        if root is not None:
            result.refs.append(f"'{phrase}' = the open project ({root.name})")
        elif editor is not None and getattr(editor, "workspace", ""):
            result.refs.append(f"'{phrase}' = the editor's workspace ({PurePosixPath(str(editor.workspace)).name})")
        elif in_request_code or named or context.has_earlier_chat or context.attachments:
            pass                                       # the request or the chat carries it
        elif context.action in DOING:                  # a general question about "my app" can still be answered
            result.unknowns.append(f"which {project[1] or 'project'} '{phrase}' refers to (no project is open and no "
                                   f"code was given)")

    # ---- "the file / il file" without a name
    if code is None or code[1] not in _FILE_NOUNS:
        the_file = _first(THE_FILE_REF, prose)
        if the_file is not None and not files_in(prose):
            phrase = the_file[0]
            attached = [a for a in context.attachments if (a or {}).get("name") or (a or {}).get("path")]
            if attached:
                name = attached[0].get("name") or PurePosixPath(str(attached[0].get("path"))).name
                result.refs.append(_short(f"'{phrase}' = {name} (attached to the request)"))
            elif editor is not None and getattr(editor, "file", ""):
                result.refs.append(_short(f"'{phrase}' = {_relative(editor.file, root)} (active in the editor)"))
            elif context.has_earlier_chat and _last_file(context.recent):
                result.refs.append(_short(f"'{phrase}' = {_last_file(context.recent)}"))
            else:
                candidates = [f for f in files_of_project() if not PurePosixPath(f).name.lower().startswith("readme")]
                if len(candidates) == 1:
                    result.refs.append(_short(f"'{phrase}' = {candidates[0]} (the only file of the project)"))
                elif context.action not in DOING:
                    pass                               # a question about "the file" may well be a general one
                elif candidates and len(candidates) <= 6:
                    result.unknowns.append(_short(f"which file '{phrase}' is ({', '.join(candidates)})", 160))
                elif not candidates and root is None:
                    result.unknowns.append(f"which file '{phrase}' is (none attached, no project open)")
                # many candidates: the model looks for it (the project is the context)
    result.refs = result.refs[:MAX_REFS]
    return result
