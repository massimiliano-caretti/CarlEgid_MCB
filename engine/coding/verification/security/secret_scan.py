"""
Secrets: built-in rules, scanning and masking (the value is never printed), .gitignore checks of env files.
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import math
import re
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# --------------------------------------------------------------------------- #
# Secrets
# --------------------------------------------------------------------------- #

SECRET_ADVICE = ("Do not hard-code it: read it from an environment variable (os.environ['NAME'], process.env.NAME) or "
                 "a secret store, keep real values only in a gitignored .env file, and revoke / rotate it if it was "
                 "ever shared.")


@dataclass(frozen=True)
class SecretRule:
    id: str
    description: str
    pattern: re.Pattern
    group: int = 0                     # the group holding the secret value (0 = the whole match)
    entropy: float = 0.0               # minimum Shannon entropy of the value (0 = no check)


def _rule(rule_id: str, description: str, pattern: str, group: int = 0, entropy: float = 0.0, flags: int = 0) -> SecretRule:
    return SecretRule(rule_id, description, re.compile(pattern, flags), group, entropy)


SECRET_NAME = (r"[\w.-]{0,40}(?:secret|token|api[_-]?key|apikey|passw(?:or)?d|passwd|pwd|auth[_-]?key|credentials?|"
               r"private[_-]?key|access[_-]?key|client[_-]?secret|signing[_-]?key|encryption[_-]?key)[\w.-]{0,40}")
SECRET_RULES: tuple[SecretRule, ...] = (
    _rule("private_key", "private key block",
          r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----"
          r"(?:[\s\S]*?-----END (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----|[^\n]*)"),
    _rule("aws_access_key", "AWS access key id", r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b"),
    _rule("aws_secret_key", "AWS secret access key",
          r"(?i)aws_?secret_?(?:access_?)?key[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])", 1),
    _rule("gcp_api_key", "Google API key", r"\bAIza[0-9A-Za-z_\-]{35}(?![0-9A-Za-z_\-])"),
    _rule("azure_storage_key", "Azure storage account key", r"AccountKey=([A-Za-z0-9+/]{80,90}={0,2})", 1),
    _rule("github_token", "GitHub token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,255}\b|\bgithub_pat_[A-Za-z0-9_]{50,255}\b"),
    _rule("gitlab_token", "GitLab token", r"\bglpat-[A-Za-z0-9_\-]{20,}\b"),
    _rule("slack_token", "Slack token", r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"),
    _rule("slack_webhook", "Slack webhook URL", r"https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{16,}"),
    _rule("stripe_key", "Stripe secret key", r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{20,}\b"),
    _rule("anthropic_key", "Anthropic API key", r"\bsk-ant-[A-Za-z0-9]{2,8}-[A-Za-z0-9_\-]{20,}"),
    _rule("openai_key", "OpenAI API key",
          r"\bsk-(?:proj-|svcacct-|admin-)[A-Za-z0-9_\-]{20,}|\bsk-[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20}\b|\bsk-[A-Za-z0-9]{48}\b"),
    _rule("huggingface_token", "Hugging Face token", r"\bhf_[A-Za-z0-9]{30,}\b"),
    _rule("jwt", "JSON Web Token", r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}"),
    _rule("url_password", "password in a URL / connection string",
          r"\b[a-zA-Z][a-zA-Z0-9+.-]{1,20}://[^\s:/@'\"`<>]{1,64}:([^\s@/'\"`<>]{3,128})@[\w.-]+", 1),
    _rule("connection_string_password", "password in a connection string",
          r"(?i)(?:^|[;\"'\s])(?:password|pwd)\s*=\s*([^;'\"\s]{4,128})\s*;", 1),
)
# NAME=value lines of .env-like files, shell scripts, Dockerfiles, compose / ini files and command outputs
ENV_ASSIGNMENT = re.compile(
    r"^\s*(?:export\s+|ENV\s+|-\s+)?([A-Z][A-Z0-9_]*(?:_KEY|_SECRET|_TOKEN|PASSWORD|_PASS|_PWD|APIKEY|_CREDENTIALS?))"
    r"\s*[=:]\s*([\"']?)([^\"'\s#]{6,})\2\s*(?:#.*)?$", re.MULTILINE)
# name = "random looking value" in code (entropy check)
GENERIC_ASSIGNMENT = re.compile(
    r"(?i)(?<![\w.])[\"']?(" + SECRET_NAME + r")[\"']?\s*(?::=|=>|[:=])\s*[rbuf]?([\"'`])([^\"'`\s]{10,256})\2")
PLACEHOLDER_WORDS = ("example", "dummy", "sample", "placeholder", "changeme", "change_me", "change-me", "your_", "your-",
                     "yourkey", "fake", "redacted", "xxxx", "****", "....", "<", ">", "${", "{{", "%(", "$(", "todo",
                     "replace", "insert", "not-a-real", "notreal", "mock", "foobar", "lorem", "1234567890", "abcdef123",
                     "-test-passphrase")    # the suffix of the test suite's passwords (SR26-02: 15+ characters)
TRIVIAL_VALUES = {"password", "postgres", "root", "admin", "secret", "changeme", "test", "testing", "guest", "example",
                  "dev", "local", "none", "null", "true", "false", "default", "user", "username", "mysql", "redis"}
ALLOW_MARKERS = ("gitleaks:allow", "pragma: allowlist secret", "carlegid: allow-secret", "nosec")
FIXTURE_DIRS = {"fixtures", "fixture", "testdata", "test-data", "examples", "example", "samples", "__snapshots__"}
EXAMPLE_SUFFIXES = (".example", ".sample", ".template", ".dist", ".tmpl")
ENV_ASSIGNMENT_SUFFIXES = {".sh", ".bash", ".zsh", ".env", ".ini", ".cfg", ".conf", ".properties", ".yml", ".yaml",
                           ".toml", ".txt", ""}
# names, not values: "carlegid.sessionToken", "CARLEGID_CONNECTOR_S3_AWS", f"{self.auth}/token"
IDENTIFIER = re.compile(r"[a-z]{2,}(?:[A-Z][a-z]{2,})*(?:[._\-][a-z]{2,}(?:[A-Z][a-z]{2,})*)+")
ENV_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z][A-Z0-9]*|_[0-9]+)+")
TEMPLATE_FIELD = re.compile(r"\{[A-Za-z_][^{}\s]{0,60}\}")                 # {name}, {self.x}, {time.time_ns()}
CODE_REFERENCE = re.compile(r"(os\.environ|getenv|process\.env|env\(|settings\.|config\.|\$\{|\$[A-Z_]|vault|secrets\.)",
                            re.IGNORECASE)


@dataclass
class SecretHit:
    rule: str
    description: str
    file: str
    line: int
    masked: str
    fingerprint: str                   # sha1 of the value: compares without keeping the secret
    source: str = "builtin"            # builtin | gitleaks | trufflehog
    allowed: str = ""                  # why it is not a problem (gitignored .env file)
    start: int = 0                     # span of the value in the scanned text (masking)
    end: int = 0

    def text(self) -> str:
        where = f"{self.file}:{self.line}" if self.file else f"line {self.line}"
        return f"{where}: {self.description} ({self.masked})"

    def to_dict(self) -> dict:
        return {"rule": self.rule, "description": self.description, "file": self.file, "line": self.line,
                "masked": self.masked, "source": self.source, "allowed": self.allowed}


def shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    counts = Counter(value)
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())


KNOWN_PREFIXES = ("github_pat_", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "glpat-", "sk-ant-", "sk-proj-", "sk-", "sk_live_",
                  "sk_test_", "rk_live_", "rk_test_", "AKIA", "ASIA", "AIza", "hf_", "xoxb-", "xoxp-", "xoxa-", "eyJ")


def mask(value: str) -> str:
    """Masked form of a secret: never the value (only the public prefix of known token types, and the length)."""
    value = value.strip()
    if value.startswith("-----BEGIN"):
        return value.splitlines()[0][:40] + " ********"
    shown = next((prefix for prefix in KNOWN_PREFIXES if value.startswith(prefix)), "") if len(value) >= 16 else ""
    return f"{shown}{'*' * 8} [{len(value)} chars]"


def _fingerprint(value: str) -> str:
    return hashlib.sha1(value.strip().encode("utf-8", errors="replace")).hexdigest()[:16]


def _placeholder(value: str) -> bool:
    low = value.lower()
    if any(word in low for word in PLACEHOLDER_WORDS):
        return True
    return low in TRIVIAL_VALUES or len(set(low)) <= 2


def _jwt_example(token: str) -> bool:
    try:
        payload = token.split(".")[1]
        decoded = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode("utf-8", errors="replace").lower()
    except (IndexError, ValueError):
        return False
    return any(word in decoded for word in ("john doe", "example", "test", "dummy"))


def _env_name(value: str) -> bool:
    """An upper-case variable name (CARLEGID_CONNECTOR_S3_AWS): most of its parts are words, not random runs."""
    if not ENV_NAME.fullmatch(value):
        return False
    parts = value.split("_")
    return sum(len(part) >= 3 and part.isalpha() for part in parts) * 2 > len(parts)


def _random_looking(value: str, name: str) -> bool:
    """Entropy check of a value assigned to a secret-looking name."""
    if CODE_REFERENCE.search(value) or value.startswith(("http://", "https://", "/", "./")) and "@" not in value:
        return False
    classes = sum(bool(re.search(pattern, value)) for pattern in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if re.fullmatch(r"[a-z_\-.]+", value) or re.fullmatch(r"[A-Z_\-.]+", value):
        return False                                       # an identifier / a word, not random
    if IDENTIFIER.fullmatch(value) or _env_name(value) or TEMPLATE_FIELD.search(value):
        return False                                       # a dotted key name, an env-variable name, an f-string
    entropy = shannon_entropy(value)
    if re.fullmatch(r"[0-9a-fA-F]+", value):
        return len(value) >= 32 and entropy >= 3.0          # hex keys
    if re.search(r"passw|pwd", name, re.IGNORECASE):
        return len(value) >= 10 and entropy >= 3.0 and classes >= 3
    return len(value) >= 16 and entropy >= 3.3 and classes >= 2


def _line_of(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def _allowed_line(text: str, position: int) -> bool:
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    line = text[start:end if end >= 0 else len(text)]
    return any(marker in line for marker in ALLOW_MARKERS)


def is_fixture_path(relative: str) -> bool:
    path = Path(relative)
    lowered = {part.lower() for part in path.parts[:-1]}
    return bool(lowered & FIXTURE_DIRS) or path.name.lower().endswith(EXAMPLE_SUFFIXES)


def is_env_file(relative: str) -> bool:
    name = Path(relative).name.lower()
    return (name == ".env" or name.startswith(".env.") or name.endswith(".env") or name == ".envrc"
            or name in ("secrets.toml", "secrets.yaml", "secrets.yml", "secrets.json", ".secrets", ".netrc"))


def _env_rule_applies(relative: str) -> bool:
    if not relative:
        return True                                        # tool outputs: `env`, `cat .env`, ...
    path = Path(relative)
    name = path.name.lower()
    return (is_env_file(relative) or path.suffix.lower() in ENV_ASSIGNMENT_SUFFIXES or name.startswith("dockerfile")
            or name in ("makefile", "procfile") or "compose" in name)


def scan_secrets(text: str, relative: str = "", *, allow_fixtures: bool = True) -> list[SecretHit]:
    """Secrets in a text (a file of the project, or a tool output when `relative` is "")."""
    if not text or (allow_fixtures and relative and is_fixture_path(relative)):
        return []
    hits: list[SecretHit] = []
    taken: list[tuple[int, int]] = []

    def add(rule_id: str, description: str, value: str, start: int, end: int) -> None:
        if any(a < end and start < b for a, b in taken):
            return
        if _allowed_line(text, start):
            return
        taken.append((start, end))
        hits.append(SecretHit(rule_id, description, relative, _line_of(text, start), mask(value), _fingerprint(value),
                              start=start, end=end))

    for rule in SECRET_RULES:
        for match in rule.pattern.finditer(text):
            value = match.group(rule.group) or ""
            if rule.id != "private_key" and _placeholder(value):
                continue
            if rule.id == "jwt" and _jwt_example(value):
                continue
            if rule.id in ("url_password", "connection_string_password") and (CODE_REFERENCE.search(value)
                                                                             or value.startswith(("$", "%", "{"))):
                continue
            add(rule.id, rule.description, value, match.start(rule.group), match.end(rule.group))
    if _env_rule_applies(relative):
        for match in ENV_ASSIGNMENT.finditer(text):
            value = match.group(3)
            if _placeholder(value) or CODE_REFERENCE.search(value) or value.startswith("$"):
                continue
            add("env_secret", f"secret value assigned to {match.group(1)}", value, match.start(3), match.end(3))
    for match in GENERIC_ASSIGNMENT.finditer(text):
        name, value = match.group(1), match.group(3)
        if _placeholder(value) or not _random_looking(value, name):
            continue
        add("generic_secret", f"high-entropy value assigned to {name}", value, match.start(3), match.end(3))
    hits.sort(key=lambda hit: (hit.line, hit.start))
    return hits


def mask_secrets(text: str) -> tuple[str, list[SecretHit]]:
    """The text with every secret replaced by its masked form (tool outputs before they are shown / stored)."""
    if not text:
        return text, []
    hits = scan_secrets(text, "", allow_fixtures=False)
    if not hits:
        return text, []
    pieces, last = [], 0
    for hit in sorted(hits, key=lambda h: h.start):
        if hit.start < last:
            continue
        pieces.append(text[last:hit.start])
        pieces.append(f"[secret masked: {hit.masked}]")
        last = hit.end
    pieces.append(text[last:])
    return "".join(pieces), hits


REDACTED = "[REDACTED secret]"
# Pieces of a private key a chunk boundary may have separated from the rest of the block (head or tail)
_KEY_MARK = r"-----{} [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
PRIVATE_KEY_FRAGMENT = re.compile(
    _KEY_MARK.format("BEGIN") + r"(?:\s*(?:[A-Za-z0-9+/=]{16,}|[\w-]+:[^\n]*))*(?:\s*" + _KEY_MARK.format("END") + ")?")
# The tail of a key (base64 lines, then the END mark) is matched BACKWARDS from each END mark: a forward pattern
# "(run\s*)+END" backtracks exponentially (and is quadratic even when unambiguous) on long base64-like text without
# the mark, e.g. a data URL or a minified script in a web page
PRIVATE_KEY_END = re.compile(_KEY_MARK.format("END"))
_REVERSED_KEY_LINES = re.compile(r"\s*[A-Za-z0-9+/=]{16,}(?:\s+[A-Za-z0-9+/=]{16,})*")
KEY_TAIL_WINDOW = 16384                         # characters looked at before an END mark (a key is a few KB)


def _key_tail_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of each "base64 lines + END mark" tail, linear in the text."""
    spans = []
    for mark in PRIVATE_KEY_END.finditer(text):
        window_start = max(0, mark.start() - KEY_TAIL_WINDOW)
        before = text[window_start:mark.start()][::-1]
        lines = _REVERSED_KEY_LINES.match(before)
        if lines and lines.group(0).strip():
            spans.append((mark.start() - lines.end(), mark.end()))
    return spans


