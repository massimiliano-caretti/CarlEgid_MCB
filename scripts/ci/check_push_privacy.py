"""
The privacy check of every push (.githooks/pre-push): no personal data, chat or artifact ever reaches GitHub.

check_privacy.py reads the tracked files as they are on the disk; this reads what the push really sends: every file
version of every pushed commit (a file added by one commit and removed by the next is published all the same) and the
commit messages. A push is refused, whatever its branch, tag or remote, when a pushed commit carries:

  - a path of the hardware body, an env / secrets file, a nested repository (check_privacy.py's rules);
  - a path git is told to ignore (.gitignore, or this clone's own .git/info/exclude): added by force;
  - a path of private data whatever .gitignore says (PRIVATE_PATHS: data/, databases, logs, *.local.* settings, keys);
  - a secret outside scripts/ci/secret_baseline.json, or the owner's e-mail address;
  - one of the owner's private words (config/private_words.local.txt, never versioned; the author's public name and
    account, which every commit shows, do not count; without the file the push is refused);
  - a real line of a chat, a talk or a memory, or the name of an account or of a contact (scripts/dev/private_text.py);
  - the name of a local profile (scripts/dev/person_names.py);
  - a file identical to one of the private data folders: a generated image, a document, a recording.

Text that GitHub already has in the same file is not reported again. Nothing private is printed: only where it is and
a fingerprint. The private data folders are data/ of the main checkout and those of `git config --add privacy.data
<folder>`; words of `git config --add privacy.publicWord <word>` are never a private name.

    python scripts/ci/check_push_privacy.py                       # what a push of HEAD to origin would send
    python scripts/ci/check_push_privacy.py --pre-push <remote> <url> [--root DIR]      (the hook, refs on stdin)
    python scripts/ci/check_push_privacy.py --accept <fingerprint>    a false alarm, only with the owner's OK

Accepted fingerprints stay in this clone (.git/privacy_accepted). Exit 0 when nothing private is sent, 1 otherwise;
a check that cannot run refuses the push too.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
for _folder in (PROJECT / "scripts" / "dev", PROJECT / "scripts" / "ci", PROJECT):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

import check_privacy  # noqa: E402
import person_names  # noqa: E402
import private_text  # noqa: E402
from engine.coding.verification.security.secret_scan import scan_secrets  # noqa: E402

ZERO = "0" * 40
PRIVATE_PATHS = re.compile(r"^(data|persons|logs)/|\.(sqlite3?|db)(-wal|-shm|-journal)?$|\.(log|bak|pem|key)$"
                           r"|(^|/)[^/]*\.local\.(?!example\.)[^/]*$", re.IGNORECASE)
WORDS_FILE = "config/private_words.local.txt"
BASELINE = "scripts/ci/secret_baseline.json"
MIN_COPY_BYTES = 256                         # smaller files (empty, a marker, a one-line setting) are alike by chance
LONG_LINE = 2000                             # a longer line (a one-line catalogue, minified code) is read in its entries
ENTRY_END = re.compile(r'(?<=",)|(?<=;)|(?<=\})')
SKIPPED_DATA = {"backups", "node_modules", ".git", "000_ENGINE"}    # copies, packages and code inside a data folder


@dataclass
class Version:
    """One version of a file that the push sends (or a commit's message, under a made-up path)."""
    path: str
    blob: str
    data: bytes = b""
    published: set[str] = field(default_factory=set)      # the lines GitHub already has in this file
    lines: list[str] = field(default_factory=list)        # its text in pieces(), empty when it is not a text
    fresh: set[int] = field(default_factory=set)          # which of them (from 1) the push adds

    def only_fresh(self, around: int = 0) -> str:
        """The text with every other line left empty (the numbers stay), but `around` lines beside a fresh one."""
        kept = {number + step for number in self.fresh for step in range(-around, around + 1)}
        return "\n".join(line if number in kept else "" for number, line in enumerate(self.lines, 1))

    def place(self, number: int) -> int:
        """The line of the file that holds a piece."""
        return next(at for at, _, last in _spans(self.data.decode("utf-8", errors="replace")) if number <= last)


def _spans(text: str):
    """(line number, its pieces, the number of its last piece) of each line of a text."""
    last = 0
    for at, line in enumerate(text.splitlines(), 1):
        parts = [line] if len(line) <= LONG_LINE else [part for part in ENTRY_END.split(line) if part]
        last += len(parts)
        yield at, parts, last


def pieces(text: str) -> list[str]:
    """The lines of a text, a very long one in its entries: one changed word is not a megabyte to read again."""
    return [part for _, parts, _ in _spans(text) for part in parts]


def git(root: Path, *args: str, data: bytes | None = None, check: bool = True) -> bytes:
    done = subprocess.run(["git", *args], cwd=root, input=data, capture_output=True, timeout=300)
    if check and done.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()[:300]}")
    return done.stdout


