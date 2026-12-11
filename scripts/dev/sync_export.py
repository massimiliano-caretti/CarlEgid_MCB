"""Copy the app files of the dev repo (committed content at HEAD) into the export repo, by the allowlist.

    python scripts/dev/sync_export.py <base-commit>     # only the files changed since <base-commit>
    python scripts/dev/sync_export.py --full            # the whole allowlisted tree, deleting what dev no longer has
    python scripts/dev/sync_export.py --check-private   # last step, before the public commit: the PRIVATE lines,
                                                        # the persons' real lives (private_text.py), the body's
                                                        # paths and the secrets (scripts/ci/check_privacy.py),
                                                        # the legacy profiles' names (person_names.py)

Then, in the export: scripts/dev/strip_planning_codes.py (comments and docstrings only, checked), and the export-only
edits of the previous public commit carried over with `git merge-file <new> <old dev, synced + stripped> <old public>`
(privacy edits of example strings, neutralised benchmark numbers), each merged .py checked against the dev AST.
Every sync also deletes the export's files that the allowlist now denies. --check-private lists the exported lines
that name the owner, his places or the internal evaluation (PRIVATE), or a planning code in a JSON file, and fails
while any is left. docs/openapi.json comes from dev docstrings: regenerate it IN THE EXPORT after the strip (its
recorder, tests/unit/api/test_openapi_contract.py --record, with the export first on sys.path). The export's
hand-written README.md and docs/manual/ get the registry's counts stamped in (doc_counts.py: domain agents, their
families, the specialists), and --check-private fails on a stale one.
"""
import re
import subprocess
import sys
from pathlib import Path

DEV = Path(__file__).resolve().parents[2]
EXP = DEV.parent / "CarlEgid_export"             # the clean export, a separate folder; never the dev repo itself
ALLOW = re.compile(r"^(TO_DO_INSTAL/|engine/|interface/|integrations/|config/|requirements/"
                   r"|scripts/launch/|scripts/install/"         # launchers and installers of every OS (+ windows/, macos/)
                   r"|scripts/training/train_lora\.py$"          # ml_train's LoRA
                   r"|docs/(openapi\.json|stream_events\.schema\.json)$"  # the public HTTP and stream contracts
                   r"|docs/INSTALL\.md$)")                      # every way to install (script, brew, winget, Docker)
DENY = re.compile(r"^(integrations/vscode-carlegid/test/|integrations/browser-carlegid/test/|integrations/python-client/tests/"
                  r"|engine/analytical_tools/|requirements/dev(\.lock)?\.txt$"
                  r"|engine/maintenance/evaluation/)"     # the launch plan's measurement (reads eval/, data/results)
                  r"|(^|/)[^/]*\.local\.(?!example\.)[^/]*$|(^|/)\.env($|\.)|(^|/)secrets?/")

# The internal evaluation's words, and the owner's private ones (his name, his places: config/private_words.local.txt,
# never versioned, one regular expression per line)
PRIVATE_WORDS = DEV / "config" / "private_words.local.txt"
_OWN = [line.strip() for line in (PRIVATE_WORDS.read_text(encoding="utf-8").splitlines()
                                  if PRIVATE_WORDS.is_file() else ()) if line.strip() and not line.startswith("#")]
PRIVATE = re.compile("|".join([r"wave[ -]?0", r"w0-pilot", r"co[_-]research", r"master plan", *_OWN]), re.I)
CODES = re.compile(r"\b(AR|TM|CN|PT|PD|GR)-?\d+\b|\(R\d+(\.\d+)?[),;:]")   # planning codes: strip_planning_codes
PRIVATE_DATA = {"engine/domains/engineering/architecture/loads.py"}   # region names of the Italian wind-zone table


def exported(path: str) -> bool:
    """True when a dev path belongs to the export."""
    return bool(ALLOW.match(path)) and not DENY.search(path)


def git(*args: str, cwd: Path = DEV) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def copy(path: str) -> None:
    data = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=DEV, capture_output=True, check=True).stdout
    target = EXP / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    mode = git("ls-files", "-s", path).split()[0]
    target.chmod(0o755 if mode == "100755" else 0o644)