def redact_secrets(text: str, placeholder: str = REDACTED) -> tuple[str, int]:
    """
    The text with high-confidence secrets replaced by a placeholder (documents before indexing: the rest of the text
    stays searchable); (text, number of secrets). Known-prefix keys, private keys, passwords in URLs / connection
    strings and entropy-checked assignments; NAME_KEY=value lines only when the value is not a plain word (prose such
    as "API_KEY: required" is kept). A multi-line secret keeps its line breaks (the line numbers of code stay right).
    """
    if not text:
        return text, 0
    count = 0

    def fragment(match: re.Match) -> str:
        nonlocal count
        count += 1
        return placeholder + "\n" * match.group(0).count("\n")

    if "PRIVATE KEY" in text:                  # every fragment carries a key mark: no regex pass over other texts
        text = PRIVATE_KEY_FRAGMENT.sub(fragment, text)
        tails = _key_tail_spans(text)
        if tails:
            pieces, last = [], 0
            for start, end in tails:
                pieces += [text[last:start], placeholder + "\n" * text.count("\n", start, end)]
                last = end
                count += 1
            text = "".join(pieces + [text[last:]])
    spans = [(hit.start, hit.end) for hit in scan_secrets(text, "", allow_fixtures=False)
             if hit.end > hit.start and not (hit.rule == "env_secret" and re.fullmatch(r"[A-Za-z]+", text[hit.start:hit.end]))]
    if not spans:
        return text, count
    pieces, last = [], 0
    for start, end in sorted(spans):
        if start < last:
            continue
        pieces += [text[last:start], placeholder + "\n" * text.count("\n", start, end)]
        last = end
        count += 1
    pieces.append(text[last:])
    return "".join(pieces), count


