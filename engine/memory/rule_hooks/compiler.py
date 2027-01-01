"""
A learned rule compiled to a hook (SG-5): "never run git push without asking" becomes an ask rule on `git push`,
"always add type hints to Python functions" a check of every written .py file, "every time you edit a file in src/,
run `pytest -q`" a project hook. No model call: the rule's words are read with the data of vocabulary.py, the user's
own words first (their literal text: a command, a folder), then the general wording the learner kept.

  compile_rule(rule, words, tool_names) -> Compilation(spec | None, reason)

The result is one of the closed set of spec.py or nothing: a rule that names no command, folder, tool or kind of file
that code can watch stays a sentence of the instructions, with the reason the interface shows (NOT_A_RULE,
ABOUT_ANSWERS, NO_ACTION). A command is never invented: a "run" hook carries the command the user wrote (quoted, or a
known program followed by its subcommands) or none, and then the user types it before the hook exists.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from engine.memory.correction_learner.generalise import STOPWORDS, fold
from engine.memory.rule_hooks import vocabulary as v
from engine.memory.rule_hooks.spec import (ABOUT_ANSWERS, ASK, DENY, EVENT_AFTER_EDIT, EVENT_BEFORE_FINISH, KIND_CHECK,
                                           KIND_GUARD, KIND_RUN, MAX_COMMAND, NO_ACTION, NOT_A_RULE, TARGET_COMMAND,
                                           TARGET_PATH, TARGET_TOOL, TARGET_WEB, TEXT_ABSENT, HookSpec, valid)

MAX_COMMAND_WORDS = 6
ARTICLES = frozenset("""the a an this that my your our il lo la i gli le l un una uno di del dello della dei degli delle
nella nel nei negli nelle in into inside dentro named called chiamata chiamato nominata de el los las du des der die das
den dem im o os as do da dos das""".split())
SLASH_WORDS = frozenset({"and/or", "e/o", "y/o", "et/ou", "und/oder", "ou/e"})
PATH_TOKEN = re.compile(r"(?<![\w/:])(~?/[\w.\-/]+|\.{1,2}/[\w.\-/]*|[\w.\-]+/[\w.\-/]*)")
TOOL_TOKEN = re.compile(r"\bmcp__[\w-]+|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
CALL_TOKEN = re.compile(r"(?<![\w.])([A-Za-z_][\w.]*\(\))")


@dataclass(frozen=True)
class Compilation:
    spec: HookSpec | None
    reason: str = ""                       # why the rule stays a sentence ("" when it compiled)


@dataclass
class _Text:
    """One wording of the rule: as written (case kept), folded for the patterns, its quoted parts."""
    raw: str
    folded: str
    quoted: list[str]

    def original(self, start: int, end: int) -> str:
        """The text at a span of the folded string, with its case when the folding kept the length."""
        return self.raw[start:end] if len(self.raw) == len(self.folded) else self.folded[start:end]


def compile_rule(rule: str, words: str = "", tool_names: Iterable[str] = ()) -> Compilation:
    """The hook a rule compiles to; the user's words are read first, then the rule as saved."""
    names = frozenset(tool_names)
    first: Compilation | None = None
    for text in dict.fromkeys(part.strip() for part in (words, rule) if part and part.strip()):
        found = _compile(_read(text), names)
        if found.spec is not None:
            return found
        first = first or found
    return first or Compilation(None, NOT_A_RULE)


# --------------------------------------------------------------------------- #
# One wording
# --------------------------------------------------------------------------- #

def _read(text: str) -> _Text:
    raw = " ".join(str(text).split())
    folded = fold(raw)
    folded = v.DOUBLE_NEGATIVE.sub(lambda m: "always" + " " * max(0, len(m.group(0)) - 6), folded)
    quoted = [next(group for group in match.groups() if group).strip() for match in v.QUOTED.finditer(raw)]
    return _Text(raw, folded, [item for item in quoted if item])


def _compile(text: _Text, names: frozenset[str]) -> Compilation:
    f = text.folded
    ask, never = v.ASK_FIRST.search(f), v.NEVER.search(f)
    every, finish, always = v.EVERY_TIME.search(f), v.BEFORE_FINISH.search(f), v.ALWAYS.search(f)
    if not (ask or never or every or finish or always):
        return Compilation(None, NOT_A_RULE)
    if not (ask or never) and (every or finish) and v.RUN_VERB.search(f):
        spec = _run(text, bool(finish))
        if spec is not None:
            return Compilation(spec)
    if not ask:
        spec = _check(text, bool(never))
        if spec is not None:
            return Compilation(spec)
    if ask or never:
        spec = _guard(text, ASK if ask else DENY, names)
        if spec is not None:
            return Compilation(spec)
    return Compilation(None, ABOUT_ANSWERS if v.ABOUT_ANSWERS.search(f) else NO_ACTION)