def text_of(root: Path, *args: str) -> str:
    return git(root, *args, check=False).decode("utf-8", errors="replace").strip()


# --------------------------------------------------------------------------- what the push sends


def pushed_commits(root: Path, head: str, base: str, remote: str) -> list[str]:
    """The commits `remote` does not have: head's, without base's and without those of origin's and its own branches."""
    known = [f"--remotes={name}" for name in dict.fromkeys(("origin", remote)) if re.fullmatch(r"[\w.-]+", name)]
    if base and subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=root,
                               capture_output=True).returncode == 0:
        known.append(base)
    return git(root, "rev-list", f"{head}^{{commit}}", "--not", *known).decode().split()


def changed_versions(root: Path, commits: list[str]) -> tuple[list[Version], list[str]]:
    """(the file versions the commits add or change, the paths of nested repositories)."""
    if not commits:
        return [], []
    raw = git(root, "diff-tree", "--stdin", "-r", "-m", "--root", "--no-renames", "--raw", "-z", "--no-abbrev",
              "--diff-filter=AMT", data="\n".join(commits).encode() + b"\n")
    tokens = iter(raw.decode("utf-8", errors="surrogateescape").split("\0"))
    found: dict[tuple[str, str], Version] = {}
    nested = []
    for token in tokens:
        if not token.startswith(":"):
            continue                                       # a commit's id
        _, mode, _, blob, _ = token.split(" ", 4)
        path = next(tokens)
        if mode == "160000":
            nested.append(path)
        else:
            found[path, blob] = Version(path, blob)
    return list(found.values()), sorted(set(nested))


def read_objects(root: Path, names: list[str]) -> list[bytes | None]:
    """The contents of git objects, in order (None: there is no such object)."""
    if not names:
        return []
    raw = git(root, "cat-file", "--batch", data="\n".join(names).encode("utf-8", errors="surrogateescape") + b"\n")
    contents: list[bytes | None] = []
    at = 0
    for _ in names:
        end = raw.index(b"\n", at)
        header = raw[at:end]
        at = end + 1
        if header.endswith(b" missing"):
            contents.append(None)
            continue
        size = int(header.rsplit(b" ", 1)[1])
        contents.append(raw[at:at + size])
        at += size + 1
    return contents


def load(root: Path, versions: list[Version], base: str) -> None:
    """Each version's bytes, and the lines its file already has on GitHub."""
    for version, data in zip(versions, read_objects(root, [version.blob for version in versions])):
        version.data = data or b""
    if not base:
        return
    paths = sorted({version.path for version in versions if "\n" not in version.path})
    old = dict(zip(paths, read_objects(root, [f"{base}:{path}" for path in paths])))
    for version in versions:
        data = old.get(version.path)
        if data:
            version.published = {line.strip() for line in pieces(data.decode("utf-8", errors="replace"))}


