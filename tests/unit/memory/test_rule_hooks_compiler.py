"""
Rules compiled to hooks (SG-5, engine/memory/rule_hooks/compiler.py): many phrasings in Italian and English (and a few
in the other languages of the markers), the ones code can check and the ones that stay a sentence with their reason;
a command is never invented; a stored spec is validated when read back; the in-process checks judge only what a write
changed.
"""

from __future__ import annotations

import pytest

from engine.memory.rule_hooks import checks
from engine.memory.rule_hooks.compiler import compile_rule
from engine.memory.rule_hooks.spec import (ABOUT_ANSWERS, NO_ACTION, NOT_A_RULE, HookSpec, spec_from)
from engine.security.permissions.permission_rules import parse_rule

TOOLS = frozenset({"git_push", "git_commit", "web_search", "fetch_webpage", "run_shell", "write_file", "remember"})


def spec(rule: str, words: str = "") -> dict:
    compiled = compile_rule(rule, words, TOOLS)
    assert compiled.spec is not None, (rule, compiled.reason)
    return compiled.spec.public()


# --------------------------------------------------------------------------- #
# Guards: a command, a tool, a folder, the web
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("rule, effect, rules", [
    ("Never run git push without asking", "ask", ["Bash(git push:*)", "git_push"]),
    ("non fare mai git push senza chiedermelo", "ask", ["Bash(git push:*)", "git_push"]),
    ("Non fare mai push senza il mio ok", "ask", ["Bash(git push:*)", "git_push"]),
    ("never push without asking me first", "ask", ["Bash(git push:*)", "git_push"]),
    ("Ask me before you run `git commit`", "ask", ["Bash(git commit:*)", "git_commit"]),
    ("chiedimi sempre prima di fare git commit", "ask", ["Bash(git commit:*)", "git_commit"]),
    ("D'ora in poi non usare mai sudo", "deny", ["Bash(sudo:*)"]),
    ("Never use sudo.", "deny", ["Bash(sudo:*)"]),
    ("never use rm -rf", "deny", ["Bash(rm -rf:*)"]),
    ("chmod -R is forbidden, never use it", "deny", ["Bash(chmod -R:*)"]),
    ("never install packages with pip", "deny", ["Bash(pip install:*)"]),
    ("non installare mai pacchetti con npm senza chiedere", "ask", ["Bash(npm install:*)"]),
    ("never run `docker system prune`", "deny", ["Bash(docker system prune:*)"]),
    ("non lanciare mai `./deploy.sh` senza chiedermelo", "ask", ["Bash(./deploy.sh:*)"]),
    ("Nunca hagas git push sin preguntarme", "ask", ["Bash(git push:*)", "git_push"]),
    ("Ne fais jamais de git push sans me demander", "ask", ["Bash(git push:*)", "git_push"]),
    ("Niemals git push ohne zu fragen", "ask", ["Bash(git push:*)", "git_push"]),
])
def test_commands_become_guards(rule, effect, rules):
    found = spec(rule)
    assert (found["kind"], found["effect"], found["rules"], found["target_kind"]) == ("guard", effect, rules, "command")


@pytest.mark.parametrize("rule, effect, rules, target", [
    ("never write to folder `data`", "deny", ["Edit(data/**)"], "data/"),
    ("non scrivere mai nella cartella /etc", "deny", ["Edit(//etc/**)"], "/etc/"),
    ("never touch the build folder", "deny", ["Edit(build/**)"], "build/"),
    ("Non modificare mai i file in ~/Documenti/tesi/ senza chiedermelo", "ask", ["Edit(~/Documenti/tesi/**)"],
     "~/Documenti/tesi/"),
    ("never read the folder secrets", "deny", ["Read(secrets/**)"], "secrets/"),
    ("non entrare mai nella cartella privata", "deny", ["Edit(privata/**)", "Read(privata/**)"], "privata/"),
    ("Don't ever edit files under vendor/", "deny", ["Edit(vendor/**)"], "vendor/"),
])
def test_folders_become_path_guards(rule, effect, rules, target):
    found = spec(rule)
    assert (found["kind"], found["effect"], found["rules"], found["target"]) == ("guard", effect, rules, target)
    assert found["target_kind"] == "path"


def test_tools_and_the_web_become_guards():
    assert spec("never use web_search")["rules"] == ["web_search"]
    assert spec("non usare mai fetch_webpage senza chiedere")["effect"] == "ask"
    web = spec("non cercare mai sul web senza chiedermelo")
    assert (web["rules"], web["effect"], web["target_kind"]) == (["WebSearch", "WebFetch"], "ask", "web")
    assert spec("never search the web")["rules"] == ["WebSearch", "WebFetch"]


def test_every_guard_is_a_valid_permission_rule():
    for rule in ("Never run git push without asking", "never write to folder `data`", "never use web_search",
                 "non scrivere mai nella cartella /etc", "never use rm -rf"):
        found = spec(rule)
        assert all(parse_rule(text, found["effect"], "learned rule") is not None for text in found["rules"])


# --------------------------------------------------------------------------- #
# Checks: Python functions, a text never written
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("rule, names", [
    ("Always add type hints and a docstring to Python functions", ["py_type_hints", "py_docstrings"]),
    ("metti sempre i type hint nelle funzioni Python", ["py_type_hints"]),
    ("ogni funzione deve avere la docstring", ["py_docstrings"]),
    ("Every Python function must have type annotations", ["py_type_hints"]),
    ("non dimenticare mai le docstring", ["py_docstrings"]),
    ("d'ora in poi scrivi sempre le annotazioni di tipo nel codice python", ["py_type_hints"]),
])
def test_python_conventions_become_checks(rule, names):
    found = spec(rule)
    assert (found["kind"], found["checks"], found["files"]) == ("check", names, "*.py")


