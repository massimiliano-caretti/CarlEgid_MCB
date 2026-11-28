"""
The engine restructure (I205), mechanically: plan, move, rewrite, fix up.

    python scripts/dev/restructure/restructure.py run     [--trailer T]   # every step below, one commit each
    python scripts/dev/restructure/restructure.py clean-caches            # cache-only folders left by other branches
    python scripts/dev/restructure/restructure.py plan    [--lock FILE]   # validate the map, write the lock (no change)
    python scripts/dev/restructure/restructure.py move    [--lock FILE]   # git mv every file, package markers
    python scripts/dev/restructure/restructure.py shims                   # entry-point shims (separate commit)
    python scripts/dev/restructure/restructure.py rewrite [--lock FILE]   # rewrite every reference to a moved module
    python scripts/dev/restructure/restructure.py fixups  [--lock FILE]   # the scripted manual edits (fixups.py)

Run from the repository root with a clean work tree. `plan` refuses to continue when a file under engine/ or tests/
has no rule (move_map.py / tests_map.py), when two files would land on the same path, or when a planned source is
missing. The lock (`old<TAB>new` per moved file, `old<TAB>-` per removed file) is what `move`, `rewrite`, `fixups`,
the verifier and the suite comparison read; it is written by `plan` and never edited by hand.

What `rewrite` changes (stdlib only: ast + tokenize, no regex on code outside tokens):
  * Python import statements: `import engine.a.b`, `from engine.a.b import x`, `from engine.a import b` when `b` is a
    moved module (split into one statement per new parent package, local names kept with `as`), bare imports of test
    helper modules (`from test_document_rag import x` -> `from tests.unit.knowledge.test_document_rag import x`);
  * dotted code references (`engine.a.b.f(...)`) and every dotted module path inside strings and comments
    (`mock.patch("engine.a.b.f")`, `monkeypatch.setattr("engine.a.b.f", ...)`, BUILTIN_MODULES, importlib strings,
    f-string prefixes such as f"engine.graphics.{name}");
  * file paths in strings, comments and documents (`engine/tools/sandbox.py`, `tests/test_x.py`, `engine/naval/`);
  * `Path(__file__)` anchors whose relation to their target changed (`.parents[N]`, `.parent`, `.with_name(...)`
    followed by constant `/ "segment"` parts), recomputed from the new location;
  * documents and configuration: *.md, *.yaml, *.yml, *.sh, *.toml, *.ini, *.cfg, *.txt, *.js (paths only) —
    except history (TODO.md, docs/*REVIEW*), translations and this folder.
The names in move_map.EXTERNAL_SHIMS keep their text mentions (scripts match processes by them) and get a shim.
"""

from __future__ import annotations

import argparse
import ast
import io
import os
import re
import subprocess
import sys
import textwrap
import tokenize
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import move_map  # noqa: E402
import tests_map  # noqa: E402

DEFAULT_LOCK = HERE / "move.lock.tsv"

TEXT_SUFFIXES = {".md", ".yaml", ".yml", ".sh", ".toml", ".ini", ".cfg", ".txt", ".ps1", ".bat", ".command"}
PATH_ONLY_SUFFIXES = {".js", ".mjs", ".ts", ".html", ".css", ".json"}
SKIP_PREFIXES = ("scripts/dev/restructure/", "docs/", "interface/i18n/", "interface/vendor/",
                 "integrations/vscode-carlegid/l10n/", "integrations/jetbrains-carlegid/", "data/")
SKIP_FILES = {"TODO.md"}
# Texts a model reads (playbooks, instruction packs, prompt fragments, data shipped inside engine/): their bytes never
# change in a move, even when they name a moved file (listed by `rewrite` for a separate, reviewed commit).
MODEL_FACING = (re.compile(r"(^|/)[\w-]*playbook[\w-]*\.md$"), re.compile(r"^config/instruction_packs/"),
                re.compile(r"^config/coding_prompt_fragments\.yaml$"), re.compile(r"^engine/.*\.(?!py$)\w+$"))
KEEP_DOCS = ("docs/DEVELOPMENT_RULES.md",)          # documents of docs/ that describe the CURRENT code
NO_INIT_PREFIXES = ("engine/sandbox/helpers", "tests/fixtures")

