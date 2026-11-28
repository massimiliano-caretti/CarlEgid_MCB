"""
Checks inferred from the command of a "To do for you" item, beyond apt / snap / flatpak / brew (store.infer_check):
pip / python -m pip / conda / mamba installs (with the environment when the command names or activates one), ollama
pull, systemctl start / enable --now, cargo / pipx / go install, mkdir and git clone into an absolute path, a line
appended with echo >> / tee -a, sysctl -w. The first command of the item that gives a check wins; None otherwise.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
VALUE_OPTIONS = {"-r", "--requirement", "-c", "--channel", "--constraint", "-i", "--index-url", "--extra-index-url",
                 "-e", "--editable", "-n", "--name", "-p", "--prefix", "-t", "--target", "-f", "--find-links"}
CONDA_TOOLS = {"conda", "mamba", "micromamba"}
ACTIVATE = {"activate"}


def _segments(words: list[str]) -> list[list[str]]:
    segments, current = [], []
    for word in words:
        if word == ";":
            if current:
                segments.append(current)
            current = []
        else:
            current.append(word)
    return segments + ([current] if current else [])


def _absolute(path: str) -> bool:
    return path.startswith(("/", "~/")) and ".." not in PurePosixPath(path).parts


def _option(words: list[str], names: tuple[str, ...]) -> str:
    for index, word in enumerate(words):
        if word in names and index + 1 < len(words):
            return words[index + 1]
        for name in names:
            if name.startswith("--") and word.startswith(name + "="):
                return word.split("=", 1)[1]
    return ""


def first_package(words: list[str]) -> str:
    """The first package named in an install command's arguments (options and their values, paths, URLs skipped)."""
    skip = False
    for word in words:
        if skip:
            skip = False
            continue
        if word.startswith("-"):
            skip = word in VALUE_OPTIONS
            continue
        name = re.split(r"[\[<>=!~;@ ]", word, maxsplit=1)[0]
        if "/" in word or word.endswith((".whl", ".gz", ".zip")) or not PACKAGE.fullmatch(name):
            return ""
        return name
    return ""


def _python_tool(word: str) -> str:
    """"pip" / "python" for a pip or python executable (bare or a path), "" otherwise."""
    name = PurePosixPath(word).name
    if re.fullmatch(r"pip3?(?:\.\d+)?", name):
        return "pip"
    return "python" if re.fullmatch(r"python3?(?:\.\d+)?", name) else ""


def _executable_env(word: str) -> str:
    """The environment prefix of an executable given by path (<prefix>/bin/pip -> <prefix>), "" for a bare name."""
    path = PurePosixPath(word)
    return str(path.parent.parent) if "/" in word and path.parent.name in ("bin", "Scripts") else ""


def _pip_check(words: list[str], env: str) -> dict | None:
    tool = _python_tool(words[0]) if words else ""
    if tool == "python" and words[1:3] == ["-m", "pip"]:
        words = [words[0]] + words[3:]
    elif tool != "pip":
        return None
    if len(words) < 2 or words[1] != "install":
        return None
    package = first_package(words[2:])
    if not package:
        return None
    env = _executable_env(words[0]) or env
    return {"kind": "python_package", "name": package, **({"env": env} if env else {})}


def _conda_check(words: list[str], env: str) -> dict | None:
    if words[0] not in CONDA_TOOLS or len(words) < 2 or words[1] != "install":
        return None
    package = first_package(words[2:])
    env = _option(words, ("-n", "--name")) or _option(words, ("-p", "--prefix")) or env
    return {"kind": "python_package", "name": package, "env": env or "base"} if package else None


def _other_check(words: list[str]) -> dict | None:
    head, rest = words[0], words[1:]
    if head == "ollama" and rest[:1] == ["pull"] and len(rest) > 1:
        return {"kind": "ollama_model", "name": rest[1]}
    if head == "systemctl":
        user = "--user" in rest
        plain = [word for word in rest if not word.startswith("-")]
        if plain[:1] == ["start"] or (plain[:1] == ["enable"] and "--now" in rest):
            if len(plain) > 1:
                return {"kind": "service", "name": plain[1], **({"user": True} if user else {})}
    if head in ("cargo", "pipx") and rest[:1] == ["install"]:
        package = first_package(rest[1:])
        return {"kind": "program", "name": package} if package else None
    if head == "go" and rest[:1] == ["install"] and len(rest) > 1:
        binary = PurePosixPath(rest[-1].split("@")[0]).name
        return {"kind": "program", "name": binary} if PACKAGE.fullmatch(binary) else None
    if head == "mkdir":
        target = next((word for word in rest if not word.startswith("-")), "")
        return {"kind": "path", "path": target} if _absolute(target) else None
    if head == "git" and rest[:1] == ["clone"]:
        plain = [word for word in rest[1:] if not word.startswith("-")]
        return {"kind": "path", "path": plain[1]} if len(plain) == 2 and _absolute(plain[1]) else None
    if head == "sysctl" and "-w" in rest:
        setting = next((word for word in rest if "=" in word), "")
        key, _, value = setting.partition("=")
        return {"kind": "sysctl", "key": key.strip(), "value": value.strip()} if key and value else None
    return _append_check(words)


def _append_check(words: list[str]) -> dict | None:
    """echo TEXT >> PATH, echo TEXT | tee -a PATH (an absolute path): the file should then contain TEXT."""
    if words[0] != "echo" or len(words) < 3:
        return None
    for index, word in enumerate(words):
        target = ""
        if word in (">>", ">") and index + 1 < len(words):
            target = words[index + 1]
        elif word.startswith(">>") and len(word) > 2:
            target = word[2:]
        elif word == "|" and words[index + 1:index + 2] == ["tee"]:
            target = next((w for w in words[index + 2:] if not w.startswith("-")), "")
        if target:
            text = " ".join(w for w in words[1:index] if not w.startswith("-")).strip()
            return {"kind": "file_contains", "path": target, "text": text} if text and _absolute(target) else None
    return None


def infer_more(words: list[str]) -> dict | None:
    """The check of the first command (of `words`, split on ";", sudo removed) that gives one."""
    env = ""
    for segment in _segments(words):
        if segment[0] in CONDA_TOOLS | {"source"} and segment[1:2] and segment[1] in ACTIVATE:
            env = segment[2] if len(segment) > 2 else "base"
            continue
        if segment[0] in CONDA_TOOLS and segment[1:2] == ["run"]:
            env = _option(segment, ("-n", "--name")) or _option(segment, ("-p", "--prefix")) or env
            index = next((i for i, w in enumerate(segment) if _python_tool(w)), None)
            segment = segment[index:] if index is not None else []
            if not segment:
                continue
        check = _pip_check(segment, env) or _conda_check(segment, env) or _other_check(segment)
        if check:
            return check
    return None