def _checked(spec: HookSpec) -> HookSpec | None:
    return spec if valid(spec) else None


# --------------------------------------------------------------------------- #
# The three kinds
# --------------------------------------------------------------------------- #

def _run(text: _Text, finish: bool) -> HookSpec | None:
    """"every time you edit X, run `cmd`" / "before you finish, run `cmd`" (the command only as the user wrote it)."""
    f = text.folded
    files, folder = _files(text), _folder(text)
    if not finish and not (v.EDIT_VERB.search(f) or v.FILE_NOUN.search(f) or files or folder):
        return None                                    # an action that is not an edit: nothing to hang it on
    verb = v.RUN_VERB.search(f)
    command = next((item for item in text.quoted
                    if item != folder and not _looks_like_path(item) and not _is_glob(item)), "")
    if not command and verb is not None:
        words = _program_words(text, verb.end(), free=True)
        command = " ".join(words) if words else ""
    return _checked(HookSpec(KIND_RUN, files=files, folder=folder, command=command[:MAX_COMMAND],
                             event=EVENT_BEFORE_FINISH if finish else EVENT_AFTER_EDIT))


def _check(text: _Text, never: bool) -> HookSpec | None:
    """Python functions with type hints / docstrings; a text never written in files of a kind."""
    f = text.folded
    files, folder = _files(text), _folder(text)
    checks = tuple(name for name, pattern in v.CHECKS if pattern.search(f))
    if checks and files in ("", "*.py"):
        return _checked(HookSpec(KIND_CHECK, checks=checks, files="*.py", folder=folder))
    if not never or not (files or v.CODE.search(f) or v.FILE_NOUN.search(f)):
        return None
    literal = next((item for item in text.quoted
                    if item != folder and not _is_glob(item) and not _command_words(item, text)), "")
    if not literal:
        call = CALL_TOKEN.search(text.raw)
        literal = call.group(1) if call else ""
    if not literal:
        return None
    return _checked(HookSpec(KIND_CHECK, checks=(TEXT_ABSENT,), text=literal, files=files or v.CODE_FILES,
                             folder=folder))


def _guard(text: _Text, effect: str, names: frozenset[str]) -> HookSpec | None:
    """Before a call: a command, a tool named by its name, a folder, a verb naming a command, the web."""
    f = text.folded
    words = next((found for item in text.quoted if (found := _command_words(item, text))), None) \
        or _program_words(text, 0) or None
    if words:
        return _command_guard(words, effect, names)
    tools = [name for name in dict.fromkeys(TOOL_TOKEN.findall(f)) if name in names]
    if tools:
        return _checked(HookSpec(KIND_GUARD, effect=effect, rules=tuple(tools[:4]), target=", ".join(tools[:4]),
                                 target_kind=TARGET_TOOL))
    folder = _folder(text)
    if folder:
        reads, writes = v.READ_VERB.search(f), v.EDIT_VERB.search(f)
        scopes = ("Read",) if reads and not writes else ("Edit",) if writes else ("Edit", "Read")
        specifier = _path_specifier(folder)
        return _checked(HookSpec(KIND_GUARD, effect=effect, rules=tuple(f"{scope}({specifier})" for scope in scopes),
                                 target=folder.rstrip("/") + "/", target_kind=TARGET_PATH))
    for pattern, verb_words in v.VERB_COMMANDS:
        if pattern.search(f):
            return _command_guard(list(verb_words), effect, names)
    if v.WEB.search(f):
        return _checked(HookSpec(KIND_GUARD, effect=effect, rules=v.WEB_RULES, target="web", target_kind=TARGET_WEB))
    return None


def _command_guard(words: list[str], effect: str, names: frozenset[str]) -> HookSpec | None:
    """The shell rule of a command, plus the dedicated tool of the same action (git push -> git_push)."""
    rules = [f"Bash({' '.join(words)}:*)"]
    if len(words) >= 2 and f"{words[0]}_{words[1]}" in names:
        rules.append(f"{words[0]}_{words[1]}")
    return _checked(HookSpec(KIND_GUARD, effect=effect, rules=tuple(rules), target=" ".join(words),
                             target_kind=TARGET_COMMAND))


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def _command_words(literal: str, text: _Text) -> list[str]:
    """A quoted part that is a command: it starts with a known program, or the rule says to run it (and it is not
    the folder the rule names)."""
    words = literal.split()[:MAX_COMMAND_WORDS]
    if not words or _is_glob(literal):
        return []
    if words[0].lower() in v.PROGRAMS:
        return words
    folder = v.FOLDER_NOUN.search(text.folded) and _looks_like_path(literal)
    return words if v.RUN_VERB.search(text.folded) and not folder else []


