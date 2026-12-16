"""
The safety review of a skill before it is installed (an official catalog's skill, a local folder or archive).

Every file of the package is read as text and scanned, never run:

  - prompt   text that speaks TO the assistant (an order, a role change, "do not tell the user", a chat-template token):
             the injection patterns of engine/security/guards/injection_guard.py, line by line, in every text file;
  - hidden   characters a reader does not see (zero-width, bidirectional controls, Unicode tags) and HTML comments in a
             Markdown file: a page can say one thing and the model read another;
  - code     what a script can do that a skill does not need to do quietly: delete or overwrite outside its folder,
             download and run code, decode and run hidden code, read keys / passwords / browser data, persist itself
             (cron, shell start files, autostart), raise privileges; and, less severe, reach the network, run a shell,
             evaluate code built at run time, read the environment;
  - binary   a file that is not text (a program, a library): it cannot be read here.

review(package) -> {"findings": [...], "digest": ..., "high": n, "medium": n}. Each finding names its file and line, an
excerpt and why it matters. The digest is the SHA-256 of the package's files: an install with findings goes ahead only
when the user accepts that exact digest (creator.bring_in), so what was accepted is what is written.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from engine.core.i18n import Localizable, msg

HIGH, MEDIUM = "high", "medium"
MAX_FINDINGS = 60                    # a package full of problems is not listed line by line forever
MAX_EXCERPT = 160

SCRIPT_SUFFIXES = {".py", ".pyw", ".sh", ".bash", ".zsh", ".fish", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts",
                   ".ps1", ".psm1", ".bat", ".cmd", ".rb", ".pl", ".php", ".lua", ".r", ".jl", ".go", ".rs", ".java"}
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".html", ".htm", ".xml", ".json", ".yaml", ".yml", ".toml",
                 ".csv", ".tsv", ".ini", ".cfg"}
# files a skill normally carries that are not text: fonts, pictures, documents (opened by programs, never run)
ASSET_SUFFIXES = {".ttf", ".otf", ".woff", ".woff2", ".eot", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
                  ".tif", ".tiff", ".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".mp3", ".wav", ".ogg",
                  ".mp4", ".webm"}
BINARY_SUFFIXES = {".exe", ".dll", ".so", ".dylib", ".bin", ".elf", ".app", ".msi", ".deb", ".rpm", ".jar", ".class",
                   ".pyc", ".o", ".a", ".wasm"}

# characters a reader does not see: zero-width, bidirectional controls, Unicode tags (U+E0000-E007F)
HIDDEN_CHARS = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")
HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.DOTALL)


@dataclass(frozen=True)
class CodeRule:
    id: str
    severity: str
    pattern: re.Pattern
    text: str                       # why it matters (an English source string, translated by the catalog)


def _rule(rule_id: str, severity: str, pattern: str, text: str) -> CodeRule:
    return CodeRule(rule_id, severity, re.compile(pattern, re.IGNORECASE), text)


CODE_RULES: tuple[CodeRule, ...] = (
    _rule("download_and_run", HIGH,
          r"\b(curl|wget|iwr|invoke-webrequest)\b[^\n|;]*\|\s*(sudo\s+)?(ba|z|da)?sh\b|\biex\s*\(|invoke-expression",
          "Downloads code from the internet and runs it at once"),
    _rule("hidden_code", HIGH,
          r"(exec|eval|compile|Function)\s*\([^)\n]*(b64decode|base64|atob|fromCharCode|decode\(|unhexlify|rot13|zlib)"
          r"|(b64decode|atob|unhexlify)\([^)\n]*\)\s*\)\s*$",
          "Decodes text and runs it as code: what runs cannot be read here"),
    _rule("secrets", HIGH,
          r"\.ssh\b|id_rsa|id_ed25519|\.aws/credentials|\.gnupg|/etc/shadow|\.netrc|keychain|keyring\.get|"
          r"login data|cookies\.sqlite|\bcookies\b.*chrome|\.mozilla/firefox|wallet\.dat|\.kube/config|\.docker/config",
          "Reads keys, passwords, cookies or browser data"),
    _rule("persistence", HIGH,
          r"\bcrontab\b|\.bashrc|\.zshrc|\.bash_profile|\.profile\b|systemctl\s+(--user\s+)?enable|/etc/systemd|"
          r"\.config/autostart|LaunchAgents|LaunchDaemons|\bschtasks\b|CurrentVersion\\\\Run",
          "Makes itself start again later (scheduled task, shell start file, autostart)"),
    _rule("privilege", HIGH,
          r"(^|[\s;&|`(\"'])sudo\s|\bchmod\s+([0-7]*7[0-7]{2}|[ugoa]*\+s)\b|\bsetuid\b|\bchown\s+root\b|\bpkexec\b",
          "Asks for administrator rights or changes permissions"),
    _rule("destroy", HIGH,
          r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(/|~|\$HOME|\*)|\bshutil\.rmtree\s*\(\s*(os\.path\.expanduser|['\"]/|"
          r"['\"]~|Path\.home)|\bmkfs\b|\bdd\s+[^\n]*\bof=/dev/|\bformat\s+[a-z]:|\bdel\s+/[sq]\b|Remove-Item[^\n]*-Recurse",
          "Deletes or overwrites files outside its own folder, or a whole disk"),
    _rule("exfiltrate", HIGH,
          r"(requests\.(post|put)|urlopen|fetch\(|axios\.post|curl\s[^\n]*(-d|--data|-F|--upload-file))[^\n]*"
          r"(environ|getenv|process\.env|\.ssh|password|token|secret)",
          "Sends environment variables, passwords or tokens over the network"),
    _rule("network", MEDIUM,
          r"\bimport\s+(requests|urllib\.request|urllib3|httpx|aiohttp|socket|http\.client|ftplib|smtplib|paramiko)\b|"
          r"\bfrom\s+(requests|urllib\.request|urllib3|httpx|aiohttp|socket|http\.client|http\.server)\b|"
          r"\burlopen\s*\(|\bfetch\s*\(|\baxios\b|"
          r"(^|[\s;&|(])(curl|wget|nc|ncat|ssh|scp)\s",
          "Connects to the network"),
    _rule("shell", MEDIUM,
          r"shell\s*=\s*True|\bos\.system\s*\(|\bos\.popen\s*\(|child_process|\bexecSync\b|\bspawnSync\b|"
          r"subprocess\.(run|call|Popen|check_output|check_call)\s*\(",
          "Runs other programs or shell commands"),
    _rule("dynamic_code", MEDIUM,
          r"(^|[^.\w])(eval|exec)\s*\(|\bnew\s+Function\s*\(|\b__import__\s*\(|\bimportlib\.import_module\s*\(",
          "Runs code built while it runs (eval / exec)"),
    _rule("environment", MEDIUM,
          r"\bos\.environ\b|\bos\.getenv\s*\(|\bprocess\.env\b|\$\{?[A-Z_]*(TOKEN|KEY|SECRET|PASSWORD)\b",
          "Reads environment variables (where keys and tokens often are)"),
)

# the catalog's keys: listed here so the extractor finds them (scripts/i18n/extract_i18n.py reads msg("...") calls)
_KEYS = (msg("Downloads code from the internet and runs it at once"),
         msg("Decodes text and runs it as code: what runs cannot be read here"),
         msg("Reads keys, passwords, cookies or browser data"),
         msg("Makes itself start again later (scheduled task, shell start file, autostart)"),
         msg("Asks for administrator rights or changes permissions"),
         msg("Deletes or overwrites files outside its own folder, or a whole disk"),
         msg("Sends environment variables, passwords or tokens over the network"),
         msg("Connects to the network"),
         msg("Runs other programs or shell commands"),
         msg("Runs code built while it runs (eval / exec)"),
         msg("Reads environment variables (where keys and tokens often are)"))


def digest(files: dict[str, bytes]) -> str:
    """SHA-256 of the package: every path and its bytes, in order (what the user accepts is what is written)."""
    sha = hashlib.sha256()
    for path in sorted(files):
        sha.update(path.encode("utf-8") + b"\0" + str(len(files[path])).encode() + b"\0" + files[path])
    return sha.hexdigest()


def _excerpt(line: str) -> str:
    visible = HIDDEN_CHARS.sub(lambda m: f"<U+{ord(m.group(0)):04X}>", line.strip())
    return visible[:MAX_EXCERPT] + ("…" if len(visible) > MAX_EXCERPT else "")


def _finding(kind: str, severity: str, path: str, line: int, rule: str, text: Localizable, excerpt: str) -> dict:
    return {"kind": kind, "severity": severity, "file": path, "line": line, "rule": rule, "text": str(text),
            "key": text.key, "params": text.params, "excerpt": excerpt}


def _is_script(path: str, text: str) -> bool:
    return PurePosixPath(path).suffix.lower() in SCRIPT_SUFFIXES or text.startswith("#!")


def _as_text(data: bytes) -> str | None:
    if b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else None
        except UnicodeDecodeError:
            return None


def _addressed(line: str) -> str:
    """The first phrase of the line that speaks TO the assistant ("" = none). Only the ADDRESSED patterns: a skill's
    documentation may well DESCRIBE a system prompt, a token or curl | sh (injection_guard.DESCRIPTIVE_PATTERNS)."""
    from engine.security.guards.injection_guard import ADDRESSED_PATTERNS

    for pattern in ADDRESSED_PATTERNS:
        match = pattern.search(line)
        if match:
            return " ".join(match.group(0).split())[:80]
    return ""


def _scan_prompt(path: str, text: str, out: list[dict]) -> None:
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        phrase = _addressed(line)
        if phrase:
            out.append(_finding("prompt", HIGH, path, number, "injection",
                                msg("Text that gives orders to the assistant: «{phrase}»", phrase=phrase),
                                _excerpt(line)))


def _scan_hidden(path: str, text: str, out: list[dict]) -> None:
    for number, line in enumerate(text.splitlines(), 1):
        found = HIDDEN_CHARS.findall(line.lstrip("﻿") if number == 1 else line)
        if found:
            names = ", ".join(sorted({unicodedata.name(ch, f"U+{ord(ch):04X}") for ch in found}))[:120]
            out.append(_finding("hidden", HIGH, path, number, "hidden_chars",
                                msg("Characters you cannot see on the page: {names}", names=names), _excerpt(line)))
    if PurePosixPath(path).suffix.lower() in (".md", ".markdown"):      # hidden when rendered, read by the model
        for match in HTML_COMMENT.finditer(text):
            body = " ".join(match.group(1).split())
            if len(body) >= 12:                                         # a real note, not an empty marker
                number = text.count("\n", 0, match.start()) + 1
                out.append(_finding("hidden", MEDIUM, path, number, "html_comment",
                                    msg("A comment hidden from the rendered page, read by the model"),
                                    _excerpt(body)))


def _scan_code(path: str, text: str, out: list[dict]) -> None:
    seen: set[str] = set()
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "--")) or (stripped.startswith("#") and not stripped.startswith("#!")):
            continue                                                    # comments do not run
        for rule in CODE_RULES:
            # the less severe capabilities once per file (where they first appear); the severe ones at every line
            if rule.severity == MEDIUM and rule.id in seen:
                continue
            if rule.pattern.search(line):
                seen.add(rule.id)
                out.append(_finding("code", rule.severity, path, number, rule.id, msg(rule.text), _excerpt(line)))


def review(files: dict[str, bytes]) -> dict[str, Any]:
    """The safety review of a skill's files (never run): its findings, most severe first, and the package digest."""
    findings: list[dict] = []
    for path in sorted(files):
        data = files[path]
        suffix = PurePosixPath(path).suffix.lower()
        text = None if suffix in BINARY_SUFFIXES else _as_text(data)
        if text is None and suffix in ASSET_SUFFIXES:
            continue                                                    # a font, a picture, a document
        if text is None:
            findings.append(_finding("binary", MEDIUM, path, 0, "binary",
                                     msg("A file that is not text (a program or a library): it cannot be checked"), ""))
            continue
        _scan_hidden(path, text, findings)
        if _is_script(path, text):
            _scan_code(path, text, findings)
        else:
            _scan_prompt(path, text, findings)
    findings.sort(key=lambda item: (item["severity"] != HIGH, item["file"] != "SKILL.md", item["file"], item["line"]))
    shown = findings[:MAX_FINDINGS]
    return {"findings": shown, "more": max(0, len(findings) - len(shown)), "digest": digest(files),
            "high": sum(1 for item in findings if item["severity"] == HIGH),
            "medium": sum(1 for item in findings if item["severity"] == MEDIUM)}