@pytest.mark.parametrize("rule, text, files", [
    ("never use `print` in Python files", "print", "*.py"),
    ("non usare mai print() nel codice Python", "print()", "*.py"),
    ("never leave `console.log` in JavaScript files", "console.log", "*.js, *.mjs, *.cjs"),
    ("non scrivere mai `TODO` nel codice", "TODO", None),
])
def test_forbidden_text_becomes_a_check(rule, text, files):
    found = spec(rule)
    assert (found["kind"], found["checks"], found["text"]) == ("check", ["text_absent"], text)
    assert files is None or found["files"] == files


# --------------------------------------------------------------------------- #
# Runs: a command the user wrote, never one invented
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("rule, event, command, files, folder", [
    ("ogni volta che modifichi un file Python esegui `ruff check .`", "after_edit", "ruff check .", "*.py", ""),
    ("every time you edit a Python file run ruff check", "after_edit", "ruff check", "*.py", ""),
    ("before you finish, run `pytest -q`", "before_finish", "pytest -q", "", ""),
    ("prima di finire lancia sempre `make test`", "before_finish", "make test", "", ""),
    ("non dimenticare di lanciare `npm test` dopo ogni modifica", "after_edit", "npm test", "", ""),
    ("every time you create a file in src/, run the tests", "after_edit", "", "", "src/"),
    ("whenever you change a `*.ts` file, run `npx tsc --noEmit`", "after_edit", "npx tsc --noEmit", "*.ts", ""),
])
def test_commands_to_run_become_run_hooks(rule, event, command, files, folder):
    found = spec(rule)
    assert (found["kind"], found["event"], found["command"]) == ("run", event, command)
    assert (found["files"], found["folder"]) == (files, folder)


def test_a_run_hook_without_a_written_command_carries_none():
    """"run the tests" names no command: the user types it on the card, nothing is guessed."""
    assert spec("ogni volta che crei un file nella cartella src esegui i test")["command"] == ""


# --------------------------------------------------------------------------- #
# What stays a sentence, and why
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("rule, reason", [
    ("always answer in Italian", ABOUT_ANSWERS),
    ("rispondi sempre in modo breve", ABOUT_ANSWERS),
    ("never use emojis in your replies", ABOUT_ANSWERS),
    ("dammi sempre del tu", ABOUT_ANSWERS),
    ("Ricordati che il mio nome è Max", NOT_A_RULE),
    ("I prefer tea in the morning", NOT_A_RULE),
    ("In ogni scena 3D, tutti gli oggetti devono poggiare sul terreno.", NO_ACTION),
    ("always keep things simple", NO_ACTION),
    ("non essere mai pigro", NO_ACTION),
])
def test_rules_code_cannot_check_stay_sentences(rule, reason):
    compiled = compile_rule(rule, "", TOOLS)
    assert compiled.spec is None and compiled.reason == reason


def test_the_users_words_are_read_before_the_general_rule():
    """The general wording lost the command; the user's own words still carry it."""
    found = spec("Ask before publishing changes online.", "non fare mai git push senza chiedermelo")
    assert found["rules"][0] == "Bash(git push:*)"


def test_quoted_apostrophes_are_not_literals():
    assert compile_rule("D'ora in poi l'utente vuole risposte brevi", "", TOOLS).spec is None


# --------------------------------------------------------------------------- #
# Stored specs are validated
# --------------------------------------------------------------------------- #

def test_a_stored_spec_is_validated_when_read_back():
    good = spec("Never run git push without asking")
    assert spec_from(good) == HookSpec(**{**good, "rules": tuple(good["rules"]), "checks": ()})
    assert spec_from({**good, "kind": "shell"}) is None
    assert spec_from({**good, "effect": "allow"}) is None                     # a learned rule never allows
    assert spec_from({"kind": "check", "checks": ["rm_everything"]}) is None
    assert spec_from({"kind": "check", "checks": ["text_absent"], "text": ""}) is None
    assert spec_from({"kind": "run", "event": "on_boot", "command": "x"}) is None
    assert spec_from("not a dict") is None


# --------------------------------------------------------------------------- #
# The in-process checks
# --------------------------------------------------------------------------- #

BEFORE = '''def old(a, b):
    return a + b
'''
AFTER = BEFORE + '''

def new(x: int) -> int:
    return x


class Thing:
    def __init__(self, value: int):
        self.value = value

    def size(self, factor):
        """How big."""
        return self.value * factor
'''


def test_python_checks_judge_only_new_or_changed_functions():
    assert checks.problems(("py_type_hints",), AFTER, BEFORE) == ["functions without complete type hints: size (line 13)"]
    docstrings = checks.problems(("py_docstrings",), AFTER, BEFORE)
    assert docstrings == ["functions without a docstring: new (line 5), __init__ (line 10)"]
    assert "old (line 1)" in checks.problems(("py_type_hints",), AFTER, None)[0]       # no text before: all of it
    assert checks.problems(("py_type_hints",), "def broken(:\n", None) == []           # not Python: nothing said
    assert checks.problems(("py_type_hints",), AFTER, BEFORE, python=False) == []


def test_text_absent_judges_only_added_lines():
    before = "print('kept')\n"
    after = "print('kept')\nvalue = 1\nprint ('new')\nreprint(2)\n"
    assert checks.problems(("text_absent",), after, before, text="print()") == ['"print()" written on line 3']
    assert checks.problems(("text_absent",), "a TODO here\nTODOS\n", "", text="TODO") == ['"TODO" written on line 1']
    assert checks.problems(("text_absent",), "console.log(1)\n", None, text="console.log") == \
        ['"console.log" written on line 1']
