"""
Deterministic security / quality gate of a coding turn: no model judgement, only patterns and installed tools.

  area           when                                                   blocking
  secrets        every level (light too) on the turn's changed files;    a NEW secret in a file that is not a
                 also every tool output before it is shown / stored      gitignored .env-like file (secret_leak)
                 (mask_secrets: the value is never printed)
  dependencies   standard+ when a manifest / lockfile changed,           NEW vulnerable packages of severity
                 thorough always (pip-audit or safety, npm audit,        high / critical (vulnerable_dependency)
                 cargo audit, govulncheck, dotnet list package
                 --vulnerable, bundle-audit: whatever is installed)
  sast           standard+: bandit, semgrep (only with local rules),     high + clear-cut built-in patterns
                 built-in rules on the changed files                     (insecure_code); the rest are warnings
  licenses       when a manifest changed, thorough always: licenses of   only when agent.security_license_blocking
                 the NEW dependencies from the installed metadata        (license_issue; warnings otherwise)

Only what the turn INTRODUCED is reported: the same scan runs on the original version of the changed files
(restore point of the turn) and what was already there is not blamed on the turn. Nothing is ever installed; a
tool that is missing, or that needs the network and cannot reach it, is reported as "not run"; outcome.statuses
gives each tool / area passed | findings | timeout | not_run (check_status.py), outcome.missing the optional tools
not installed (bandit, semgrep with local rules, the external secret scanners).

    gate = SecurityGate(root, level="standard", python=sys.executable, executor=..., work_dir=Path(...))
    outcome = await gate.check({"app.py": "old text", "requirements.txt": None}, allowance=lambda: 60.0)
    outcome.findings()        # list[Finding] (findings.py kinds secret_leak, vulnerable_dependency, ...)
    outcome.to_dict()         # card data ("security" of the verification card)

    masked, hits = mask_secrets(text)          # tool outputs: secrets replaced by a masked form
    hits = scan_secrets(text, "config.py")     # SecretHit(rule, file, line, masked, ...)
    sbom = build_sbom(root, python=...)        # CycloneDX 1.5 JSON (dict), generate_sbom tool

Facade: the code lives in engine/coding/verification/security/ (common, secret_scan, sast, dependencies,
vulnerabilities, licenses, sbom, outcome, gate); every name is re-exported here, import from this module.
"""

from __future__ import annotations

from engine.coding.verification.security.common import (  # noqa: F401
    HIGH,
    LIGHT,
    LOW,
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_ROWS,
    MEDIUM,
    MIN_TOOL_S,
    NO_COLOR_ENV,
    SKIPPED_DIRS,
    STANDARD,
    THOROUGH,
    TOOL_TIMEOUT_S,
    Executor,
    _clean_name,
    _json_in,
    _read,
    _relative_in,
)
from engine.coding.verification.security.dependencies import (  # noqa: F401
    CARGO,
    GEM,
    GO,
    LOCKFILES,
    MANIFESTS,
    NPM,
    NUGET,
    PYPI,
    REQUIREMENT_LINE,
    _pep508,
    _requirements,
    is_manifest,
    new_dependencies,
    normalize_name,
    parse_dependencies,
    project_dependencies,
)
from engine.coding.verification.security.gate import (  # noqa: F401
    SecurityGate,
)
from engine.coding.verification.security.licenses import (  # noqa: F401
    DEFAULT_LICENSE_ALLOW,
    LICENSE_ALIASES,
    PYTHON_LICENSES_SCRIPT,
    LicenseRow,
    cargo_license,
    license_verdict,
    normalize_license,
    npm_license,
)
from engine.coding.verification.security.outcome import (  # noqa: F401
    SecurityOutcome,
)
from engine.coding.verification.security.sast import (  # noqa: F401
    BANDIT_SEVERITY,
    COMMENT_LINE,
    GO_SUFFIXES,
    JS_SUFFIXES,
    PY_SUFFIXES,
    SAST_RULES,
    SEMGREP_SEVERITY,
    SQL,
    SUPERSEDED_BY,
    SastIssue,
    SastRule,
    _fstring,
    _quoted,
    _sast,
    builtin_sast,
    diff_issues,
    parse_bandit,
    parse_semgrep,
    semgrep_config,
)
from engine.coding.verification.security.sbom import (  # noqa: F401
    build_sbom,
    purl,
)
from engine.coding.verification.security.secret_scan import (  # noqa: F401
    ALLOW_MARKERS,
    CODE_REFERENCE,
    ENV_ASSIGNMENT,
    ENV_ASSIGNMENT_SUFFIXES,
    EXAMPLE_SUFFIXES,
    FIXTURE_DIRS,
    GENERIC_ASSIGNMENT,
    KNOWN_PREFIXES,
    PLACEHOLDER_WORDS,
    SECRET_ADVICE,
    SECRET_NAME,
    SECRET_RULES,
    TRIVIAL_VALUES,
    SecretHit,
    SecretRule,
    _allowed_line,
    _env_rule_applies,
    _fingerprint,
    _gitignore_patterns,
    _jwt_example,
    _line_of,
    _placeholder,
    _random_looking,
    _rule,
    is_env_file,
    is_fixture_path,
    is_gitignored,
    mask,
    mask_secrets,
    scan_secrets,
    secret_note,
    shannon_entropy,
)
from engine.coding.verification.security.vulnerabilities import (  # noqa: F401
    DOTNET_ROW,
    NETWORK_FAILURE,
    Vulnerability,
    normalize_severity,
    parse_bundle_audit,
    parse_cargo_audit,
    parse_dotnet,
    parse_govulncheck,
    parse_npm_audit,
    parse_pip_audit,
    parse_safety,
)

__all__ = ["DEFAULT_LICENSE_ALLOW", "LicenseRow", "SastIssue", "SecretHit", "SecurityGate", "SecurityOutcome",
           "Vulnerability", "build_sbom", "builtin_sast", "diff_issues", "is_env_file", "is_fixture_path", "is_gitignored",
           "is_manifest", "license_verdict", "mask", "mask_secrets", "new_dependencies", "normalize_license",
           "parse_bandit", "parse_bundle_audit", "parse_cargo_audit", "parse_dependencies", "parse_dotnet",
           "parse_govulncheck", "parse_npm_audit", "parse_pip_audit", "parse_safety", "parse_semgrep",
           "project_dependencies", "purl", "scan_secrets", "secret_note", "shannon_entropy"]
