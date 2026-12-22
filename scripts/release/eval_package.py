"""
The reproducible evaluation package (TODO.md LAUNCH PLAN L8.3; eval/REPRODUCE.md "Build the package"): one archive a
third party reruns CarlEgid's measurements from, frozen at one commit.

    python scripts/release/eval_package.py --model qwen3:1.7b=sha256:<digest>          # HEAD, into dist/
    python scripts/release/eval_package.py --commit v1.619 --model M=DIGEST --out /tmp/pkg
    python scripts/release/eval_package.py --model qwen3:1.7b --read-models            # digests from `ollama show`
    python scripts/release/eval_package.py --verify dist/eval-package-1.619.tar.gz     # check a package's files

What goes in (`git archive` of the commit: committed files only, so never data/, CarlEgid_corpo/ or the local
settings; the build refuses any such path anyway): eval/ (the plans, the task and case sets, the public result
summaries, REPRODUCE.md), bench/suite_micro, bench/suite_v2, bench/heldout (the frozen held-out coding sets),
bench/rag_qa, every script REPRODUCE.md names and the
scripts and bench modules they import (followed through the imports; the engine itself is not packaged: a rerun
uses CarlEgid at the recorded commit), plus MANIFEST.json:

    commit, dirty         the full commit id; dirty = the working tree had uncommitted changes (NOT in the package)
    version               config/VERSION of the commit (G:001.0619 -> 1.619)
    plans                 {id: {file, digest, sha256}}: digest = engine/maintenance/evaluation/plans.digest, the one
                          every result's provenance stores (ledger.py), so a rerun is matched to the same plan
    requirements          {file: sha256} of requirements/ at the commit and requirements_digest, computed as the
                          ledger's environment()["requirements"]
    models                {name: digest}: --model NAME=DIGEST, or with --read-models the weights blob of
                          `ollama show --modelfile NAME` (read only: nothing is ever pulled)
    built_on              Python / OS / machine of the build
    files                 {path: sha256} of every other file in the archive (--verify checks them)

Output: <out>/eval-package-<version>.tar.gz (deterministic: the same commit and manifest give the same bytes) and
<out>/SHA256SUMS (its line replaced, other lines kept). Offline: nothing is fetched or uploaded. A dirty tree is
refused when the commit is HEAD, unless --allow-dirty.
"""

from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import io
import json
import platform
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.maintenance.evaluation import ledger, plans  # noqa: E402

SETS = ("eval", "bench/suite_micro", "bench/suite_v2", "bench/heldout", "bench/rag_qa")
PAGE = "eval/REPRODUCE.md"
SCRIPT = re.compile(r"python (?:-m pytest )?((?:scripts|bench|tests)/[\w/.-]+\.py)")
LOCAL = ("scripts/", "bench/", "tests/")              # the imports followed into the package (not the engine)
FORBIDDEN = re.compile(r"^(data/|CarlEgid_corpo/|config/settings\.local\.yaml$|\.env$)|(^|/)\.env$")
VERSION_FILE = re.compile(r"^G:(\d+)\.(\d+)$")
BLOB = re.compile(r"sha256[-:]([0-9a-f]{64})")
MANIFEST = "MANIFEST.json"


class PackageError(Exception):
    pass