DOTTED_TEXT = re.compile(r"(?<![\w.])(?:engine|tests)(?:\.[A-Za-z_]\w*)+")
SLASHED_TEXT = re.compile(r"(?<![\w/.\-])(?:engine|tests)(?:/[A-Za-z_][\w\-]*)+(?:\.(?:py|md|json|jl|js|txt))?/?")
ANCHOR = re.compile(
    r"Path\(__file__\)(?P<resolve>\.resolve\(\))?"
    r"(?P<nav>(?:\.parent)+(?!s)|\.parents\[(?P<n>\d+)\]|\.with_name\((?P<q>[\"'])(?P<wn>[^\"']+)(?P=q)\))"
    r"(?P<segs>(?:\s*/\s*[\"'][^\"'\n]*[\"'])*)")
SEGMENT = re.compile(r"[\"']([^\"'\n]*)[\"']")
JOINED = re.compile(r"([\"'])(?:engine|tests)\1(?:\s*/\s*([\"'])[\w.\-]+\2)+")


# --------------------------------------------------------------------------------------------------------------
# plan

def git(*args: str, check: bool = True) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=check).stdout


def tracked() -> list[str]:
    return [line for line in git("ls-files").splitlines() if line]


def domain_dirs() -> dict[str, str]:
    """Words that name a domain in test file names -> the domain folder."""
    words = {}
    for name, spec in move_map.DOMAINS.items():
        target = move_map.domain_dir(name)
        for word in (name, spec.folder, *spec.logic):
            if word:
                words[word] = target
    return words


def build_plan(files: list[str]) -> tuple[dict[str, str | None], list[str]]:
    engine, problems = move_map.resolve(files)
    problems = [f"UNMAPPED {path}" for path in problems]
    problems += [f"PLANNED SOURCE MISSING {path}" for path in move_map.planned_without_file(files)]
    tests, unmapped = tests_map.resolve(Path("."), files, engine, domain_dirs())
    problems += [f"UNMAPPED {path}" for path in unmapped]
    mapping: dict[str, str | None] = {**engine, **tests}
    seen: dict[str, str] = {}
    for old, new in mapping.items():
        if new is None:
            continue
        if new in seen:
            problems.append(f"COLLISION {seen[new]} and {old} -> {new}")
        seen[new] = old
        if new != old and new in set(files) and mapping.get(new, new) == new:
            problems.append(f"TARGET EXISTS {old} -> {new}")
    return mapping, problems


def write_lock(mapping: dict[str, str | None], lock: Path) -> None:
    lines = ["# old\tnew (generated by restructure.py plan; '-' = removed)"]
    lines += [f"{old}\t{new or '-'}" for old, new in sorted(mapping.items()) if new != old]
    lock.write_text("\n".join(lines) + "\n")


def read_lock(lock: Path) -> dict[str, str | None]:
    mapping: dict[str, str | None] = {}
    for line in lock.read_text().splitlines():
        if line and not line.startswith("#"):
            old, new = line.split("\t")
            mapping[old] = None if new == "-" else new
    return mapping


def cmd_plan(args: argparse.Namespace) -> int:
    files = tracked()
    mapping, problems = build_plan(files)
    for problem in problems:
        print(problem)
    moved = sum(1 for old, new in mapping.items() if new and new != old)
    print(f"files: {len(mapping)} mapped, {moved} moved, {sum(1 for new in mapping.values() if new is None)} removed, "
          f"{len(problems)} problem(s)")
    if problems:
        return 1
    write_lock(mapping, Path(args.lock))
    print(f"lock written: {args.lock}")
    return 0


# --------------------------------------------------------------------------------------------------------------
# move

def _needed_inits(new_paths: set[str]) -> list[str]:
    dirs = set()
    for path in new_paths:
        if path.endswith(".py") and path.startswith(("engine/", "tests/")):
            parent = Path(path).parent
            while str(parent) not in ("engine", "tests", "."):
                dirs.add(str(parent))
                parent = parent.parent
    dirs.add("tests")
    return sorted(d for d in dirs if not d.startswith(NO_INIT_PREFIXES) and f"{d}/__init__.py" not in new_paths)


def _init_text(directory: str) -> str:
    doc = move_map.NEW_PACKAGE_DOCS.get(directory)
    if not doc and directory.startswith("engine/domains/") and directory.count("/") == 2:
        doc = move_map.FAMILY_DOCS.get(directory.rsplit("/", 1)[1])
    if not doc and directory.startswith("engine/domains/") and directory.count("/") == 3:
        name = next((n for n in move_map.DOMAINS if move_map.domain_dir(n) == directory), directory.rsplit("/", 1)[1])
        doc = f"The {name} domain agent: agent.py (the declaration), playbook.md, tools.py."
    if not doc and directory.startswith("tests"):
        return ""
    text = textwrap.fill(doc or "Package marker.", width=116)
    return f'"""{text}"""\n' if "\n" not in text else f'"""\n{text}\n"""\n'


