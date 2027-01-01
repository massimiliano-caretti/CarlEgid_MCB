"""
Canonical remedies of security findings: the fix next to the problem.

A large model knows that bandit B602 means "pass a list, drop shell=True"; a small one often "fixes" a finding by
renaming a variable, adding `# nosec`, or wrapping the call in try/except. The verification layer
(engine/coding/verification/security_gate.py) already says WHAT is wrong; this table says HOW it is fixed, in one
or two lines with a tiny example, language-aware where the idiom differs (Python vs JavaScript / TypeScript).

    remedy_for(finding)          Finding (findings.py), SastIssue-like object, or a dict with rule / kind / message
                                 (and optionally file / language) -> "Fix: ..." text ("" when nothing is known)
    with_remedies(text)          appends a "Fix: ..." line after every finding line "file:line: [tool rule] ..."
    with_remedies([findings])    Finding.for_model() blocks, each followed by its remedies

Lookup order: exact rule id (built-in rules of security_gate, bandit test ids), finding kind (secret_leak,
vulnerable_dependency, license_issue), then keywords of the rule id / message (semgrep categories: SQL injection,
path traversal, XSS, command injection, SSRF, open redirect, deserialization, weak hash, TLS). Deterministic,
never raises.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

PYTHON, JAVASCRIPT, GO = "python", "javascript", "go"
PY_SUFFIXES = {".py", ".pyw", ".pyi"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"}
MAX_REMEDIES_PER_TEXT = 12

# Canonical fixes by topic: {language or "any": text}
SQL_FIX = {
    PYTHON: "Use query parameters, never string formatting: cur.execute(\"SELECT * FROM t WHERE id = ?\", (user_id,)) "
            "(%s placeholders for psycopg/MySQL; SQLAlchemy: text(\"... :id\").bindparams(id=user_id)). Table/column "
            "names cannot be parameters: map them from an allow-list.",
    JAVASCRIPT: "Use placeholders with a values array: db.query(\"SELECT * FROM t WHERE id = $1\", [userId]) "
                "(? for mysql/sqlite). Table/column names: pick them from an allow-list, never from input.",
}
SHELL_FIX = {
    PYTHON: "Pass an argument list without a shell: subprocess.run([\"git\", \"log\", branch], check=True). If a shell "
            "is unavoidable, quote every value with shlex.quote().",
    JAVASCRIPT: "Use execFile/spawn with an argument array (no shell): execFile(\"git\", [\"log\", branch], cb).",
}
PATH_FIX = {
    PYTHON: "Resolve and confine the path: p = (BASE / name).resolve(); if not p.is_relative_to(BASE.resolve()): "
            "raise ValueError(\"path outside the allowed folder\"). Never join raw user input to a folder.",
    JAVASCRIPT: "Resolve and confine the path: const p = path.resolve(BASE, name); if (!p.startsWith(path.resolve(BASE) "
                "+ path.sep)) throw new Error(\"bad path\").",
}
XSS_FIX = {
    PYTHON: "Escape on output: keep template autoescaping on (Jinja2 Environment(autoescape=select_autoescape())), "
            "use markupsafe.escape(value) / html.escape(value); never mark user data as safe (Markup, |safe).",
    JAVASCRIPT: "Insert text, not HTML: el.textContent = value (or build nodes with createElement). When HTML is "
                "required, sanitize it (DOMPurify.sanitize(html)); in React avoid dangerouslySetInnerHTML.",
}
EVAL_FIX = {
    PYTHON: "Do not evaluate data: parse it (json.loads, ast.literal_eval for Python literals, int()/float()), or map "
            "names to functions with a dict: ops = {\"add\": add}; ops[name](a, b).",
    JAVASCRIPT: "Do not evaluate data: JSON.parse(text), or map names to functions: const ops = {add}; ops[name](a, b).",
}
DESERIALIZE_FIX = {
    "any": "Never unpickle/deserialize untrusted data: use JSON (json.loads / JSON.parse) and validate the fields; "
           "if pickle is unavoidable, sign the payload (hmac) and verify before loading.",
}
YAML_FIX = {"any": "Use yaml.safe_load(text) (or yaml.load(text, Loader=yaml.SafeLoader))."}
TLS_FIX = {
    PYTHON: "Keep certificate verification on (remove verify=False / CERT_NONE); for a private CA pass its bundle: "
            "requests.get(url, verify=\"/path/ca.pem\").",
    JAVASCRIPT: "Keep certificate verification on (remove rejectUnauthorized: false / NODE_TLS_REJECT_UNAUTHORIZED=0); "
                "for a private CA pass ca: fs.readFileSync(\"ca.pem\").",
    GO: "Remove InsecureSkipVerify; for a private CA set tls.Config{RootCAs: pool} with the CA certificate.",
}
PASSWORD_HASH_FIX = {
    PYTHON: "Hash passwords with a slow salted KDF: hashlib.scrypt(pw, salt=os.urandom(16), n=2**14, r=8, p=1), or "
            "bcrypt / argon2-cffi; compare with hmac.compare_digest.",
    JAVASCRIPT: "Hash passwords with crypto.scrypt(pw, salt, 64, cb) (or bcrypt / argon2); compare with "
                "crypto.timingSafeEqual.",
}
WEAK_HASH_FIX = {
    PYTHON: "Use hashlib.sha256 for integrity; if MD5/SHA1 is only a non-security checksum say so: "
            "hashlib.md5(data, usedforsecurity=False). Passwords: hashlib.scrypt / bcrypt / argon2.",
    JAVASCRIPT: "Use createHash(\"sha256\"); passwords: crypto.scrypt / bcrypt / argon2.",
}
TEMP_FIX = {
    PYTHON: "Use the tempfile API: with tempfile.NamedTemporaryFile(delete=False) as f: ... or tempfile.mkdtemp(); "
            "never a fixed /tmp path or tempfile.mktemp().",
    JAVASCRIPT: "Use fs.mkdtempSync(path.join(os.tmpdir(), \"app-\")) instead of a fixed /tmp path.",
}
SECRET_FIX = {
    PYTHON: "Read it from the environment: API_KEY = os.environ[\"API_KEY\"] (real value only in a gitignored .env); "
            "remove the literal and rotate the secret if it was ever shared.",
    JAVASCRIPT: "Read it from the environment: const apiKey = process.env.API_KEY (real value only in a gitignored "
                ".env); remove the literal and rotate the secret if it was ever shared.",
}
RANDOM_FIX = {
    PYTHON: "For tokens, passwords and keys use the secrets module: secrets.token_urlsafe(32), secrets.randbelow(n); "
            "random is fine only for non-security uses.",
    JAVASCRIPT: "For tokens use crypto.randomBytes(32).toString(\"hex\") or crypto.randomUUID(), not Math.random().",
}
ASSERT_FIX = {PYTHON: "assert is removed under python -O: for real checks raise an exception: "
                      "if not user.is_admin: raise PermissionError(\"admin only\"). (Fine in tests.)"}
SSRF_FIX = {"any": "Do not fetch user-supplied URLs directly: allow-list scheme and host, resolve the host and reject "
                   "private/loopback addresses, disable redirects or re-check each hop."}
REDIRECT_FIX = {"any": "Redirect only to relative paths or allow-listed hosts: check urlparse(target).netloc in "
                       "ALLOWED_HOSTS (new URL(target, base).host in JavaScript) before redirecting."}
BIND_FIX = {"any": "Bind to 127.0.0.1 unless the service must be reachable from the network (then make it "
                   "configurable and protected)."}
XML_FIX = {PYTHON: "Parse untrusted XML with defusedxml (defusedxml.ElementTree.fromstring) to block entity attacks; "
                   "with the standard library alone, reject DOCTYPE/ENTITY declarations before parsing.",
           JAVASCRIPT: "Disable external entities / DTD processing in the XML parser (e.g. libxmljs noent: false)."}
REQUEST_TIMEOUT_FIX = {PYTHON: "Always pass a timeout: requests.get(url, timeout=10)."}
JINJA_FIX = {PYTHON: "Turn autoescaping on: Environment(loader=..., autoescape=select_autoescape([\"html\", \"xml\"]))."}
DEBUG_FIX = {"any": "Never run with debug on in production: app.run(debug=os.environ.get(\"FLASK_DEBUG\") == \"1\")."}
VULN_DEP_FIX = {"any": "Upgrade to the fixed version shown by the audit (pin it in the manifest and the lockfile), or "
                       "replace the package; do not silence the audit."}
LICENSE_FIX = {"any": "Prefer a package with a permissive license (MIT, BSD, Apache-2.0), or ask the user before "
                      "keeping this one."}
NEW_FUNCTION_FIX = {JAVASCRIPT: "Do not build code from strings (new Function, setTimeout(\"code\")): pass a real "
                                "function, or map names to functions."}
MUTANT_FIX = {"any": "Add a test that asserts the exact behaviour of the changed line (it must fail on the mutant)."}

# Exact rule ids: built-in rules of security_gate.py and bandit test ids
RULES: dict[str, dict[str, str]] = {
    # security_gate built-in SAST rules
    "py-eval-input": EVAL_FIX, "py-eval": EVAL_FIX, "js-eval-input": EVAL_FIX, "js-eval": EVAL_FIX,
    "js-new-function": NEW_FUNCTION_FIX,
    "py-shell-format": SHELL_FIX, "py-os-system-format": SHELL_FIX, "py-shell-true": SHELL_FIX,
    "js-exec-template": SHELL_FIX,
    "py-sql-format": SQL_FIX, "py-sql-fstring": SQL_FIX, "js-sql-template": SQL_FIX,
    "py-yaml-unsafe": YAML_FIX, "py-yaml-load": YAML_FIX,
    "py-pickle": DESERIALIZE_FIX,
    "py-tls-off": TLS_FIX, "js-tls-off": TLS_FIX, "go-tls-off": TLS_FIX,
    "py-weak-password-hash": PASSWORD_HASH_FIX, "js-weak-password-hash": PASSWORD_HASH_FIX,
    "py-mktemp": TEMP_FIX, "hardcoded-tmp": TEMP_FIX,
    "js-inner-html": XSS_FIX, "js-insert-html": XSS_FIX,
    # bandit
    "B101": ASSERT_FIX, "B102": EVAL_FIX, "B104": BIND_FIX,
    "B105": SECRET_FIX, "B106": SECRET_FIX, "B107": SECRET_FIX,
    "B108": TEMP_FIX, "B113": REQUEST_TIMEOUT_FIX, "B201": DEBUG_FIX,
    "B301": DESERIALIZE_FIX, "B302": DESERIALIZE_FIX, "B403": DESERIALIZE_FIX,
    "B303": WEAK_HASH_FIX, "B324": WEAK_HASH_FIX,
    "B306": TEMP_FIX, "B307": EVAL_FIX,
    "B310": SSRF_FIX, "B311": RANDOM_FIX,
    "B313": XML_FIX, "B314": XML_FIX, "B318": XML_FIX, "B320": XML_FIX, "B405": XML_FIX, "B408": XML_FIX,
    "B410": XML_FIX,
    "B323": TLS_FIX, "B501": TLS_FIX, "B502": TLS_FIX, "B503": TLS_FIX,
    "B506": YAML_FIX,
    "B602": SHELL_FIX, "B603": SHELL_FIX, "B604": SHELL_FIX, "B605": SHELL_FIX, "B606": SHELL_FIX,
    "B607": {PYTHON: "Call the executable by its full path (shutil.which(\"git\") resolved once) with an argument list."},
    "B404": SHELL_FIX,
    "B608": SQL_FIX, "B610": SQL_FIX, "B611": SQL_FIX,
    "B701": JINJA_FIX, "B702": XSS_FIX, "B703": XSS_FIX,
}
# Finding kinds without a rule id (findings.py)
KINDS: dict[str, dict[str, str]] = {
    "secret_leak": SECRET_FIX, "vulnerable_dependency": VULN_DEP_FIX, "license_issue": LICENSE_FIX,
    "surviving_mutant": MUTANT_FIX,
}
# Keywords of rule ids / messages (semgrep and other tools): first match wins
KEYWORDS: tuple[tuple[re.Pattern, dict[str, str]], ...] = (
    (re.compile(r"sql|sqli\b", re.I), SQL_FIX),
    (re.compile(r"path[-_ ]?traversal|directory[-_ ]traversal|\.\./|zip[-_ ]?slip|tainted[-_ ]path", re.I), PATH_FIX),
    (re.compile(r"\bxss\b|cross[-_ ]site[-_ ]script|innerhtml|dangerouslysetinnerhtml|autoescape|mark_safe|\|safe", re.I), XSS_FIX),
    # Python's exec() before the shell rule: its "exec" would otherwise match the shell rule's exec / execSync
    (re.compile(r"exec[-_ ]?used|use of exec\b|exec[-_ ]detected|\bexec\(\)", re.I), EVAL_FIX),
    (re.compile(r"command[-_ ]injection|shell[-_ ]?(=|true|injection)|subprocess|os[-_.]system|child[-_ ]process|exec(sync)?", re.I), SHELL_FIX),
    (re.compile(r"ssrf|server[-_ ]side[-_ ]request", re.I), SSRF_FIX),
    (re.compile(r"open[-_ ]redirect", re.I), REDIRECT_FIX),
    (re.compile(r"pickle|deserializ|marshal|unserialize", re.I), DESERIALIZE_FIX),
    (re.compile(r"yaml", re.I), YAML_FIX),
    (re.compile(r"\beval\b|code[-_ ]injection|exec\(", re.I), EVAL_FIX),
    (re.compile(r"passw\w*[-_ ]hash|password.*(md5|sha1)", re.I), PASSWORD_HASH_FIX),
    (re.compile(r"\bmd5\b|\bsha1\b|weak[-_ ]hash|insecure[-_ ]hash", re.I), WEAK_HASH_FIX),
    (re.compile(r"verify\s*=\s*false|cert[-_ ]?none|tls|ssl|certificate", re.I), TLS_FIX),
    (re.compile(r"hard[-_ ]?coded[-_ ](password|secret|key|token|credential)|secret|api[-_ ]?key", re.I), SECRET_FIX),
    (re.compile(r"insecure[-_ ]random|math\.random|\brandom\b", re.I), RANDOM_FIX),
    (re.compile(r"mktemp|/tmp\b|temp(orary)?[-_ ]file", re.I), TEMP_FIX),
    (re.compile(r"xxe|xml[-_ ]external|defusedxml", re.I), XML_FIX),
)
FINDING_LINE = re.compile(r"^(?P<file>[^\s:][^:\n]*?):(?P<line>\d+): \[(?P<tool>[\w.-]+) (?P<rule>[^\]\s]+)\]\s*(?P<message>.*)$",
                          re.MULTILINE)


def language_for(file: str = "", language: str = "") -> str:
    """python | javascript | go | "" from an explicit language or the file suffix."""
    lowered = (language or "").lower()
    if lowered in ("py", PYTHON):
        return PYTHON
    if lowered in ("js", "ts", JAVASCRIPT, "typescript", "node"):
        return JAVASCRIPT
    if lowered in (GO, "golang"):
        return GO
    suffix = Path(str(file or "")).suffix.lower()
    if suffix in PY_SUFFIXES:
        return PYTHON
    if suffix in JS_SUFFIXES:
        return JAVASCRIPT
    if suffix == ".go":
        return GO
    return ""


def _language_of_rule(rule: str) -> str:
    if rule.startswith("py-") or re.fullmatch(r"B\d{3}", rule.upper()):
        return PYTHON                                   # built-in Python rules, bandit test ids
    if rule.startswith("js-"):
        return JAVASCRIPT
    return GO if rule.startswith("go-") else ""


def _pick(table: dict[str, str], language: str) -> str:
    if language and language in table:
        return table[language]
    if "any" in table:
        return table["any"]
    if language:
        return ""                                       # no idiom for this language: better nothing than a wrong one
    return table.get(PYTHON) or next(iter(table.values()), "")


def remedy_text(rule: str = "", kind: str = "", message: str = "", file: str = "", language: str = "") -> str:
    """The canonical fix (without the "Fix: " prefix), "" when nothing is known."""
    lang = language_for(file, language)
    if not lang and rule:
        lang = _language_of_rule(rule)
    table = (RULES.get(rule) or RULES.get(rule.upper())) if rule else None
    if table is None and kind:
        table = KINDS.get(kind)
    if table is None:
        haystack = f"{rule} {message}"
        table = next((fix for pattern, fix in KEYWORDS if pattern.search(haystack)), None)
    return _pick(table, lang) if table else ""


def _field(finding: Any, name: str) -> str:
    if isinstance(finding, dict):
        return str(finding.get(name) or "")
    return str(getattr(finding, name, "") or "")


def remedy_for(finding: Any) -> str:
    """
    "Fix: ..." for one finding: a Finding (its detail lines are parsed, one fix per distinct rule), a SastIssue-like
    object (tool / rule / file / message) or a dict with rule / kind / message (/ file / language). "" if unknown.
    """
    try:
        details = _field(finding, "details")
        if details and FINDING_LINE.search(details):
            fixes = _fixes_in_text(details)
            if fixes:
                return "\n".join(f"Fix ({rule}): {text}" for rule, text in fixes)
        files = finding.get("files") if isinstance(finding, dict) else getattr(finding, "files", None)
        file = _field(finding, "file") or (str(files[0]) if isinstance(files, (list, tuple)) and files else "")
        text = remedy_text(_field(finding, "rule") or _field(finding, "test_id") or _field(finding, "check_id"),
                           _field(finding, "kind"), f"{_field(finding, 'message')} {details[:300]}", file,
                           _field(finding, "language"))
        return f"Fix: {text}" if text else ""
    except Exception as exc:
        logger.debug("Remedy lookup failed: %s", exc)
        return ""


def _fixes_in_text(text: str) -> list[tuple[str, str]]:
    """(rule, fix) for the distinct (rule, language) pairs of the finding lines in a text."""
    seen, fixes = set(), []
    for match in FINDING_LINE.finditer(text or ""):
        rule, file = match.group("rule"), match.group("file")
        key = (rule, language_for(file))
        if key in seen:
            continue
        seen.add(key)
        fix = remedy_text(rule, "", match.group("message"), file)
        if fix:
            fixes.append((rule, fix))
        if len(fixes) >= MAX_REMEDIES_PER_TEXT:
            break
    return fixes


def with_remedies(text_or_findings: str | Iterable[Any]) -> str:
    """
    Text: every finding line "file:line: [tool rule] message" is followed by "  Fix: ..." (once per rule and
    language). Findings: their for_model() blocks (or str()) each followed by the remedies. Never raises.
    """
    try:
        if isinstance(text_or_findings, str):
            return _annotate(text_or_findings)
        blocks = []
        for finding in text_or_findings or []:
            body = finding.for_model() if hasattr(finding, "for_model") else str(finding)
            fix = remedy_for(finding)
            blocks.append(body + ("\n  " + fix.replace("\n", "\n  ") if fix and "Fix" not in body else ""))
        return "\n".join(blocks)
    except Exception as exc:
        logger.debug("Remedies not added: %s", exc)
        return text_or_findings if isinstance(text_or_findings, str) else ""


def _annotate(text: str) -> str:
    seen: set[tuple[str, str]] = set()
    added = 0
    output: list[str] = []
    for line in text.splitlines():
        output.append(line)
        match = FINDING_LINE.match(line.strip())
        if not match or added >= MAX_REMEDIES_PER_TEXT:
            continue
        key = (match.group("rule"), language_for(match.group("file")))
        if key in seen:
            continue
        seen.add(key)
        fix = remedy_text(match.group("rule"), "", match.group("message"), match.group("file"))
        if fix:
            indent = line[:len(line) - len(line.lstrip())]
            output.append(f"{indent}  Fix: {fix}")
            added += 1
    return "\n".join(output)