def fresh_texts(versions: list[Version]) -> list[Version]:
    """The texts with a line that neither GitHub nor an earlier version in this push has, those lines marked."""
    seen: dict[str, set[str]] = {}
    for version in versions:
        if b"\0" in version.data[:8192]:
            continue
        version.lines = pieces(version.data.decode("utf-8", errors="replace"))
        known = seen.setdefault(version.path, set(version.published))
        version.fresh = {number for number, line in enumerate(version.lines, 1)
                         if line.strip() and line.strip() not in known}
        known |= {version.lines[number - 1].strip() for number in version.fresh}
    return [version for version in versions if version.fresh]


def messages(root: Path, commits: list[str], head: str) -> list[Version]:
    """The commits' messages (and an annotated tag's), as texts to read like the files."""
    found = [Version(f"commit {commit[:12]} message.txt", commit, body) for commit, body in
             zip(commits, (git(root, "log", "-1", "--format=%B", commit) for commit in commits))]
    if text_of(root, "cat-file", "-t", head) == "tag":
        found.append(Version(f"tag {head[:12]} message.txt", head, git(root, "cat-file", "tag", head)))
    return found


# --------------------------------------------------------------------------- the private side of this computer


def main_checkout(root: Path) -> Path:
    """The checkout that holds the clone's data (a push may leave from one of its worktrees)."""
    common = Path(text_of(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    return common.parent if common.name == ".git" else root


def data_folders(root: Path) -> list[Path]:
    listed = [Path(os.path.expanduser(line)) for line in text_of(root, "config", "--get-all", "privacy.data").splitlines()]
    for folder in listed:
        if not folder.is_dir():
            raise RuntimeError("a folder of `git config privacy.data` is not there: its texts cannot be compared")
    own = main_checkout(root) / "data"
    return [folder for folder in (own, *listed) if folder.is_dir()]


def owner_words(root: Path) -> list[re.Pattern]:
    path = main_checkout(root) / WORDS_FILE
    if not path.is_file():
        raise RuntimeError(f"{path} is missing: write there the owner's private words, one regular expression per line "
                           "(names, places, accounts); git ignores the file. Without it they cannot be looked for")
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [re.compile(line, re.IGNORECASE) for line in lines if line and not line.startswith("#")]


def public_identity(root: Path, head: str) -> re.Pattern | None:
    """What every pushed commit shows anyway: the author's name and address, the GitHub account."""
    shown = text_of(root, "log", "-1", "--format=%an%n%ae", f"{head}^{{commit}}").splitlines()
    shown = [value for value in shown if "@" not in value or value.endswith("@users.noreply.github.com")]
    account = re.search(r"[:/]([^/:]+)/[^/]+?/?$", text_of(root, "remote", "get-url", "origin"))
    if account and "github.com" in text_of(root, "remote", "get-url", "origin"):
        shown.append(account.group(1))
    parts = [re.escape(value) for value in sorted(set(filter(None, shown)), key=len, reverse=True)]
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


def profile_names(root: Path, folders: list[Path]) -> re.Pattern | None:
    """The names of the local profiles' cards (person.json), without the words declared public."""
    names: set[str] = set()
    for folder in folders:
        for current, subdirs, files in os.walk(folder):
            subdirs[:] = [name for name in subdirs if name not in SKIPPED_DATA]
            if "person.json" in files:
                try:
                    card = json.loads((Path(current) / "person.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                for key in ("first_name", "last_name"):
                    names |= {part for part in str(card.get(key) or "").split() if len(part) >= 3}
    names -= set(text_of(root, "config", "--get-all", "privacy.publicWord").splitlines())
    return person_names.pattern_of(names, set())


def private_copies(folders: list[Path], versions: list[Version]) -> list[Version]:
    """The versions whose bytes are those of a file in a private data folder."""
    by_size: dict[int, list[Version]] = {}
    for version in versions:
        if len(version.data) >= MIN_COPY_BYTES:
            by_size.setdefault(len(version.data), []).append(version)
    found: dict[int, Version] = {}
    for folder in folders if by_size else ():
        for current, subdirs, files in os.walk(folder):
            subdirs[:] = [name for name in subdirs if name not in SKIPPED_DATA]
            for name in files:
                path = Path(current) / name
                try:
                    alike = by_size.get(path.stat().st_size)
                    data = path.read_bytes() if alike else b""
                except OSError:
                    continue
                for version in alike or ():
                    if version.data == data:
                        found[id(version)] = version
    return list(found.values())


# --------------------------------------------------------------------------- the check


def path_problems(root: Path, versions: list[Version], nested: list[str]) -> list[str]:
    paths = sorted({version.path for version in versions} | set(nested))
    found = check_privacy.private_path_problems(paths) + check_privacy.env_file_problems(paths)
    found += [f"a nested repository is pushed: {path}" for path in nested]
    found += [f"a path of private data is pushed: {path}" for path in paths if PRIVATE_PATHS.search(path)]
    ignored = git(root, "check-ignore", "--no-index", "--stdin", "-z", check=False,
                  data="\0".join(paths).encode("utf-8", errors="surrogateescape")) if paths else b""
    found += [f"a path git is told to ignore is pushed: {path}"
              for path in ignored.decode("utf-8", errors="surrogateescape").split("\0") if path]
    return found


def line_print(path: str, line: str) -> str:
    return hashlib.sha1(f"{path}\0{line.strip()}".encode("utf-8", errors="replace")).hexdigest()[:12]


def text_problems(root: Path, head: str, texts: list[Version], folders: list[Path], accepted: set[str]) -> list[str]:
    """The private lines of the pushed texts: where and what kind, never the text."""
    baseline = check_privacy.load_baseline(PROJECT / BASELINE) | _baseline_of(root, head)
    email = check_privacy.owner_email(root).lower()
    email = "" if email.endswith("@users.noreply.github.com") else email
    words, identity, profiles = owner_words(root), public_identity(root, head), profile_names(root, folders)
    problems: list[str] = []
    seen: set[str] = set()

    def report(version: Version, number: int, kind: str) -> None:
        mark = line_print(version.path, version.lines[number - 1])
        if number in version.fresh and mark not in accepted and f"{mark}{kind}" not in seen:
            seen.add(f"{mark}{kind}")
            problems.append(f"{version.path}:{version.place(number)}: {kind} [{mark}]")

    for version in texts:
        for hit in scan_secrets(version.only_fresh(), version.path, allow_fixtures=False):
            if (version.path, hit.rule, hit.fingerprint) not in baseline and hit.fingerprint not in accepted:
                problems.append(f"{version.path}:{version.place(hit.line)}: secret, {hit.rule} ({hit.masked}) "
                                f"[{hit.fingerprint}]")
        for number in sorted(version.fresh):
            line = version.lines[number - 1]
            if email and email in line.lower():
                report(version, number, "the owner's e-mail address")
            shown = identity.sub("", line) if identity else line
            if any(word.search(shown) for word in words):
                report(version, number, "a private word of the owner")
            if profiles and profiles.search(person_names.TERMS.sub("", shown)):
                report(version, number, "the name of a local profile")
    for folder in folders:
        for version, number, kind in real_lines(texts, folder):
            report(version, number, kind)
    return problems


def _baseline_of(root: Path, head: str) -> set[tuple[str, str, str]]:
    """The accepted made-up secrets as the pushed commit lists them (reviewed with it)."""
    data = read_objects(root, [f"{head}^{{commit}}:{BASELINE}"])[0]
    try:
        return {(item["path"], item["rule"], item["fingerprint"]) for item in json.loads(data or b"{}").get("accepted", [])}
    except (ValueError, KeyError, TypeError):
        return set()


def real_lines(texts: list[Version], folder: Path) -> list[tuple[Version, int, str]]:
    """private_text's findings: (version, line, kind). A Python file is read whole (its docstrings are found by its
    syntax), another text only around its fresh lines (a quote may be wrapped)."""
    def read(path: str) -> str:
        version = texts[int(path.split("/", 1)[0])]
        return "\n".join(version.lines) if path.endswith(".py") else version.only_fresh(around=2)

    found = []
    paths = [f"{index}/{version.path}" for index, version in enumerate(texts)
             if not private_text.PROGRAM_TEXT.search(version.path)]       # the interface's own words are in every chat
    for hit in private_text.leaks(folder, paths, folder, read=read):
        version = texts[int(hit.split("/", 1)[0])]
        number, kind = hit[hit.index("/") + 1 + len(version.path) + 1:].split(":", 2)[:2]
        found.append((version, int(number), "a real line of a chat, a talk or a memory" if kind.strip() == "real line"
                      else "the name of an account or a contact"))
    return found


def accepted_marks(root: Path) -> set[str]:
    path = Path(text_of(root, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "privacy_accepted"
    return set(path.read_text(encoding="utf-8").split()) if path.is_file() else set()


def problems(root: Path, head: str, base: str = "", remote: str = "origin") -> list[str]:
    """Why pushing head to `remote`, which has base, would publish something private ([] = it would not)."""
    commits = pushed_commits(root, head, base, remote)
    versions, nested = changed_versions(root, commits)
    if not base:                                           # a new branch: compare with what origin's main shows
        base = text_of(root, "rev-parse", "--verify", "-q", "refs/remotes/origin/main")
    load(root, versions, base)
    folders = data_folders(root)
    accepted = accepted_marks(root)
    found = path_problems(root, versions, nested)
    texts = fresh_texts(versions + messages(root, commits, head))
    found += text_problems(root, head, texts, folders, accepted)
    found += [f"a copy of a private file is pushed: {version.path} [{version.blob[:12]}]"
              for version in private_copies(folders, versions) if version.blob[:12] not in accepted]
    return found


def pre_push(root: Path, remote: str, lines: list[str]) -> list[str]:
    """The hook: every pushed branch and tag, on every remote; a deletion sends nothing."""
    found = []
    for line in lines:
        parts = line.split()
        if len(parts) == 4 and parts[1] != ZERO:
            found += problems(root, parts[1], "" if parts[3] == ZERO else parts[3], remote)
    return list(dict.fromkeys(found))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that a push publishes nothing private.")
    parser.add_argument("--root", type=Path, default=PROJECT, help="the checkout the push leaves from")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--pre-push", nargs=2, metavar=("REMOTE", "URL"))
    parser.add_argument("--accept", nargs="+", metavar="FINGERPRINT", help="false alarms, reviewed with the owner")
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    start = time.monotonic()
    if arguments.accept:
        path = Path(text_of(root, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "privacy_accepted"
        with open(path, "a", encoding="utf-8") as kept:
            kept.write("".join(f"{mark}\n" for mark in arguments.accept))
        print(f"privacy: {len(arguments.accept)} fingerprint(s) accepted in this clone")
        return 0
    try:
        if arguments.pre_push:
            found = pre_push(root, arguments.pre_push[0], sys.stdin.read().splitlines())
        else:
            found = problems(root, git(root, "rev-parse", arguments.head).decode().strip())
    except Exception as error:                             # noqa: BLE001 -- a check that cannot run lets nothing out
        print(f"privacy: the check could not run, the push is refused: {error}", file=sys.stderr)
        return 1
    for problem in found:
        print(f"privacy: {problem}", file=sys.stderr)
    if found:
        print(f"privacy: the push is refused, {len(found)} private thing(s) would be published (docs/UPDATES.md, 'The "
              "privacy check'). Take them out of the commits, not only of the last one", file=sys.stderr)
        return 1
    print(f"privacy: nothing private in this push ({time.monotonic() - start:.1f} s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