def _shim_text(old: str, new: str) -> str:
    package, _, leaf = new.rpartition(".")
    return (f'"""\nEntry point kept for `python -m {old}` (start scripts, autostart entries): the code is in {new}.\n'
            f"Run as a program it runs {new} as __main__ (same exit code); imported, it IS that module.\n"
            '"""\nimport sys\n\n'
            'if __name__ == "__main__":\n    import runpy\n\n'
            f'    runpy.run_module("{new}", run_name="__main__", alter_sys=True)\n'
            f"else:\n    from {package} import {leaf} as _moved\n\n    sys.modules[__name__] = _moved\n")


def cmd_move(args: argparse.Namespace) -> int:
    mapping = read_lock(Path(args.lock))
    if git("status", "--porcelain", "--untracked-files=no").strip():
        print("the work tree has changes: commit or stash them first")
        return 1
    moves = [(old, new) for old, new in sorted(mapping.items()) if new]
    olds = {old for old, _ in moves}
    # a target that is another file's source moves after that file (no cycles in the plan; checked here)
    pending = list(moves)
    ordered: list[tuple[str, str]] = []
    done: set[str] = set()
    while pending:
        progress = False
        for item in list(pending):
            old, new = item
            if new in olds and new not in done and new != old:
                continue
            ordered.append(item)
            done.add(old)
            pending.remove(item)
            progress = True
        if not progress:
            print("cycle among moves:", pending[:5])
            return 1
    for index, (old, new) in enumerate(ordered, 1):
        Path(new).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "mv", old, new], check=True)
        if index % 200 == 0:
            print(f"moved {index}/{len(ordered)}", flush=True)
    for old, new in mapping.items():
        if new is None:
            subprocess.run(["git", "rm", "-q", old], check=True)
    files = set(tracked())
    created = []
    for directory in _needed_inits(files):
        path = Path(directory) / "__init__.py"
        path.write_text(_init_text(directory))
        created.append(str(path))
    if created:
        subprocess.run(["git", "add", *created], check=True)
    _remove_empty_dirs(mapping)
    print(f"moved {len(ordered)} files, created {len(created)} package markers")
    return 0


def cmd_clean_caches(_args: argparse.Namespace) -> int:
    """Folders of engine/ and tests/ that hold no tracked file and only Python bytecode caches (left by an earlier
    run or another branch) are removed, so they do not look like packages. Any other untracked file is reported
    and kept (nothing a person wrote is ever deleted)."""
    tracked_dirs = set()
    for path in tracked():
        parts = path.split("/")
        tracked_dirs.update("/".join(parts[:end]) for end in range(1, len(parts)))
    removed, kept = 0, []
    for root in ("engine", "tests"):
        for directory, subdirs, names in sorted(os.walk(root), key=lambda item: -item[0].count(os.sep)):
            if directory in tracked_dirs or not Path(directory).exists():
                continue
            files = [Path(directory) / name for name in names]
            if all(path.suffix == ".pyc" and path.parent.name == "__pycache__" for path in files):
                for path in files:
                    path.unlink()
                if not any(Path(directory).iterdir()):
                    Path(directory).rmdir()
                    removed += 1
            else:
                kept += [str(path) for path in files if path.suffix != ".pyc"]
    for path in kept:
        print("UNTRACKED FILE KEPT", path)
    print(f"clean-caches: {removed} cache-only folders removed, {len(kept)} untracked files kept")
    return 0


COMMITS = {
    "move": "Structure (I205): move engine/ into 17 packages and tests/ into a mirror tree (git mv only)",
    "shims": "Structure (I205): entry-point shims engine.main and engine.launch",
    "rewrite": "Structure (I205): rewrite every reference to the moved modules (imports, patch targets, module "
               "strings, paths, anchors)",
    "fixups": "Structure (I205): scripted fixups (agent load order by name, sorted BUILTIN_MODULES, route inventory "
              "by area)",
}


def _commit(step: str, trailer: str) -> None:
    subprocess.run(["git", "add", "-A", "engine", "tests"], check=True)
    subprocess.run(["git", "add", "-u"], check=True)
    message = COMMITS[step] + (f"\n\n{trailer}" if trailer else "")
    subprocess.run(["git", "commit", "-q", "-m", message], check=True)


