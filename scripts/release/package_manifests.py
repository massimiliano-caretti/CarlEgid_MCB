"""
The package-manager files of a CarlEgid release: the Homebrew formula and the winget manifests, filled from the
release archives (their download URLs and SHA-256), from the templates in scripts/install/homebrew and
scripts/install/winget. Run at each export, in the export's tree (after docs/RELEASE_ARTIFACTS.md "At each export").

    python scripts/release/package_manifests.py --repo-url https://github.com/OWNER/REPO --archives
    python scripts/release/package_manifests.py --repo-url URL --tarball dist/carlegid-1.518.tar.gz --zip dist/carlegid-1.518.zip

  --archives        makes the two archives from --commit (default HEAD) with `git archive` (prefix carlegid-<version>/);
                    the version is read from that commit, and RELEASE names the commit beside SHA256SUMS
  --tarball/--zip   archives made earlier (only read: their SHA-256)
  --tree DIR        the release tree (default: this repository); its config/VERSION gives the version
                    (G:001.0518 -> 1.518)
  --download-url    where the archives will be published, with {repo}, {version} and {name}
                    (default {repo}/releases/download/v{version}/{name})
  --out DIR         default dist/packaging: homebrew/carlegid.rb, winget/manifests/<id path>/<version>/*.yaml and
                    SHA256SUMS of the archives; uploading the archives and opening the tap / winget pull request stay
                    the owner's steps

Offline: nothing is fetched or uploaded. The output is checked before it is written: no @NAME@ left, a 64-digit
SHA-256 for each archive, the fields winget requires in each manifest, one Ruby class with balanced blocks.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "scripts" / "install"
PLACEHOLDER = re.compile(r"@([A-Z0-9_]+)@")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
VERSION_FILE = re.compile(r"^G:(\d+)\.(\d+)$")
DEFAULT_DOWNLOAD = "{repo}/releases/download/v{version}/{name}"
WINGET_REQUIRED = {
    "version": ("PackageIdentifier", "PackageVersion", "DefaultLocale", "ManifestType", "ManifestVersion"),
    "installer": ("PackageIdentifier", "PackageVersion", "InstallerType", "Installers", "ManifestType",
                  "ManifestVersion"),
    "defaultLocale": ("PackageIdentifier", "PackageVersion", "PackageLocale", "Publisher", "PackageName", "License",
                      "ShortDescription", "ManifestType", "ManifestVersion"),
}
WINGET_FILES = {"version": "{id}.yaml", "installer": "{id}.installer.yaml", "defaultLocale": "{id}.locale.en-US.yaml"}
WINGET_TEMPLATES = {"version": "version.yaml.in", "installer": "installer.yaml.in",
                    "defaultLocale": "locale.en-US.yaml.in"}
RUBY_OPENERS = re.compile(r"^\s*(class|def|do|if|unless|case|begin)\b|\bdo(\s*\|[^|]*\|)?\s*$")


# --------------------------------------------------------------------------- #
# Values
# --------------------------------------------------------------------------- #

def package_version(version_file_text: str) -> str:
    """G:001.0518 -> 1.518 (numbers only: Homebrew and winget compare them part by part)."""
    found = VERSION_FILE.match(version_file_text.strip())
    if not found:
        raise ValueError(f"config/VERSION is not G:NNN.NNNN: {version_file_text.strip()!r}")
    return f"{int(found.group(1))}.{int(found.group(2))}"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git_text(tree: Path, *args: str) -> str:
    """The stripped output of a git command in `tree`; "" when it fails."""
    done = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def make_archives(tree: Path, commit: str, version: str, out: Path) -> tuple[Path, Path]:
    """carlegid-<version>.tar.gz and .zip of `commit` (git archive: the committed files only, never data/)."""
    out.mkdir(parents=True, exist_ok=True)
    prefix = f"carlegid-{version}/"
    made = []
    for suffix, fmt in ((".tar.gz", "tar.gz"), (".zip", "zip")):
        target = out / f"carlegid-{version}{suffix}"
        subprocess.run(["git", "-C", str(tree), "archive", f"--format={fmt}", f"--prefix={prefix}",
                        "-o", str(target), commit], check=True)
        made.append(target)
    return made[0], made[1]


def fill(template: str, values: dict[str, str]) -> str:
    """Every @NAME@ replaced; a name without a value is an error (never a half-filled manifest)."""
    missing = sorted({name for name in PLACEHOLDER.findall(template) if name not in values})
    if missing:
        raise KeyError(f"no value for {', '.join(missing)}")
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], template)


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

def check_formula(text: str) -> list[str]:
    problems = [f"unfilled {m}" for m in PLACEHOLDER.findall(text)]
    sha = re.search(r'^\s*sha256 "([^"]*)"', text, re.MULTILINE)
    if not sha or not SHA256.match(sha.group(1)):
        problems.append("sha256 is not 64 hex digits")
    if not re.search(r'^\s*url "https://[^"]+"', text, re.MULTILINE):
        problems.append("url is not an https address")
    if len(re.findall(r"^class \w+ < Formula$", text, re.MULTILINE)) != 1:
        problems.append("not exactly one formula class")
    depth = 0
    for line in _ruby_code(text):
        if RUBY_OPENERS.search(line):
            depth += 1
        if re.match(r"^\s*end\s*$", line):
            depth -= 1
        if depth < 0:
            problems.append("an 'end' without its block")
            break
    if depth > 0:
        problems.append("a block without its 'end'")
    return problems


def _ruby_code(text: str) -> list[str]:
    """The lines outside comments and heredocs (<<~EOS ... EOS)."""
    lines, heredoc = [], None
    for line in text.splitlines():
        if heredoc:
            if line.strip() == heredoc:
                heredoc = None
            continue
        if line.lstrip().startswith("#"):
            continue
        opened = re.search(r"<<[~-]?(\w+)", line)
        if opened:
            heredoc = opened.group(1)
        lines.append(line)
    return lines


def check_winget(kind: str, manifest: dict, package_id: str, version: str) -> list[str]:
    problems = [f"{kind}: missing {field}" for field in WINGET_REQUIRED[kind] if not manifest.get(field)]
    if manifest.get("PackageIdentifier") != package_id or str(manifest.get("PackageVersion")) != version:
        problems.append(f"{kind}: identifier or version differs")
    if manifest.get("ManifestType") != kind:
        problems.append(f"{kind}: ManifestType is {manifest.get('ManifestType')!r}")
    if not re.fullmatch(r"[^.\s]{1,32}(\.[^.\s]{1,32}){1,7}", package_id):
        problems.append(f"{kind}: PackageIdentifier is not Publisher.Package")
    for installer in manifest.get("Installers") or []:
        if not SHA256.match(str(installer.get("InstallerSha256", "")).lower()):
            problems.append(f"{kind}: InstallerSha256 is not 64 hex digits")
        if not str(installer.get("InstallerUrl", "")).startswith("https://"):
            problems.append(f"{kind}: InstallerUrl is not an https address")
    if kind == "installer" and manifest.get("InstallerType") == "zip":
        files = manifest.get("NestedInstallerFiles") or []
        if not manifest.get("NestedInstallerType") or not files or not all(f.get("RelativeFilePath") for f in files):
            problems.append("installer: a zip needs NestedInstallerType and NestedInstallerFiles")
    problems += [f"{kind}: unfilled {m}" for m in PLACEHOLDER.findall(str(manifest))]
    return problems


def winget_folder(package_id: str, version: str) -> Path:
    """manifests/<first letter>/<Publisher>/<Package>/<version> (the winget-pkgs layout)."""
    return Path("manifests", package_id[0].lower(), *package_id.split("."), version)


# --------------------------------------------------------------------------- #
# Building
# --------------------------------------------------------------------------- #

def build(values: dict[str, str], package_id: str, version: str) -> dict[str, str]:
    """relative output path -> text, every file checked (ValueError with the problems)."""
    import yaml
    outputs: dict[str, str] = {}
    formula = fill((TEMPLATES / "homebrew" / "carlegid.rb.in").read_text(encoding="utf-8"), values)
    problems = check_formula(formula)
    outputs["homebrew/carlegid.rb"] = formula
    folder = Path("winget") / winget_folder(package_id, version)
    for kind, template in WINGET_TEMPLATES.items():
        text = fill((TEMPLATES / "winget" / template).read_text(encoding="utf-8"), values)
        problems += check_winget(kind, yaml.safe_load(text) or {}, package_id, version)
        outputs[str(folder / WINGET_FILES[kind].format(id=package_id))] = text
    if problems:
        raise ValueError("; ".join(problems))
    return outputs


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo-url", required=True, help="the release repository, https://...")
    parser.add_argument("--tree", type=Path, default=ROOT)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--archives", action="store_true", help="make the archives with git archive")
    parser.add_argument("--tarball", type=Path)
    parser.add_argument("--zip", type=Path)
    parser.add_argument("--download-url", default=DEFAULT_DOWNLOAD)
    parser.add_argument("--publisher", default="CarlEgid")
    parser.add_argument("--package-id", default="CarlEgid.CarlEgid")
    parser.add_argument("--license", default="MIT", help="an SPDX id (the repository's LICENSE: MIT; empty: 'Proprietary' for winget, none for Homebrew)")
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "packaging")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    if not args.repo_url.startswith("https://"):
        print("--repo-url must be an https address", file=sys.stderr)
        return 2
    commit = ""
    if args.archives:                    # the version and the commit of the archived tree, never the working tree's
        commit = git_text(args.tree, "rev-parse", "--verify", f"{args.commit}^{{commit}}")
        version_file = git_text(args.tree, "show", f"{commit}:config/VERSION") if commit else ""
        if not commit or not version_file:
            print(f"--commit {args.commit}: not a commit of {args.tree} with config/VERSION", file=sys.stderr)
            return 2
        version = package_version(version_file)
        tarball, archive_zip = make_archives(args.tree, commit, version, args.out.parent)
    elif args.tarball and args.zip:
        version = package_version((args.tree / "config" / "VERSION").read_text(encoding="utf-8"))
        tarball, archive_zip = args.tarball, args.zip
    else:
        print("give --archives, or both --tarball and --zip", file=sys.stderr)
        return 2
    repo = args.repo_url.rstrip("/")
    url = lambda path: args.download_url.format(repo=repo, version=version, name=path.name)   # noqa: E731
    values = {"VERSION": version, "HOMEPAGE": repo, "PUBLISHER": args.publisher, "PACKAGE_ID": args.package_id,
              "TARBALL_URL": url(tarball), "TARBALL_SHA256": sha256_of(tarball),
              "ZIP_URL": url(archive_zip), "ZIP_SHA256": sha256_of(archive_zip),
              "LICENSE": args.license or "Proprietary",
              "LICENSE_LINE": f'  license "{args.license}"' if args.license else ""}
    try:
        outputs = build(values, args.package_id, version)
    except (ValueError, KeyError) as error:
        print(f"not written: {error}", file=sys.stderr)
        return 1
    for relative, text in outputs.items():
        target = args.out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"wrote {target}")
    sums = args.out / "SHA256SUMS"
    sums.write_text("".join(f"{values[key]}  {path.name}\n" for key, path in
                            (("TARBALL_SHA256", tarball), ("ZIP_SHA256", archive_zip))), encoding="utf-8")
    if commit:                           # SHA256SUMS stays `sha256sum -c` readable: the commit goes beside it
        (args.out / "RELEASE").write_text(f"version {version}\ncommit {commit}\n", encoding="utf-8")
        print(f"wrote {args.out / 'RELEASE'} (commit {commit[:12]})")
    print(f"wrote {sums}\nNext: upload {tarball.name} and {archive_zip.name} to {url(tarball).rsplit('/', 1)[0]}, "
          "then commit the formula to the tap and open the winget pull request (winget validate first).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
