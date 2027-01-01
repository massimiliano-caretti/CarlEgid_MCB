"""Rust workspaces: the cargo targets and the packages a run selects."""

from __future__ import annotations

from pathlib import Path




def _cargo_manifest(path: Path) -> dict:
    try:
        import tomllib
        return tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}


def cargo_targets(root: Path) -> tuple[set[str], dict[str, tuple[str, list[str]]]]:
    """(package names, test binary name -> (package, cargo target selector)) of a crate or workspace.

    Test ids carry the binary name printed by `cargo test` ("Running ... deps/<binary>-<hash>"): the library
    (crate name, '-' -> '_'), each binary, each integration test (tests/<stem>.rs) and the doc tests ("<lib>(doc)").
    """
    manifests = [root / "Cargo.toml"]
    workspace = _cargo_manifest(root / "Cargo.toml").get("workspace") or {}
    for member in workspace.get("members") or []:
        if isinstance(member, str):
            manifests += sorted(p / "Cargo.toml" for p in root.glob(member) if (p / "Cargo.toml").is_file())
    packages: set[str] = set()
    binaries: dict[str, tuple[str, list[str]]] = {}
    for manifest in dict.fromkeys(manifests):
        data = _cargo_manifest(manifest)
        package = (data.get("package") or {}).get("name")
        if not isinstance(package, str):
            continue
        folder = manifest.parent
        packages.add(package)
        lib = (data.get("lib") or {}).get("name") or package.replace("-", "_")
        if (folder / "src" / "lib.rs").is_file() or data.get("lib"):
            binaries.setdefault(lib, (package, ["--lib"]))
            binaries.setdefault(f"{lib}(doc)", (package, ["--doc"]))
        bins = [b.get("name") for b in data.get("bin") or [] if isinstance(b, dict)]
        if (folder / "src" / "main.rs").is_file():
            bins.append(package)
        bins += [p.stem for p in (folder / "src" / "bin").glob("*.rs")]
        for binary in bins:
            if isinstance(binary, str):
                binaries.setdefault(binary, (package, ["--bin", binary]))
        tests = [t.get("name") for t in data.get("test") or [] if isinstance(t, dict)]
        tests += [p.stem for p in (folder / "tests").glob("*.rs")]
        tests += [p.name for p in (folder / "tests").iterdir() if (p / "main.rs").is_file()] \
            if (folder / "tests").is_dir() else []
        for test in tests:
            if isinstance(test, str):
                binaries.setdefault(test.replace("-", "_"), (package, ["--test", test]))
    return packages, binaries


def cargo_selection(root: Path, packages: list[str] | None, test_ids: list[str] | None) -> list[str]:
    """`cargo test` arguments selecting packages (names) or the test binaries of failing test ids.

    Unknown names select nothing (the whole workspace runs, filtered by test name): never a `-p` cargo rejects.
    """
    known, binaries = cargo_targets(root)
    wanted = [i.split("::", 1)[0] for i in test_ids] if test_ids else list(packages or [])
    chosen: list[str] = []
    selectors: list[tuple[str, ...]] = []
    whole = False
    for entry in dict.fromkeys(wanted):
        if entry in binaries and not (entry in known and not test_ids):
            package, selector = binaries[entry]
            if tuple(selector) not in selectors:
                selectors.append(tuple(selector))
        elif entry in known:
            package, whole = entry, True
        else:
            return []                               # unknown binary/package: run everything
        if package not in chosen:
            chosen.append(package)
    arguments = [a for package in chosen for a in ("-p", package)]
    if whole or not selectors or (("--doc",) in selectors and len(selectors) > 1):
        # a whole package: every target of the chosen packages; also when doc tests and other targets are both
        # wanted, since cargo refuses --doc with any other target selector (review 2026-10-29)
        return arguments
    return arguments + [a for selector in selectors for a in selector]