def cmd_run(args: argparse.Namespace) -> int:
    """The whole mechanical part, one commit per step: clean-caches, plan, move, shims, rewrite, fixups."""
    for step in (cmd_clean_caches, cmd_plan):
        if step(args):
            return 1
    if cmd_move(args):
        return 1
    subprocess.run(["git", "add", "-f", args.lock], check=True)
    _commit("move", args.trailer)
    cmd_shims(args)
    _commit("shims", args.trailer)
    cmd_rewrite(args)
    _commit("rewrite", args.trailer)
    failed = cmd_fixups(args)
    _commit("fixups", args.trailer)
    if failed:
        print("some fixups were not applied: see FIXUP NOT APPLIED above, fix by hand, commit, then verify")
    return failed


def cmd_shims(_args: argparse.Namespace) -> int:
    """The entry-point shims of move_map.EXTERNAL_SHIMS (a separate commit, so `git log --follow` sees the moves)."""
    created = []
    for old, new in move_map.EXTERNAL_SHIMS.items():
        path = Path(old.replace(".", "/") + ".py")
        path.write_text(_shim_text(old, new))
        created.append(str(path))
    subprocess.run(["git", "add", *created], check=True)
    print(f"shims: {', '.join(created)}")
    return 0


def _remove_empty_dirs(mapping: dict[str, str | None]) -> None:
    """Old directories left with nothing tracked: their __pycache__ (generated) and the empty folders go."""
    dirs = {str(Path(old).parent) for old in mapping}
    for directory in sorted(dirs, key=lambda d: -d.count("/")):
        path = Path(directory)
        if not path.is_dir():
            continue
        cache = path / "__pycache__"
        if cache.is_dir() and not git("ls-files", directory).strip():
            for item in cache.iterdir():
                if item.suffix == ".pyc":
                    item.unlink()
            if not any(cache.iterdir()):
                cache.rmdir()
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()


# --------------------------------------------------------------------------------------------------------------
# the reference model built from the lock

@dataclass
class Model:
    files: dict[str, str]                         # old path -> new path (every tracked file before the move)
    removed: set[str]
    modules: dict[str, str] = field(default_factory=dict)      # old dotted -> new dotted (modules and packages)
    bare: dict[str, str] = field(default_factory=dict)         # old top-level test module name -> new dotted
    dirs: dict[str, str | None] = field(default_factory=dict)  # old dir -> new dir (None = scattered and gone)
    keep: set[str] = field(default_factory=set)
    new_modules: set[str] = field(default_factory=set)        # dotted names that exist AFTER the move

    @classmethod
    def from_lock(cls, lock: dict[str, str | None], current: list[str]) -> "Model":
        new_to_old = {new: old for old, new in lock.items() if new}
        files: dict[str, str] = {}
        for path in current:
            files[new_to_old.get(path, path)] = path
        model = cls(files=files, removed={old for old, new in lock.items() if new is None})
        for old, new in files.items():
            if old.endswith(".py") and old.startswith(("engine/", "tests/")):
                old_dotted, new_dotted = _dotted(old), _dotted(new)
                model.modules[old_dotted] = new_dotted
                if old.startswith("tests/") and old.count("/") == 1 and "." in old_dotted:
                    model.bare[old_dotted.split(".", 1)[1]] = new_dotted
        for override_old, override_new in DIR_OVERRIDES.items():
            model.modules[override_old.replace("/", ".")] = override_new.replace("/", ".")
        model.dirs = _dir_map(files, model.removed)
        model.keep = set(move_map.EXTERNAL_SHIMS)
        model.new_modules = {_dotted(new) for new in files.values() if new.endswith(".py")}
        return model

    def module(self, dotted: str, text: bool) -> str | None:
        """New name of a dotted reference (module or attribute of a module), None when it does not change."""
        parts = dotted.split(".")
        newest = max((end for end in range(2, len(parts) + 1) if ".".join(parts[:end]) in self.new_modules),
                     default=0)
        for end in range(len(parts), 1, -1):
            prefix = ".".join(parts[:end])
            if prefix in self.modules:
                if newest > end:            # already a new name (rewrite runs twice: cherry-picked branches)
                    return None
                if text and prefix in self.keep:
                    return None
                new = ".".join([self.modules[prefix], *parts[end:]])
                return new if new != dotted else None
        return None

    def is_module(self, dotted: str) -> bool:
        return dotted in self.modules

    def path(self, old: str) -> str | None:
        """New path of an old file or directory path (longest known directory prefix)."""
        trailing = old.endswith("/")
        clean = old.rstrip("/")
        if clean in self.files:
            new = self.files[clean]
        elif clean in self.dirs:
            new = self.dirs[clean]
        else:
            parts = clean.split("/")
            new = None
            for end in range(len(parts) - 1, 0, -1):
                prefix = "/".join(parts[:end])
                if prefix in self.dirs and self.dirs[prefix] is not None:
                    candidate = "/".join([self.dirs[prefix], *parts[end:]])
                    new = candidate
                    break
                if prefix in self.files:
                    break
        if new is None or new == clean:
            return None
        return new + ("/" if trailing else "")


