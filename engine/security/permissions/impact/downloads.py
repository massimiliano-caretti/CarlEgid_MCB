"""
Downloads of PROGRAMS through a shell line count as installs (agent.confirm_installs: the install dialog, never silent).

Live 2026-12-19: the dialog of create_3d_scene expired unanswered, and the model fetched a 377 MB Blender archive with
curl through run_shell instead (network on, no dialog). A program fetched by hand changes what runs on this computer
exactly as a package install does, so the same rule applies (permission_manager.installs_of reads impact.packages):

  program files     curl / wget / aria2c of a URL whose file is a program (PROGRAM_SUFFIXES: .AppImage .deb .rpm
                    .snap .flatpak .whl .exe .msi .dmg .pkg .run), or a release asset without a suffix
                    (/releases/download/<tag>/<binary>)
  program archives  a .tar.xz / .tar.gz / .tgz / .tar.bz2 / .tar.zst only when its URL says it is a program (owner
                    2026-12-19: "chiedi solo se è un programma"): a release download, or a word of the URL among
                    PROGRAM_WORDS (linux, x86_64, amd64, arm64, x64, win64, macos, bin, setup, installer...); a
                    dataset tarball (corpus.tar.gz, cifar-10-python.tar.gz) downloads as before
  run as it comes   a download piped or substituted into an interpreter (curl | sh, wget -O- | sudo bash,
                    bash <(curl ...), sh -c "$(curl ...)", eval "$(curl ...)", curl ... | python3 -): the parser's
                    "program known only when it runs" whose text downloads, or the substitution forms below

Data files are not touched: a .csv, .json, image, .zip dataset or web page downloads as before, and `curl url | jq`
or `| python3 -c "..."` (a script of the line itself) is a pipeline, not an installer. A git clone keeps its own
category (git_remote). Items are "<client>:<file>" ("curl:blender-4.5.0-linux-x64.tar.xz") and "<client> | <program>:
<url>" ("curl | sh:https://get.example.com"), named by the install dialog.
"""

from __future__ import annotations

import os
import re
from urllib.parse import unquote, urlparse

from engine.security.permissions.impact.model import URL_PATTERN, Impact

DOWNLOADERS = {"curl", "wget", "aria2c"}
PROGRAM_SUFFIXES = (".appimage", ".deb", ".rpm", ".snap", ".flatpak", ".flatpakref", ".whl", ".exe", ".msi", ".dmg",
                    ".pkg", ".run")
ARCHIVE_SUFFIXES = (".tar.xz", ".txz", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.zst")
# Words of an archive's URL that say it is a program build (whole words: "binary" or "linux_data" do not count)
PROGRAM_WORDS = frozenset({"linux", "x86", "x86_64", "x64", "amd64", "aarch64", "arm64", "armhf", "i386", "i686",
                           "win32", "win64", "windows", "macos", "darwin", "osx", "musl", "gnu", "bin", "setup",
                           "installer", "install", "portable", "release", "releases", "static"})
WORD = re.compile(r"[a-z0-9_]+")
RELEASE_ASSET = re.compile(r"/releases/download/[^/]+/[^/.]+$")      # a bare binary of a GitHub / GitLab release
# A download whose text is the program a shell or an interpreter runs ($(...) / backquotes inside -c or eval)
SUBSTITUTED = re.compile(r"(?:\b(?:ba|z|da|k|fi|a)?sh\s+(?:-\w+\s+)*-c|\beval)\s+[\"']?(?:\$\(|`)\s*"
                         r"(?:sudo\s+)?(curl|wget|aria2c)\b[^\n]*?((?:https?|ftp)://[^\s'\")`]+)")
DOWNLOAD_IN_TEXT = re.compile(r"\b(curl|wget|aria2c)\b[^\n]*?((?:https?|ftp)://[^\s'\")`|]+)")
RUNNER_AFTER_PIPE = re.compile(r"\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:env\s+(?:\w+=\S*\s+)*)?([\w./-]+)")
SOURCE_FORMS = re.compile(r"(?:^|[;&|(\s])(source|\.|eval|(?:ba|z|da|k|fi|a)?sh)\s+[\"']?(?:<\(|\$\()")


def program_file(url: str) -> str:
    """The file name of a URL that downloads a program ("" = data, a page or nothing known)."""
    path = unquote(urlparse(url).path or "")
    name = path.rsplit("/", 1)[-1]
    if not name:
        return ""
    lowered = name.lower()
    if lowered.endswith(PROGRAM_SUFFIXES) or RELEASE_ASSET.search(path):
        return name
    if lowered.endswith(ARCHIVE_SUFFIXES) and ("/releases/download/" in path
                                                or PROGRAM_WORDS.intersection(WORD.findall(path.lower()))):
        return name
    return ""


def _add(impact: Impact, item: str) -> None:
    if item not in impact.packages:
        impact.packages.append(item)


def downloaded_programs(name: str, args: list[str], impact: Impact) -> None:
    """curl / wget / aria2c of program files: one install item per file."""
    if name not in DOWNLOADERS:
        return
    for word in args:
        for url in URL_PATTERN.findall(word):
            file = program_file(url)
            if file:
                _add(impact, f"{name}:{file}")


def run_as_downloaded(text: str, impact: Impact) -> None:
    """
    A "program known only when it runs" (the parser's DYNAMIC invocation, its text) that downloads: the downloaded
    text is the program (curl | sh, bash <(curl ...), eval "$(curl ...)").
    """
    found = DOWNLOAD_IN_TEXT.search(text or "")
    if not found:
        return
    runner = RUNNER_AFTER_PIPE.search(text[found.end():])
    source = SOURCE_FORMS.search(text)
    program = os.path.basename(runner.group(1)) if runner else (source.group(1) if source else "sh")
    _add(impact, f"{found.group(1)} | {program}:{found.group(2)}")


def substituted_installers(command: str, impact: Impact) -> None:
    """sh -c "$(curl ...)" / eval "$(curl ...)": the line's text (the parser splits these into plain words)."""
    for match in SUBSTITUTED.finditer(command or ""):
        if not any(item.endswith(f":{match.group(2)}") for item in impact.packages):   # eval: already DYNAMIC
            _add(impact, f"{match.group(1)} | sh:{match.group(2)}")