# --------------------------------------------------------------------------- #
# .gitignore (env files kept out of version control are the right place for secrets)
# --------------------------------------------------------------------------- #

def _gitignore_patterns(root: Path, relative: str) -> list[tuple[Path, str]]:
    patterns = []
    folder = root
    for part in [""] + list(Path(relative).parts[:-1]):
        folder = folder / part if part else folder
        try:
            lines = (folder / ".gitignore").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        patterns += [(folder, line.strip()) for line in lines if line.strip() and not line.lstrip().startswith("#")]
    return patterns


def is_gitignored(root: Path, relative: str, use_git: bool = True) -> bool:
    """True when git (or the .gitignore files, when git is not available) ignores the file.
    use_git=False: the .gitignore files only (no subprocess: safe on the event loop)."""
    root = Path(root)
    if use_git and (root / ".git").exists() and shutil.which("git"):
        try:
            from engine.sandbox.git_safety import git_argv  # the repository's own config never runs programs

            done = subprocess.run(git_argv(root, "check-ignore", "-q", "--no-index", relative, cwd_option=False),
                                  cwd=root, capture_output=True, timeout=10)
            if done.returncode in (0, 1):
                return done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    ignored = False
    for folder, pattern in _gitignore_patterns(root, relative):
        negate = pattern.startswith("!")
        pattern = pattern[1:] if negate else pattern
        try:
            local = (root / relative).relative_to(folder).as_posix()
        except ValueError:
            continue
        anchored = pattern.startswith("/") or "/" in pattern.rstrip("/")
        pattern = pattern.strip("/")
        candidates = [local] if anchored else [local, *Path(local).parts]
        if any(fnmatch.fnmatch(c, pattern) or fnmatch.fnmatch(c, pattern + "/*") for c in candidates):
            ignored = not negate
    return ignored


def secret_note(hits: list[SecretHit]) -> str:
    """Immediate note after an edit that wrote a secret (the value is masked)."""
    if not hits:
        return ""
    lines = ["[Security check after your edit] You wrote secret values into project files:"]
    lines += [f"- {hit.text()}" for hit in hits[:8]]
    lines.append(SECRET_ADVICE)
    return "\n".join(lines)