def _program_words(text: _Text, start: int, free: bool = False) -> list[str]:
    """
    A known program written without quotes (from `start` on), with the subcommands and flags that follow it; free: with
    every word up to the end of the clause (a command to run, "run ruff check src", shown to the user to confirm).
    """
    f = text.folded
    for match in re.finditer(r"(?<![\w/.-])([a-z][a-z0-9+-]*)(?![\w/-])(?!\.\w)", f[start:]):
        if match.group(1) not in v.PROGRAMS:
            continue
        words = [match.group(1)]
        offset = start + match.end(1)
        for token in list(re.finditer(r"\S+", f[offset:]))[:MAX_COMMAND_WORDS]:
            raw_word = token.group(0)
            word = raw_word.strip(",;:!?()") if not free else raw_word.rstrip(",;:!?)")
            word = word if word == "." else word.removesuffix(".")
            if not word or word in v.COMMAND_STOP or word in STOPWORDS and not free \
                    or not (free or word.startswith("-") or word in v.SUBCOMMANDS):
                break
            begin = offset + token.start() + token.group(0).index(word)
            words.append(text.original(begin, begin + len(word)))    # "-R" stays "-R"
            if free and raw_word != "." and raw_word.endswith((",", ";", ":", "!", "?", ".")):
                break                                                 # the end of the clause
        if len(words) == 1 and words[0] in v.SUBCOMMAND_PROGRAMS:
            verb = next((sub for pattern, sub in v.VERB_SUBCOMMANDS if pattern.search(f)), None)
            if verb is not None:
                words.append(verb)
        return words
    return []


# --------------------------------------------------------------------------- #
# Files and folders
# --------------------------------------------------------------------------- #

def _files(text: _Text) -> str:
    """The globs of the files the rule speaks of: quoted ones ("*.py"), else its languages ("" = any file)."""
    globs = [item for item in text.quoted if _is_glob(item)]
    globs = globs or [glob for pattern, glob in v.LANGUAGES if pattern.search(text.folded)]
    return ", ".join(dict.fromkeys(", ".join(globs).split(", "))) if globs else ""


def _is_glob(token: str) -> bool:
    return "*" in token and " " not in token.strip()


def _looks_like_path(token: str) -> bool:
    token = token.strip()
    if " " in token or "://" in token or token.lower() in SLASH_WORDS:
        return False
    return token.startswith(("/", "~/", "./", "../")) or token.endswith("/") or (
        "/" in token and all(len(part) >= 2 for part in token.strip("/").split("/")))


def _folder(text: _Text) -> str:
    """The folder the rule names: next to a folder noun (quoted or not), else a path written as one."""
    f = text.folded
    noun = v.FOLDER_NOUN.search(f)
    if noun is not None:
        after = f[noun.end():noun.end() + 80]
        for item in text.quoted:
            at = after.find(fold(item))
            if 0 <= at <= 25:
                return item.strip()
        named = _name_near(text, noun.end(), after) or _name_before(text, noun.start())
        if named:
            return named
    for item in text.quoted:
        if _looks_like_path(item):
            return item.strip()
    for match in PATH_TOKEN.finditer(text.raw):
        token = match.group(1).rstrip(".,;:")
        if _looks_like_path(token):
            return token
    return ""


def _folder_word(word: str) -> bool:
    return bool(word) and word not in ARTICLES and word not in STOPWORDS and word not in v.COMMAND_STOP


def _name_near(text: _Text, offset: int, after: str) -> str:
    """"the folder data", "la cartella dei dati": the first word after the noun that is not an article."""
    for token in re.finditer(r"[\w.~/-]+", after):
        word = token.group(0).strip(".")
        if word in ARTICLES:
            continue
        if not _folder_word(word):
            return ""
        begin = offset + token.start()
        return text.original(begin, begin + len(word)).rstrip("/") + "/"
    return ""


def _name_before(text: _Text, end: int) -> str:
    """"the data folder": the word right before the noun."""
    tokens = list(re.finditer(r"[\w.~/-]+", text.folded[max(0, end - 60):end]))
    if not tokens:
        return ""
    token = tokens[-1]
    word = token.group(0).strip(".")
    if not _folder_word(word) or v.EDIT_VERB.fullmatch(word) or v.READ_VERB.fullmatch(word):
        return ""
    begin = max(0, end - 60) + token.start()
    return text.original(begin, begin + len(word)).rstrip("/") + "/"


def _path_specifier(folder: str) -> str:
    """A permission-rule path for the folder and everything inside it ("//abs/**", "~/x/**", "x/**")."""
    path = folder.strip().rstrip("/")
    while path.endswith("/**"):
        path = path[:-3]
    if path.startswith("/"):
        return f"/{path}/**"
    if path.startswith("~/"):
        return f"{path}/**"
    return f"{path.removeprefix('./')}/**"