# directories that do not move uniformly but whose mentions have one obvious new home
DIR_OVERRIDES = {
    "engine/agents/domain": "engine/domains/framework",
    "engine/agents/domain/agents": "engine/domains",
}


def _dotted(path: str) -> str:
    dotted = path[:-3].replace("/", ".")
    return dotted[: -len(".__init__")] if dotted.endswith(".__init__") else dotted


def _dir_map(files: dict[str, str], removed: set[str]) -> dict[str, str | None]:
    """Old directory -> new directory when every file below it kept its relative path; else itself when the
    directory still holds files, else None."""
    below: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for old, new in files.items():
        parts = old.split("/")
        for end in range(1, len(parts)):
            below["/".join(parts[:end])].append((old, new))
    for old in removed:
        parts = old.split("/")
        for end in range(1, len(parts)):
            below.setdefault("/".join(parts[:end]), [])
    surviving = {str(Path(new).parent) for new in files.values()}
    surviving |= {"/".join(p.split("/")[:end]) for p in surviving for end in range(1, p.count("/") + 1)}
    result: dict[str, str | None] = {}
    for directory, items in below.items():
        targets = set()
        for old, new in items:
            relative = old[len(directory) + 1:]
            targets.add(new[: -len(relative) - 1] if new.endswith("/" + relative) else None)
        if len(targets) == 1 and None not in targets:
            result[directory] = targets.pop()
        else:
            result[directory] = directory if directory in surviving else None
    for override_old, override_new in DIR_OVERRIDES.items():
        result[override_old] = override_new
    return result


# --------------------------------------------------------------------------------------------------------------
# rewriting

@dataclass
class Report:
    changed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    prose: list[str] = field(default_factory=list)


def rewrite_text(text: str, model: Model, paths_only: bool = False, keep_text: bool = True) -> str:
    """Dotted module names and file paths in free text (strings, comments, documents)."""
    def dotted(match: re.Match) -> str:
        new = model.module(match.group(0), text=keep_text)
        return new or match.group(0)

    def slashed(match: re.Match) -> str:
        new = None if match.group(0) in move_map.EXAMPLE_PATHS else model.path(match.group(0))
        if new is None:
            return match.group(0)
        old_dotted = match.group(0).rstrip("/")
        if old_dotted.endswith(".py"):
            old_dotted = old_dotted[:-3]
        if keep_text and old_dotted.replace("/", ".") in model.keep:
            return match.group(0)
        return new

    if not paths_only:
        text = DOTTED_TEXT.sub(dotted, text)
    return SLASHED_TEXT.sub(slashed, text)