def changes(base: str) -> list[tuple[str, str]]:
    """(status, path) of the allowlisted files: since <base>, or the whole tree with --full."""
    if base == "--full":
        dev = {p for p in git("ls-tree", "-r", "--name-only", "HEAD").splitlines() if exported(p)}
        exp = {p for p in git("ls-files", cwd=EXP).splitlines() if exported(p)}
        return [("M", p) for p in sorted(dev)] + [("D", p) for p in sorted(exp - dev)]
    out = git("diff", "--name-status", "--no-renames", f"{base}..HEAD")
    tracked = git("ls-files", cwd=EXP).splitlines()
    exp = set(tracked)
    # a file moved out of an allowed path (old path no longer allowed) still leaves the export
    changed = [(status, path) for status, path in (tuple(line.split("\t", 1)) for line in out.splitlines())
               if exported(path) or (status == "D" and path in exp)]
    denied = [("D", p) for p in tracked if ALLOW.match(p) and DENY.search(p)]
    allowed = exp | {p for _, p in changed}      # files newly allowed by the allowlist, never copied yet
    added = [("A", p) for p in git("ls-tree", "-r", "--name-only", "HEAD").splitlines()
             if exported(p) and p not in allowed and not (EXP / p).exists()]
    return changed + denied + added


def private_hits(paths: list[str]) -> list[str]:
    """"path:line: text" of the export's lines that PRIVATE matches (text files only)."""
    hits = []
    for path in paths:
        if path in PRIVATE_DATA:
            continue
        try:
            lines = (EXP / path).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        codes = path.endswith(".json")                        # generated from dev docstrings, never stripped
        hits += [f"{path}:{number}: {line.strip()[:120]}" for number, line in enumerate(lines, 1)
                 if PRIVATE.search(line) or (codes and CODES.search(line))]
    return hits


def check_private() -> None:
    paths = [p for p in git("ls-files", "--cached", "--others", "--exclude-standard", cwd=EXP).splitlines()
             if exported(p)]
    hits = private_hits(paths)
    for hit in hits:
        print("PRIVATE?", hit)
    # the persons' real lives (TODO_LIST R28.1): a real line of their talks or chats, an account's name
    from private_text import leaks

    lives = leaks(EXP, paths, DEV / "data")
    for hit in lives:
        print("PRIVATE TEXT?", hit)
    # the hardware body's paths, a tracked env file, a secret, the owner's e-mail (L6.2: scripts/ci/check_privacy.py)
    sys.path.insert(0, str(DEV / "scripts" / "ci"))
    from check_privacy import check

    leaks_found = check(EXP, email=git("config", "user.email").strip(), paths=paths)
    for hit in leaks_found:
        print("PRIVACY?", hit)
    # the legacy profiles belong to their users (the owner, 2026-11-18): no name or id of a person.json under data/
    from person_names import hits as person_hits

    named = person_hits(EXP, paths, DEV / "data")
    for hit in named:
        print("PERSON NAME?", hit)
    # the counts the hand-written README and manual state (domain agents, families, specialists): the registry's
    import doc_counts

    counts = doc_counts.report(doc_counts.export_docs(EXP), doc_counts.counts(), EXP)
    for hit in counts:
        print("STALE COUNT?", hit)
    found = len(hits) + len(lives) + len(leaks_found) + len(named) + len(counts)
    if found:
        sys.exit(f"{found} exported lines name private or internal words, quote a real life, carry a secret, name a "
                 "legacy profile or state a stale count: neutralise them (scripts/dev/private_text.py --disk, "
                 "scripts/dev/person_names.py and scripts/ci/check_privacy.py check the dev tree; a sync stamps the "
                 "counts, scripts/dev/doc_counts.py)")
    print("private check clean")


def main() -> None:
    if EXP.resolve() == DEV or not EXP.is_dir():         # a sync into itself would delete what the allowlist denies
        sys.exit(f"export folder {EXP} is the dev repo or does not exist: nothing done")
    if sys.argv[1] == "--check-private":
        return check_private()
    copied = removed = 0
    for status, path in changes(sys.argv[1]):
        target = EXP / path
        if status == "D":
            if target.exists():
                target.unlink()
                removed += 1
            continue
        copy(path)
        copied += 1
    settings = EXP / "config/settings.yaml"
    settings.write_text(settings.read_text().replace("#  CarlEgid_MCB - configuration", "#  CarlEgid - configuration", 1))
    for path, old, new in (
            ("engine/api/compat/responses.py", "see docs/CLIENTS.md", "see docs/manual/15-engine-api-and-headless-use.md"),
            ("engine/integrations/client_configs.py", "(docs/CLIENTS.md)", "(docs/manual/15-engine-api-and-headless-use.md)")):
        file = EXP / path
        if file.exists():
            file.write_text(file.read_text().replace(old, new))
    readme = EXP / "integrations/jetbrains-carlegid/README.md"
    if readme.exists():   # the export has no tests/: drop the paragraph about the static test
        readme.write_text(re.sub(r"## Checks without building\n.*?(?=\n## |\Z)", "", readme.read_text(), flags=re.S))
    import doc_counts                    # the README and manual are written by hand in the export: their counts

    stamped = doc_counts.stamp_tree(doc_counts.export_docs(EXP), doc_counts.counts())
    print("copied", copied, "removed", removed, "counts stamped in", stamped)


if __name__ == "__main__":
    main()