def _git(tree: Path, *args: str, binary: bool = False):
    done = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, timeout=120)
    if done.returncode != 0:
        raise PackageError(f"git {' '.join(args[:2])}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout if binary else done.stdout.decode("utf-8", errors="replace")


def package_version(text: str) -> str:
    found = VERSION_FILE.match(text.strip())
    if not found:
        raise PackageError(f"config/VERSION is not G:NNN.NNNN: {text.strip()!r}")
    return f"{int(found.group(1))}.{int(found.group(2))}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- the files of the package

def _module_files(name: str, folder: str, level: int, known: set[str]) -> list[str]:
    """The committed files an import names, relative to the importing file's folder or to the root."""
    parts = name.split(".") if name else []
    bases = []
    if level:                                          # from . import x / from ..y import z
        base = folder.split("/") if folder else []
        bases.append("/".join(base[:len(base) - (level - 1)] if level > 1 else base))
    else:
        bases += [folder, ""]                          # a sibling (scripts import siblings by bare name), the root
    found = []
    for base in bases:
        stem = "/".join(p for p in (base, *parts) if p)
        for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
            if candidate in known:
                found.append(candidate)
                break
        if found:
            break
    return found


def local_imports(path: str, source: str, known: set[str]) -> list[str]:
    """The files under scripts/, bench/ or tests/ that `path` imports (any import, also inside functions)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    found: list[str] = []
    for node in ast.walk(tree):
        names: list[tuple[str, int]] = []
        if isinstance(node, ast.Import):
            names = [(alias.name, 0) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = [(module, node.level)] + [(f"{module}.{alias.name}" if module else alias.name, node.level)
                                               for alias in node.names]
        for name, level in names:
            for file in _module_files(name, folder, level, known):
                if file.startswith(LOCAL) and file not in found:
                    found.append(file)
    return found


def scripts_of(page: str, read, known: set[str]) -> list[str]:
    """The scripts the page names and, transitively, the local modules they import."""
    pending = [path for path in dict.fromkeys(SCRIPT.findall(page)) if path in known]
    seen: list[str] = []
    while pending:
        path = pending.pop(0)
        if path in seen:
            continue
        seen.append(path)
        pending += [file for file in local_imports(path, read(path), known) if file not in seen]
    return sorted(seen)


# --------------------------------------------------------------------------- the manifest

def model_digests(specs: list[str], read_models: bool, runner=subprocess.run) -> dict[str, str]:
    """{name: digest} from NAME=DIGEST; a bare NAME only with read_models, from `ollama show --modelfile` (no pull)."""
    models: dict[str, str] = {}
    for spec in specs:
        name, _, digest = spec.partition("=")
        if not name:
            raise PackageError(f"--model {spec!r}: NAME=DIGEST")
        if not digest:
            if not read_models:
                raise PackageError(f"--model {name}: give NAME=DIGEST, or add --read-models to read it from Ollama")
            done = runner(["ollama", "show", "--modelfile", name], capture_output=True, text=True, timeout=30)
            found = BLOB.search(done.stdout or "") if done.returncode == 0 else None
            if not found:
                raise PackageError(f"--model {name}: not installed in Ollama (nothing is pulled)")
            digest = f"sha256:{found.group(1)}"
        models[name] = digest
    return models


def manifest(commit: str, dirty: bool, version: str, members: dict[str, bytes], requirements: dict[str, bytes],
             models: dict[str, str]) -> dict:
    import yaml

    found_plans = {}
    for path in sorted(p for p in members if p.startswith("eval/plans/") and p.endswith(".yaml")):
        plan_id = path.rsplit("/", 1)[1][:-5]
        plan = yaml.safe_load(members[path].decode("utf-8"))
        problems = plans.problems(plan, plan_id)
        if problems:
            raise PackageError(f"plan {plan_id}: " + "; ".join(problems))
        found_plans[plan_id] = {"file": path, "digest": plans.digest(plan), "sha256": _sha256(members[path])}
    texts = sorted((name, data) for name, data in requirements.items() if name.endswith(".txt"))
    return {"format": 1, "commit": commit, "dirty": dirty, "version": version, "reproduce": PAGE,
            "plans": found_plans,
            "requirements": {f"requirements/{name}": _sha256(data) for name, data in sorted(requirements.items())},
            "requirements_digest": ledger.digest_named(texts),
            "models": dict(sorted(models.items())),
            "built_on": {"python": platform.python_version(), "implementation": platform.python_implementation(),
                         "os": platform.system(), "release": platform.release(), "machine": platform.machine()},
            "files": {path: _sha256(data) for path, data in sorted(members.items())}}


# --------------------------------------------------------------------------- build and verify

def _members(tree: Path, commit: str, paths: list[str]) -> tuple[dict[str, bytes], dict[str, tarfile.TarInfo]]:
    raw = _git(tree, "archive", "--format=tar", commit, "--", *paths, binary=True)
    data: dict[str, bytes] = {}
    infos: dict[str, tarfile.TarInfo] = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for info in archive.getmembers():
            if info.isfile():
                data[info.name] = archive.extractfile(info).read()
                infos[info.name] = info
    return data, infos


def build(tree: Path = ROOT, commit: str = "HEAD", out: Path | None = None, models: dict[str, str] | None = None,
          allow_dirty: bool = False) -> Path:
    """Writes the package and SHA256SUMS into `out` (default <tree>/dist); returns the archive's path."""
    full = _git(tree, "rev-parse", "--verify", f"{commit}^{{commit}}").strip()
    dirty = full == _git(tree, "rev-parse", "HEAD").strip() and bool(
        _git(tree, "status", "--porcelain", "--untracked-files=no").strip())
    if dirty and not allow_dirty:
        raise PackageError("the working tree has uncommitted changes: commit them, or pass --allow-dirty "
                           "(the package holds the commit's files only)")
    known = set(_git(tree, "ls-tree", "-r", "--name-only", full).splitlines())
    read = lambda path: _git(tree, "show", f"{full}:{path}")          # noqa: E731
    if PAGE not in known:
        raise PackageError(f"{PAGE} is not in commit {full[:12]}")
    scripts = scripts_of(read(PAGE), read, known)
    paths = [p for p in SETS if any(k.startswith(p + "/") for k in known)] + scripts
    members, infos = _members(tree, full, paths)
    forbidden = sorted(path for path in members if FORBIDDEN.search(path))
    if forbidden:
        raise PackageError(f"private files would be packaged: {forbidden[:5]}")
    requirements = {}
    for path in sorted(known):
        folder, _, name = path.rpartition("/")
        if folder == "requirements":
            requirements[name] = _git(tree, "show", f"{full}:{path}", binary=True)
    version = package_version(read("config/VERSION"))
    body = json.dumps(manifest(full, dirty, version, members, requirements, models or {}), indent=1,
                      sort_keys=True).encode("utf-8") + b"\n"
    mtime = int(_git(tree, "show", "-s", "--format=%ct", full).strip() or 0)
    out = Path(out) if out else tree / "dist"
    out.mkdir(parents=True, exist_ok=True)
    name = f"eval-package-{version}.tar.gz"
    prefix = f"eval-package-{version}/"
    target = out / name
    with open(target, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped, \
            tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as archive:
        entries = [(MANIFEST, body, None)] + [(path, members[path], infos[path]) for path in sorted(members)]
        for path, data, original in entries:
            info = tarfile.TarInfo(prefix + path)
            info.size, info.mtime = len(data), mtime
            info.mode = original.mode if original is not None else 0o644
            info.uname = info.gname = ""
            archive.addfile(info, io.BytesIO(data))
    _write_sums(out / "SHA256SUMS", name, _sha256(target.read_bytes()))
    return target


def _write_sums(path: Path, name: str, digest: str) -> None:
    lines = [line for line in (path.read_text(encoding="utf-8").splitlines() if path.is_file() else [])
             if line.strip() and not line.endswith(f"  {name}")]
    path.write_text("\n".join(sorted(lines + [f"{digest}  {name}"])) + "\n", encoding="utf-8")


def read_package(archive: Path) -> tuple[dict, dict[str, bytes]]:
    """(manifest, {path: bytes}) of a package, paths without the top folder."""
    members: dict[str, bytes] = {}
    with tarfile.open(archive, mode="r:gz") as package:
        for info in package.getmembers():
            if info.isfile():
                members[info.name.split("/", 1)[1]] = package.extractfile(info).read()
    return json.loads(members.pop(MANIFEST)), members


def verify(archive: Path) -> list[str]:
    """The problems of a package: a file missing, extra or changed against its manifest; a plan digest wrong."""
    import yaml

    found, members = read_package(archive)
    problems = [f"changed: {path}" for path, digest in found["files"].items()
                if path in members and _sha256(members[path]) != digest]
    problems += [f"missing: {path}" for path in found["files"] if path not in members]
    problems += [f"not in the manifest: {path}" for path in members if path not in found["files"]]
    for plan_id, entry in found["plans"].items():
        if entry["file"] in members and plans.digest(yaml.safe_load(members[entry["file"]])) != entry["digest"]:
            problems.append(f"plan digest: {plan_id}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the reproducible evaluation package (eval/REPRODUCE.md)")
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--out", type=Path, help="default: dist/")
    parser.add_argument("--model", action="append", default=[], metavar="NAME=DIGEST",
                        help="a model the measurements use, with its digest (repeatable)")
    parser.add_argument("--read-models", action="store_true", help="read the digest of a bare --model NAME from "
                        "`ollama show --modelfile` (never pulls)")
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--verify", type=Path, metavar="ARCHIVE", help="check a package against its manifest")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            problems = verify(args.verify)
            print("\n".join(problems) or f"{args.verify}: every file matches its manifest")
            return 1 if problems else 0
        models = model_digests(args.model, args.read_models)
        if not models:
            print("No --model given: the package names no model digest, a rerun cannot check its models",
                  file=sys.stderr)
        target = build(ROOT, args.commit, args.out, models, args.allow_dirty)
    except PackageError as exc:
        print(f"eval_package: {exc}", file=sys.stderr)
        return 2
    print(f"{target}\n{target.parent / 'SHA256SUMS'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