def _lines(source: str) -> list[str]:
    """Lines as the tokenizer and ast count them: split on "\\n" only (str.splitlines also splits on form feeds,
    \\x1c-\\x1e and \\u2028, which appear inside some string literals and would shift every offset after them)."""
    lines = source.split("\n")
    return [line + "\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])


def _line_offsets(source: str) -> list[int]:
    offsets = [0]
    for line in _lines(source):
        offsets.append(offsets[-1] + len(line))
    return offsets


def _import_edits(source: str, old_path: str, model: Model, report: Report) -> list[tuple[int, int, str]]:
    """Whole-statement replacements of `from X import ...` / `import X` statements that need restructuring."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        report.warnings.append(f"{old_path}: syntax error, imports not rewritten ({exc})")
        return []
    lines = _lines(source)
    offsets = _line_offsets(source)
    comments_at: dict[int, list[str]] = defaultdict(list)
    for token in _tokens(source):
        if token.type == tokenize.COMMENT:
            comments_at[token.start[0]].append(token.string)
    in_tests = old_path.startswith("tests/")
    edits = []
    for node in ast.walk(tree):
        statements = None
        if isinstance(node, ast.ImportFrom):
            statements = _rewrite_from(node, old_path, model, in_tests)
        elif isinstance(node, ast.Import) and in_tests:
            statements = _rewrite_bare_import(node, model)
        if statements is None:
            continue
        first, last = node.lineno - 1, node.end_lineno - 1
        prefix = lines[first][: _char_col(lines[first], node.col_offset)]
        suffix = lines[last][_char_col(lines[last], node.end_col_offset):]
        if prefix.strip() or (suffix.strip() and not suffix.strip().startswith("#")):
            report.warnings.append(f"{old_path}:{node.lineno}: import shares its line, rewrite it by hand")
            continue
        comments = [c for row in range(first + 1, last + 2) for c in comments_at.get(row, [])]
        rendered = []
        for statement in statements:
            statement_lines = statement.split("\n")
            if comments:                         # e.g. `# noqa: F401 (re-exported)` stays on every statement
                statement_lines[0] += "  " + "  ".join(comments)
            rendered += [prefix + line for line in statement_lines]
        span_text = "".join(lines[first:last + 1])
        edits.append((offsets[first], offsets[last + 1], "\n".join(rendered) + ("\n" if span_text.endswith("\n") else "")))
    return edits


def _char_col(line: str, byte_col: int) -> int:
    return len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="replace"))


def _tokens(text: str) -> list[tokenize.TokenInfo]:
    try:
        return list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return []


def _absolute(node: ast.ImportFrom, old_path: str) -> str | None:
    if not node.level:
        return node.module
    package = _dotted(old_path)
    if not old_path.endswith("__init__.py"):
        package = package.rsplit(".", 1)[0]
    for _ in range(node.level - 1):
        package = package.rsplit(".", 1)[0]
    return f"{package}.{node.module}" if node.module else package


def _rewrite_from(node: ast.ImportFrom, old_path: str, model: Model, in_tests: bool) -> list[str] | None:
    module = _absolute(node, old_path)
    if module is None:
        return None
    forced = bool(node.level) and model.files.get(old_path, old_path) != old_path
    if in_tests and not node.level and module.split(".")[0] in model.bare:
        module = "tests." + module                       # bare helper import: the old dotted name of the module
        forced = True
    if not (module in ("engine", "tests") or module.startswith(("engine.", "tests."))) and not forced:
        return None
    base_new = model.module(module, text=False) or module
    groups: dict[str, list[str]] = {}
    changed = forced       # a renamed base module alone is left to the token pass (formatting and comments kept)
    for alias in node.names:
        if alias.name == "*":
            groups.setdefault(base_new, []).append("*")
            continue
        full = f"{module}.{alias.name}"
        if full in model.new_modules and not model.is_module(full):
            groups.setdefault(module, []).append(alias.name if not alias.asname else f"{alias.name} as {alias.asname}")
            continue                                      # already a new module path
        if model.is_module(full):
            new_full = model.modules[full]
            parent, _, leaf = new_full.rpartition(".")
            bound = alias.asname or alias.name
            groups.setdefault(parent, []).append(leaf if leaf == bound else f"{leaf} as {bound}")
            if parent != base_new or leaf != alias.name:
                changed = True
        else:
            groups.setdefault(base_new, []).append(alias.name if not alias.asname else f"{alias.name} as {alias.asname}")
    if not changed:
        return None
    statements = []
    for parent, names in groups.items():
        statement = f"from {parent} import {', '.join(names)}"
        if len(statement) > 116 and len(names) > 1:
            statement = f"from {parent} import (\n" + "".join(f"    {name},\n" for name in names) + ")"
        statements.append(statement)
    return statements


def _rewrite_bare_import(node: ast.Import, model: Model) -> list[str] | None:
    if not any(alias.name.split(".")[0] in model.bare for alias in node.names):
        return None
    lines = []
    for alias in node.names:
        head = alias.name.split(".")[0]
        if head in model.bare:
            new = model.bare[head]
            parent, _, leaf = new.rpartition(".")
            lines.append(f"from {parent} import {leaf}" + (f" as {alias.asname}" if alias.asname and alias.asname != leaf
                                                           else ("" if leaf == head else f" as {head}")))
        else:
            lines.append(f"import {alias.name}" + (f" as {alias.asname}" if alias.asname else ""))
    return lines


def _token_edits(source: str, model: Model, skip: list[tuple[int, int]],
                 prose: list[str]) -> list[tuple[int, int, str]]:
    """Dotted chains in code (`engine.a.b.f`), module names / paths in comments, docstrings and code-like strings
    (no whitespace: "engine.a.b", "engine.a.b.f" patch targets, "engine/a/b.py", f-string prefixes)."""
    tokens = _tokens(source)
    offsets = _line_offsets(source)
    docstring_rows = _docstring_rows(source)
    edits = []

    def at(position: tuple[int, int]) -> int:
        return offsets[position[0] - 1] + position[1]

    def skipped(start: int) -> bool:
        return any(a <= start < b for a, b in skip)

    index = 0
    while index < len(tokens):
        token = tokens[index]
        start = at(token.start)
        if skipped(start):
            index += 1
            continue
        if token.type == tokenize.NAME and token.string in ("engine", "tests") and \
                (index == 0 or tokens[index - 1].string != "."):
            parts, end_index = [token.string], index
            while end_index + 2 < len(tokens) and tokens[end_index + 1].string == "." and \
                    tokens[end_index + 2].type == tokenize.NAME:
                parts.append(tokens[end_index + 2].string)
                end_index += 2
            if len(parts) > 1:
                new = model.module(".".join(parts), text=False)
                if new:
                    edits.append((start, at(tokens[end_index].end), new))
            index = end_index + 1
            continue
        if token.type in (tokenize.STRING, tokenize.COMMENT) or token.type == getattr(tokenize, "FSTRING_MIDDLE", -1):
            new_text = rewrite_text(token.string, model)
            if new_text != token.string:
                if token.type != tokenize.COMMENT and token.start[0] not in docstring_rows and \
                        re.search(r"\s", _inner(token.string)):
                    # prose that may reach a model or a user (a tool description, a result note, a message): its
                    # bytes never change in a move; a stale path in it is listed for a separate, reviewed commit
                    prose.append(f"{token.start[0]}: {token.string[:160]!r}")
                else:
                    edits.append((start, at(token.end), new_text))
        index += 1
    return edits


def _inner(literal: str) -> str:
    """The text of a string token without its prefix and quotes."""
    body = literal.lstrip("rRbBuUfF")
    for quote in ('"""', "'''", '"', "'"):
        if body.startswith(quote) and body.endswith(quote) and len(body) >= 2 * len(quote):
            return body[len(quote):-len(quote)]
    return body


def _docstring_rows(source: str) -> set[int]:
    rows: set[int] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return rows
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body and \
                isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and \
                isinstance(node.body[0].value.value, str):
            rows.update(range(node.body[0].lineno, node.body[0].end_lineno + 1))
    return rows


def _anchor_edits(source: str, old_path: str, new_path: str, model: Model,
                  report: Report) -> list[tuple[int, int, str]]:
    edits = []
    old_dir, new_dir = Path(old_path).parent, Path(new_path).parent
    offsets = _line_offsets(source)
    inert = [(offsets[t.start[0] - 1] + t.start[1], offsets[t.end[0] - 1] + t.end[1]) for t in _tokens(source)
             if t.type in (tokenize.STRING, tokenize.COMMENT) or t.type == getattr(tokenize, "FSTRING_MIDDLE", -1)]
    string_starts = {start for start, _ in inert}
    for match in JOINED.finditer(source):                  # ROOT / "engine" / "agent_helpers" / "x.py"
        if match.start() not in string_starts:
            continue
        parts = SEGMENT.findall(match.group(0))
        new = None if "/".join(parts) in move_map.EXAMPLE_PATHS else model.path("/".join(parts))
        if new:
            quote = match.group(0)[0]
            edits.append((match.start(), match.end(), " / ".join(f"{quote}{part}{quote}" for part in new.split("/"))))
            report.warnings.append(f"{new_path}: joined path {match.group(0)!r} -> {new!r}")
    for match in ANCHOR.finditer(source):
        if any(start <= match.start() < end for start, end in inert):
            continue                                       # code inside a string (a test's sample program)
        segments = SEGMENT.findall(match.group("segs") or "")
        if match.group("wn") is not None:
            base, segments = old_dir, [match.group("wn"), *segments]
        elif match.group("n") is not None:
            base = _up(old_dir, int(match.group("n")))
        else:
            base = _up(old_dir, match.group("nav").count(".parent") - 1)
        if base is None:
            continue
        target = Path(os.path.normpath(base.joinpath(*segments))) if segments else base
        old_target = str(target)
        new_target = model.path(old_target) or old_target
        if os.path.relpath(old_target, old_dir) == os.path.relpath(new_target, new_dir):
            continue                                                  # moved together: nothing to do
        expression = _anchor(new_dir, Path(new_target), bool(match.group("resolve")),
                             prefer_with_name=match.group("wn") is not None)
        edits.append((match.start(), match.end(), expression))
        report.warnings.append(f"{new_path}: anchor {match.group(0)!r} -> {expression!r}")
    return edits


def _up(directory: Path, levels: int) -> Path | None:
    for _ in range(levels):
        if str(directory) in ("", "."):
            return None
        directory = directory.parent
    return directory


def _anchor(new_dir: Path, target: Path, resolve: bool, prefer_with_name: bool) -> str:
    head = "Path(__file__)" + (".resolve()" if resolve else "")
    if prefer_with_name and target.parent == new_dir:
        return f'{head}.with_name("{target.name}")'
    own = () if str(new_dir) == "." else new_dir.parts
    parts = () if str(target) == "." else target.parts
    common = 0
    while common < min(len(own), len(parts)) and own[common] == parts[common]:
        common += 1
    expression = f"{head}.parents[{len(own) - common}]"
    return expression + "".join(f' / "{part}"' for part in parts[common:])


def _apply(source: str, edits: list[tuple[int, int, str]]) -> str:
    edits = sorted(edits, key=lambda e: (e[0], -e[1]))
    out, cursor = [], 0
    for start, end, text in edits:
        if start < cursor:
            continue                                                   # overlapping: the earlier one wins
        out.append(source[cursor:start])
        out.append(text)
        cursor = end
    out.append(source[cursor:])
    return "".join(out)


def rewrite_python(source: str, old_path: str, new_path: str, model: Model, report: Report) -> str:
    import_edits = _import_edits(source, old_path, model, report)
    skip = [(start, end) for start, end, _ in import_edits]
    anchor_edits = _anchor_edits(source, old_path, new_path, model, report)
    skip += [(start, end) for start, end, _ in anchor_edits]
    prose: list[str] = []
    token_edits = _token_edits(source, model, skip, prose)
    report.prose += [f"{new_path}:{item}" for item in prose]
    return _apply(source, import_edits + anchor_edits + token_edits)


def _selected(path: str) -> str | None:
    """'py', 'text', 'paths' or None (not rewritten)."""
    if path in SKIP_FILES or (path.startswith(SKIP_PREFIXES) and not path.startswith(KEEP_DOCS)):
        return None
    if any(pattern.search(path) for pattern in MODEL_FACING):
        return "model"
    suffix = Path(path).suffix
    if suffix == ".py":
        return "py"
    if suffix in TEXT_SUFFIXES or Path(path).name in ("pytest.ini", ".gitignore", "Makefile"):
        return "text"
    if suffix in PATH_ONLY_SUFFIXES:
        return "paths"
    return None


def cmd_rewrite(args: argparse.Namespace) -> int:
    lock = read_lock(Path(args.lock))
    current = tracked()
    model = Model.from_lock(lock, current)
    new_to_old = {new: old for old, new in model.files.items()}
    report = Report()
    only = set(getattr(args, "only", None) or [])
    for path in current:
        if only and path not in only:
            continue
        kind = _selected(path)
        if kind is None or not Path(path).is_file():
            continue
        if kind == "model":
            try:
                text = Path(path).read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if rewrite_text(text, model) != text:
                report.prose.append(f"{path}: model-facing text names moved paths (left unchanged)")
            continue
        try:
            source = Path(path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if kind == "py":
            new = rewrite_python(source, new_to_old.get(path, path), path, model, report)
        else:
            new = rewrite_text(source, model, paths_only=(kind == "paths"))
        if new != source:
            Path(path).write_text(new, encoding="utf-8")
            report.changed.append(path)
    for warning in report.warnings:
        print("NOTE", warning)
    for item in report.prose:
        print("PROSE LEFT UNCHANGED", item)
    print(f"rewritten: {len(report.changed)} files, {len(report.warnings)} notes, {len(report.prose)} prose strings "
          f"left unchanged (stale paths in model / user facing text: fix them in a separate reviewed commit)")
    return 0


def cmd_fixups(args: argparse.Namespace) -> int:
    import fixups
    lock = read_lock(Path(args.lock))
    return fixups.apply(lock)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Engine restructure (I205).")
    commands = {"run": cmd_run, "clean-caches": cmd_clean_caches, "plan": cmd_plan, "move": cmd_move,
                "shims": cmd_shims, "rewrite": cmd_rewrite, "fixups": cmd_fixups}
    parser.add_argument("command", choices=tuple(commands))
    parser.add_argument("--lock", default=str(DEFAULT_LOCK))
    parser.add_argument("--trailer", default="", help="run: a trailer line for the commit messages")
    parser.add_argument("--only", nargs="*", help="rewrite: only these files (code cherry-picked from an old "
                                                    "branch onto the restructured tree)")
    args = parser.parse_args(argv)
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
