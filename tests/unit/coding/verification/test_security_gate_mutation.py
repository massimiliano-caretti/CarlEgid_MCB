"""
Deterministic security / quality gate (engine/coding/verification/security_gate.py) and change-focused mutation
testing (engine/coding/verification/mutation.py): secrets (patterns, entropy, allowlist, masking of tool outputs),
dependency audit with fake tool outputs, SAST built-ins on synthetic diffs, license policy, SBOM, mutation testing on
a tiny project, the JS mutator, the session / card integration and a MULTI-TURN chat through the real chat runner.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import VerificationSession
from engine.coding.verification import findings as F
from engine.coding.verification.mutation import (
    MutationTester,
    js_code_spans,
    js_mutants,
    mutants_for,
    python_mutants,
)
from engine.coding.verification.security_gate import (
    SecurityGate,
    build_sbom,
    builtin_sast,
    is_gitignored,
    license_verdict,
    mask,
    mask_secrets,
    new_dependencies,
    normalize_license,
    parse_bundle_audit,
    parse_cargo_audit,
    parse_dependencies,
    parse_dotnet,
    parse_govulncheck,
    parse_npm_audit,
    parse_pip_audit,
    parse_safety,
    scan_secrets,
    shannon_entropy,
)

# Secret-shaped test values are built from pieces so this file itself does not look like a leak to scanners
GITHUB = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
OPENAI = "sk-proj-" + "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4zAb7cDe0f"
AWS = "AKIA" + "Z7QRSTUVWXY23456"
STRIPE = "sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc"
ANTHROPIC = "sk-ant-api03-" + "Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0FeDcBa"
HF = "hf_" + "AbCdEfGhIjKlMnOpQrStUvWxYz12345678"
SLACK = "xoxb-" + "284716395021-Kq8sPz3mW1xNvT"
GENERIC = "q8Zr2Lm9Xv4Tb7Nc1Wp6Ks3Hd5"


def write(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Secrets: patterns, false positives, entropy, masking, allowlist
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("line, rule", [
    (f'TOKEN = "{GITHUB}"', "github_token"),
    (f"key = '{AWS}'", "aws_access_key"),
    (f'OPENAI = "{OPENAI}"', "openai_key"),
    (f'client = Anthropic(api_key="{ANTHROPIC}")', "anthropic_key"),
    (f"stripe.api_key = '{STRIPE}'", "stripe_key"),
    (f"HF = '{HF}'", "huggingface_token"),
    (f"slack = '{SLACK}'", "slack_token"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA" + "x" * 20 + "\n-----END RSA PRIVATE KEY-----", "private_key"),
    ('DB = "postgres://admin:' + 'S3cr3tPassw0rd@db.internal:5432/app"', "url_password"),
    ("conn = 'Server=db;Database=app;User Id=sa;Password=" + "Xk92mLq7Pz;'", "connection_string_password"),
    (f'api_key = "{GENERIC}"', "generic_secret"),
    ("jwt = 'eyJhbGciOiJIUzI1NiJ9." + "eyJ1c2VyIjoiYWxpY2UiLCJyb2xlIjoiYWRtaW4ifQ.4pcPyMDQ9o1PSyXnrXCjTwXyr4BSezdI1AVTmud2fU4'",
     "jwt"),
])
def test_secret_patterns_find_real_secrets(line, rule):
    hits = scan_secrets(line, "app/settings.py")
    assert [h.rule for h in hits] == [rule], hits
    assert hits[0].line >= 1 and hits[0].file == "app/settings.py"


@pytest.mark.parametrize("line", [
    "key = 'AKIAIOSFODNN7EXAMPLE'",                                    # documented example key
    'api_key = "your_api_key_here_1234567"', 'api_key = "dummy-key-for-the-tests-123"',
    'token = os.environ["GITHUB_TOKEN"]', "token = get_token()", 'secret_name = "my_secret_key_name"',
    'DB = "postgres://admin:${DB_PASSWORD}@db/app"', 'url = "https://user@example.com/x"',
    'commit = "' + "a" * 40 + '"', 'TOKEN = "ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"',
    ("jwt = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ"
     ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c'"),                 # the jwt.io example (John Doe)
    f'TOKEN = "{GITHUB}"  # gitleaks:allow',                            # explicit allow marker
])
def test_secret_false_positives_are_ignored(line):
    assert scan_secrets(line, "app/settings.py") == []


def test_fixture_and_example_paths_are_allowlisted():
    text = f'TOKEN = "{GITHUB}"\n'
    assert scan_secrets(text, "tests/fixtures/sample.py") == []
    assert scan_secrets(text, "config/settings.py.example") == []
    assert scan_secrets(text, "src/settings.py")


def test_env_assignments_and_trivial_values():
    text = "API_KEY=abcd1234efgh5678\nDB_PASSWORD=postgres\nSECRET_TOKEN=${FROM_VAULT}\nDEBUG=true\n"
    hits = scan_secrets(text, ".env")
    assert [(h.rule, h.line) for h in hits] == [("env_secret", 1)]
    assert scan_secrets("export STRIPE_SECRET=Zq8wPm3kLx9vRt2n\n", "deploy.sh")[0].rule == "env_secret"
    # in Python code NAME=value is code: only the entropy rule applies there
    assert scan_secrets("API_KEY=compute_key()\n", "app.py") == []


def test_entropy_and_masking_never_show_the_value():
    assert shannon_entropy("aaaaaaaa") == 0
    assert shannon_entropy(GENERIC) > 4
    assert shannon_entropy("abcdabcd") == pytest.approx(2.0)
    for value in (GITHUB, OPENAI, GENERIC, STRIPE):
        masked = mask(value)
        assert value not in masked and value[4:12] not in masked and f"[{len(value)} chars]" in masked
    assert mask(GITHUB).startswith("ghp_") and not mask(GENERIC).startswith(GENERIC[:2])
    hit = scan_secrets(f'API = "{OPENAI}"', "a.py")[0]
    assert OPENAI not in hit.text() and OPENAI not in json.dumps(hit.to_dict())


def test_tool_output_masking():
    from engine.coding.verification.loop_hooks import mask_tool_output
    from engine.tools.framework.base import ToolResult

    output = f"$ cat .env\nGITHUB_TOKEN={GITHUB}\nDB=postgres://u:S3cr3tPassw0rd@h/db\nnothing else here"
    masked, hits = mask_secrets(output)
    assert len(hits) == 2 and GITHUB not in masked and "S3cr3tPassw0rd" not in masked
    assert "[secret masked: ghp_********" in masked and "nothing else here" in masked
    result = ToolResult(output)
    assert mask_tool_output(result) == 2
    assert GITHUB not in result.output and "2 secret value(s) masked" in result.output
    clean = ToolResult("all tests passed")
    assert mask_tool_output(clean) == 0 and clean.output == "all tests passed"


def test_gate_reports_only_new_secrets_and_respects_gitignored_env(tmp_path):
    root = write(tmp_path / "p", {"old.py": f'KEY = "{AWS}"\n', ".gitignore": ".env\n"})
    original = {"old.py": f'KEY = "{AWS}"\n'}
    write(root, {"old.py": f'KEY = "{AWS}"\nGH = "{GITHUB}"\n', "new.py": f'OPENAI = "{OPENAI}"\n',
                 ".env": f"STRIPE_SECRET={STRIPE}\n", "deploy.env.sample": f"STRIPE_SECRET={STRIPE}\n"})
    changes = {**original, "new.py": None, ".env": None, "deploy.env.sample": None}
    gate = SecurityGate(root, level="light", work_dir=tmp_path / "w")
    gate.tool = lambda name: None                                 # the built-in rules only (gitleaks may be installed)
    outcome = run(gate.check(changes))
    blocking = sorted((h.file, h.line, h.rule) for h in outcome.blocking_secrets)
    assert blocking == [("new.py", 1, "openai_key"), ("old.py", 2, "github_token")]
    assert outcome.secrets_pre_existing == 1                       # the AWS key was already there
    allowed = [h for h in outcome.secrets if h.allowed]
    assert [(h.file, h.allowed) for h in allowed] == [(".env", "gitignored env file")]
    [finding] = [f for f in outcome.findings() if f.kind == F.SECRET_LEAK]
    assert finding.blocking and finding.severity == "error" and finding.lines == {"new.py": [1], "old.py": [2]}
    assert "new.py:1" in finding.details and "environment variable" in finding.details
    for value in (GITHUB, OPENAI, STRIPE):
        assert value not in json.dumps(outcome.to_dict()) and value not in finding.details
    # light level: no SAST / dependency audit
    assert outcome.checked == ["secrets"]


def test_env_file_not_ignored_is_blocking(tmp_path):
    root = write(tmp_path / "p", {".env": f"OPENAI_API_KEY={OPENAI}\n"})
    assert not is_gitignored(root, ".env")
    outcome = run(SecurityGate(root, level="light", work_dir=tmp_path / "w").check({".env": None}))
    assert [h.file for h in outcome.blocking_secrets] == [".env"]
    write(root, {".gitignore": "*.env\n.env\n"})
    assert is_gitignored(root, ".env") and is_gitignored(root, "sub/.env")


def test_external_secret_scanners_only_count_changed_lines(tmp_path, monkeypatch):
    root = write(tmp_path / "p", {"a.py": "x = 1\ny = 2\n"})
    write(root, {"a.py": "x = 1\ny = 2\nz = 3\n"})
    gate = SecurityGate(root, level="light", work_dir=tmp_path / "w")
    gate.tool = lambda name: "/usr/bin/trufflehog" if name == "trufflehog" else None

    async def executor(command, cwd, timeout, env):
        folder = command[2]
        lines = [{"SourceMetadata": {"Data": {"Filesystem": {"file": f"{folder}/a.py", "line": number}}},
                  "DetectorName": "Custom", "Raw": "Zk29sQp3LmXv8TnR4w"} for number in (1, 3)]
        return 0, "\n".join(json.dumps(line) for line in lines)

    gate.executor = executor
    outcome = run(gate.check({"a.py": "x = 1\ny = 2\n"}))
    assert [(h.file, h.line, h.source) for h in outcome.secrets] == [("a.py", 3, "trufflehog")]
    assert "trufflehog" in outcome.checked and "Zk29sQp3LmXv8TnR4w" not in json.dumps(outcome.to_dict())


# --------------------------------------------------------------------------- #
# SAST built-ins (only issues introduced by the turn)
# --------------------------------------------------------------------------- #

PY_SAST = '''import subprocess, os, yaml, pickle, hashlib, requests
x = eval(input("value: "))
subprocess.run(f"ls {folder}", shell=True)
os.system("rm -rf " + path)
cursor.execute(f"SELECT * FROM users WHERE id = {user_id}")
cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
data = yaml.load(text, Loader=yaml.Loader)
safe = yaml.safe_load(text)
obj = pickle.loads(blob)
requests.get(url, verify=False)
digest = hashlib.md5(password.encode()).hexdigest()
log = open("/tmp/app.log", "w")
# eval(input()) in a comment is fine
'''
JS_SAST = '''const { exec } = require("child_process");
el.innerHTML = userText;
el.innerHTML = "<b>static</b>";
eval(req.query.code);
const f = new Function("a", body);
exec(`ls ${dir}`);
db.query(`SELECT * FROM t WHERE id = ${id}`);
db.query("SELECT * FROM t WHERE id = ?", [id]);
const agent = new https.Agent({ rejectUnauthorized: false });
const m = /abc/.exec(text);
'''


def test_builtin_sast_rules_python():
    found = {(i.line, i.rule): i for i in builtin_sast("app.py", PY_SAST)}
    expected_blocking = {(2, "py-eval-input"), (3, "py-shell-format"), (4, "py-os-system-format"),
                         (5, "py-sql-format"), (7, "py-yaml-unsafe"), (11, "py-weak-password-hash")}
    assert expected_blocking <= {key for key, issue in found.items() if issue.blocking}
    warnings = {key for key, issue in found.items() if not issue.blocking}
    assert {(9, "py-pickle"), (10, "py-tls-off"), (12, "hardcoded-tmp")} <= warnings
    assert not any(line in (6, 8, 13) for line, _ in found)          # parameters, safe_load, comment
    assert (2, "py-eval") not in found                               # the specific rule hides the generic one


def test_builtin_sast_rules_javascript():
    found = {(i.line, i.rule): i.blocking for i in builtin_sast("server.js", JS_SAST)}
    assert found[(4, "js-eval-input")] and found[(6, "js-exec-template")] and found[(7, "js-sql-template")]
    assert found[(2, "js-inner-html")] is False and found[(5, "js-new-function")] is False
    assert found[(9, "js-tls-off")] is False
    assert not any(line in (3, 8, 10) for line, _ in found)
    # exec of a template string without child_process in the file is a regex exec, not a shell
    assert builtin_sast("x.js", "const r = re.exec(`${a}`);\n") == []


def test_sast_reports_only_issues_introduced_by_the_turn(tmp_path):
    before = "import os\nx = eval(input())\n"
    root = write(tmp_path / "p", {"tool.py": before + 'os.system("ls " + folder)\nlog = open("/tmp/x.log")\n',
                                  "tests/test_tool.py": "x = eval(input())\n"})
    gate = SecurityGate(root, level="standard", work_dir=tmp_path / "w")
    gate.tool = lambda name: None                                 # the built-in rules only (bandit may be installed)
    outcome = run(gate.check({"tool.py": before, "tests/test_tool.py": None}))
    assert [(i.line, i.rule) for i in outcome.sast] == [(3, "py-os-system-format"), (4, "hardcoded-tmp")]
    assert outcome.sast_pre_existing == 1                            # eval(input()) was already there
    kinds = [(f.kind, f.blocking) for f in outcome.findings()]
    assert (F.INSECURE_CODE, True) in kinds and (F.INSECURE_CODE, False) in kinds
    assert "built-in rules" in outcome.checked


def test_bandit_and_semgrep_outputs_are_diffed(tmp_path):
    root = write(tmp_path / "p", {"a.py": "import pickle\npickle.loads(b)\nx = 1\n"})
    gate = SecurityGate(root, level="standard", work_dir=tmp_path / "w")
    gate.tool = lambda name: f"/usr/bin/{name}" if name == "bandit" else None
    seen = []

    async def executor(command, cwd, timeout, env):
        text = (Path(cwd) / "a.py").read_text()
        seen.append(text)
        results = [{"filename": "a.py", "test_id": "B301", "issue_severity": "MEDIUM", "issue_confidence": "HIGH",
                    "issue_text": "Pickle is unsafe", "line_number": 2, "code": "2 pickle.loads(b)\n"}]
        if "subprocess" in text:
            results.append({"filename": "./a.py", "test_id": "B602", "issue_severity": "HIGH", "issue_confidence": "HIGH",
                            "issue_text": "shell=True", "line_number": 4, "code": "4 subprocess.call(c, shell=True)\n"})
        return 0, json.dumps({"results": results})

    gate.executor = executor
    write(root, {"a.py": "import pickle\npickle.loads(b)\nimport subprocess\nsubprocess.call(c, shell=True)\n"})
    outcome = run(gate.check({"a.py": "import pickle\npickle.loads(b)\nx = 1\n"}))
    bandit = [i for i in outcome.sast if i.tool == "bandit"]
    assert [(i.rule, i.line, i.blocking) for i in bandit] == [("B602", 4, True)]
    assert len(seen) == 2 and "bandit" in outcome.checked             # current + original version


# --------------------------------------------------------------------------- #
# Dependencies: manifests, fake audit tools, offline
# --------------------------------------------------------------------------- #

def test_manifest_parsers_and_new_dependencies(tmp_path):
    assert parse_dependencies("requirements.txt", "Django==2.2.0\nrequests>=2.0  # http\n-r other.txt\n") == {
        ("pypi", "django"): "2.2.0", ("pypi", "requests"): "2.0"}
    package = json.dumps({"dependencies": {"left-pad": "^1.3.0"}, "devDependencies": {"@types/node": "20.1.0"}})
    assert parse_dependencies("package.json", package) == {("npm", "left-pad"): "^1.3.0", ("npm", "@types/node"): "20.1.0"}
    lock = json.dumps({"packages": {"": {}, "node_modules/lodash": {"version": "4.17.20", "license": "MIT"}}})
    assert parse_dependencies("package-lock.json", lock) == {("npm", "lodash"): "4.17.20"}
    assert parse_dependencies("Cargo.lock", '[[package]]\nname = "serde"\nversion = "1.0.1"\n') == {("cargo", "serde"): "1.0.1"}
    assert parse_dependencies("go.mod", "module x\nrequire (\n\tgithub.com/pkg/errors v0.9.1\n)\n") == {
        ("golang", "github.com/pkg/errors"): "v0.9.1"}
    assert parse_dependencies("Gemfile.lock", "GEM\n  specs:\n    rack (2.0.1)\n") == {("gem", "rack"): "2.0.1"}
    assert parse_dependencies("app.csproj", '<PackageReference Include="Newtonsoft.Json" Version="12.0.1" />') == {
        ("nuget", "newtonsoft.json"): "12.0.1"}
    assert parse_dependencies("pyproject.toml", '[project]\ndependencies = ["flask>=2", "PyYAML==6.0"]\n') == {
        ("pypi", "flask"): "2", ("pypi", "pyyaml"): "6.0"}
    root = write(tmp_path / "p", {"requirements.txt": "requests==2.31.0\nDjango==2.2.0\n"})
    assert new_dependencies({"requirements.txt": "requests==2.31.0\n"}, root) == {("pypi", "django"): "2.2.0"}


def test_audit_parsers_on_fake_outputs():
    pip = parse_pip_audit(json.dumps({"dependencies": [{"name": "Django", "version": "2.2.0", "vulns": [
        {"id": "PYSEC-2021-1", "fix_versions": ["2.2.24"], "description": "SQL injection"}]}]}))
    assert [(v.package, v.id, v.fix, v.severity) for v in pip] == [("Django", "PYSEC-2021-1", "2.2.24", "unknown")]
    safety = parse_safety(json.dumps({"vulnerabilities": [{"package_name": "rsa", "analyzed_version": "3.0",
                                                           "vulnerability_id": "123", "severity": None}]}))
    assert safety[0].package == "rsa"
    npm = parse_npm_audit(json.dumps({"vulnerabilities": {"lodash": {"severity": "critical", "range": "<4.17.21",
                                                                     "via": [{"title": "Prototype pollution",
                                                                              "url": "https://github.com/advisories/GHSA-x"}],
                                                                     "fixAvailable": {"version": "4.17.21"}}}}))
    assert [(v.package, v.severity, v.id, v.fix) for v in npm] == [("lodash", "critical", "GHSA-x", "4.17.21")]
    assert parse_npm_audit(json.dumps({"error": {"code": "ENOTFOUND", "summary": "getaddrinfo ENOTFOUND"}})) is None
    cargo = parse_cargo_audit(json.dumps({"vulnerabilities": {"list": [{"advisory": {"id": "RUSTSEC-1", "title": "t"},
                                                                         "package": {"name": "smallvec", "version": "1.0"}}]}}))
    assert cargo[0].id == "RUSTSEC-1"
    go = parse_govulncheck('{"osv": {"id": "GO-1", "summary": "bad"}}\n{"finding": {"osv": "GO-1", "fixed_version": '
                           '"v1.2", "trace": [{"module": "golang.org/x/net", "version": "v1.0"}]}}')
    assert [(v.package, v.id, v.fix) for v in go] == [("golang.org/x/net", "GO-1", "v1.2")]
    dotnet = parse_dotnet("Project `app` has the following vulnerable packages\n   [net8.0]:\n"
                          "   > Newtonsoft.Json      12.0.1      12.0.1      High      https://github.com/advisories/GHSA-5crp\n")
    assert [(v.package, v.severity) for v in dotnet] == [("Newtonsoft.Json", "high")]
    gems = parse_bundle_audit(json.dumps({"results": [{"gem": {"name": "rack", "version": "2.0.1"},
                                                       "advisory": {"id": "CVE-1", "criticality": "high"}}]}))
    assert gems[0].severity == "high"


def test_dependency_audit_blocks_only_new_high_vulnerabilities(tmp_path):
    root = write(tmp_path / "p", {"requirements.txt": "requests==2.0.0\nDjango==2.2.0\nsix==1.0\n"})
    gate = SecurityGate(root, level="standard", work_dir=tmp_path / "w")
    gate.tool = lambda name: "/usr/bin/pip-audit" if name == "pip-audit" else None
    commands = []

    async def executor(command, cwd, timeout, env):
        commands.append(command)
        if "-c" in command:                                             # license metadata of the environment
            return 0, json.dumps({"Django": {"version": "2.2.0", "license": "BSD-3-Clause"}})
        return 1, json.dumps({"dependencies": [
            {"name": "requests", "version": "2.0.0", "vulns": [{"id": "OLD-1", "severity": "high"}]},
            {"name": "django", "version": "2.2.0", "vulns": [{"id": "NEW-1", "severity": "critical", "fix_versions": ["2.2.24"]}]},
            {"name": "six", "version": "1.0", "vulns": [{"id": "NEW-2", "severity": "low"}]}]})

    gate.executor = executor
    outcome = run(gate.check({"requirements.txt": "requests==2.0.0\n"}))
    rows = {(v.package, v.new, v.blocking) for v in outcome.vulnerabilities}
    assert rows == {("django", True, True), ("six", True, False), ("requests", False, False)}
    assert any("-r" in c and "requirements.txt" in c for c in commands)
    kinds = {(f.kind, f.blocking) for f in outcome.findings()}
    assert (F.VULNERABLE_DEPENDENCY, True) in kinds and (F.VULNERABLE_DEPENDENCY, False) in kinds
    assert outcome.new_dependencies == ["django 2.2.0", "six 1.0"]


# --------------------------------------------------------------------------- #
# Licenses and SBOM
# --------------------------------------------------------------------------- #

def test_license_policy():
    allow = ("MIT", "Apache-2.0", "BSD-3-Clause", "LGPL-3.0", "MPL-2.0")
    assert normalize_license("License :: OSI Approved :: MIT License") == "MIT"
    assert normalize_license("Apache Software License") == "Apache-2.0"
    assert normalize_license("GNU General Public License v3 (GPLv3)") == "GPL-3.0"
    assert normalize_license("UNKNOWN") == ""
    assert license_verdict("MIT", allow) == "allowed"
    assert license_verdict("MIT OR GPL-3.0", allow) == "allowed"
    assert license_verdict("GPL-3.0 AND MIT", allow) == "flagged"
    assert license_verdict("AGPL-3.0", allow) == "flagged"
    assert license_verdict("", allow) == "unknown"
    assert license_verdict("(MIT)", allow) == "allowed"


def test_licenses_of_new_dependencies(tmp_path):
    root = write(tmp_path / "p", {
        "requirements.txt": "flask==3.0\ngplthing==1.0\nmystery==0.1\n",
        "package.json": json.dumps({"dependencies": {"leftpad": "1.0.0"}}),
        "node_modules/leftpad/package.json": json.dumps({"name": "leftpad", "license": "WTFPL"}),
    })

    async def executor(command, cwd, timeout, env):
        return 0, json.dumps({"Flask": {"version": "3.0", "license": "BSD-3-Clause"},
                              "gplthing": {"version": "1.0", "license": "GNU General Public License v3 (GPLv3)"}})

    for blocking in (False, True):
        gate = SecurityGate(root, level="light", executor=executor, work_dir=tmp_path / "w", license_blocking=blocking)
        gate.tool = lambda name: None
        outcome = run(gate.check({"requirements.txt": None, "package.json": None}))
        verdicts = {row.package: (row.verdict, row.blocking) for row in outcome.licenses}
        assert verdicts == {"flask": ("allowed", False), "gplthing": ("flagged", blocking),
                            "mystery": ("unknown", False), "leftpad": ("allowed", False)}
        [finding] = [f for f in outcome.findings() if f.kind == F.LICENSE_ISSUE]
        assert finding.blocking is blocking and "gplthing" in finding.details and "mystery" in finding.details


def test_sbom_shape(tmp_path):
    root = write(tmp_path / "proj", {"requirements.txt": "Django==4.2.1\n",
                                     "package.json": json.dumps({"dependencies": {"@scope/pkg": "^1.2.3"}})})
    from engine.coding.verification.security_gate import project_dependencies
    dependencies = project_dependencies(root)
    sbom = build_sbom(root, dependencies, {("pypi", "django"): "BSD-3-Clause", ("npm", "@scope/pkg"): "MIT OR Apache-2.0"})
    assert sbom["bomFormat"] == "CycloneDX" and sbom["specVersion"] == "1.5" and sbom["version"] == 1
    assert sbom["serialNumber"].startswith("urn:uuid:") and sbom["metadata"]["component"]["name"] == "proj"
    components = {c["name"]: c for c in sbom["components"]}
    assert components["django"]["purl"] == "pkg:pypi/django@4.2.1"
    assert components["django"]["licenses"] == [{"license": {"id": "BSD-3-Clause"}}]
    assert components["@scope/pkg"]["purl"] == "pkg:npm/%40scope/pkg@1.2.3"
    assert components["@scope/pkg"]["licenses"] == [{"expression": "MIT OR Apache-2.0"}]
    json.dumps(sbom)                                                 # serialisable


def test_generate_sbom_tool(services, tmp_path):
    from engine.tools.framework.base import ToolContext
    from engine.tools.code.quality_gate import GenerateSbomTool

    async def emit(event):
        pass

    project = write(tmp_path / "proj", {"requirements.txt": "pytest\n"})
    context = ToolContext(conversation_id="sbom", model_name="m", services=services, emit=emit, project_root=project)
    result = run(GenerateSbomTool().run({}, context))
    assert result.ok and result.files and result.files[0].name.endswith(".cdx.json")
    data = json.loads(result.files[0].read_text())
    assert data["bomFormat"] == "CycloneDX" and data["components"][0]["name"] == "pytest"
    assert result.files[0].resolve().is_relative_to(context.workspace.resolve())


# --------------------------------------------------------------------------- #
# Mutation testing
# --------------------------------------------------------------------------- #

CALC = '''def is_adult(age):
    """True from 18 years."""
    return age >= 18


def discount(price, member):
    if member and price > 100:
        return price - 10
    return price
'''
WEAK_TESTS = '''from calc import discount, is_adult


def test_adult():
    assert is_adult(30)


def test_discount():
    assert discount(50, False) == 50
'''
STRONG_TESTS = '''from calc import discount, is_adult


def test_adult():
    assert is_adult(18)
    assert not is_adult(17)


def test_discount():
    assert discount(101, True) == 91
    assert discount(100, True) == 100
    assert discount(150, False) == 150
'''


def test_python_mutants_only_on_changed_lines():
    all_lines = python_mutants("calc.py", CALC, range(1, 20))
    descriptions = [m.description for m in all_lines]
    assert "`age >= 18` -> `age > 18`" in descriptions
    assert "`18` -> `19`" in descriptions
    assert any(d.startswith("`return age >= 18` -> `return None`") for d in descriptions)
    assert any("and" in d and "or" in d for d in descriptions)
    assert any(d.startswith("if condition negated") for d in descriptions)
    assert not any("True from 18" in d for d in descriptions)            # docstrings untouched
    only_return = python_mutants("calc.py", CALC, {3})
    assert only_return and {m.line for m in only_return} == {3}
    for mutant in all_lines:
        compile(mutant.source, "calc.py", "exec")


def _python_tester(root: Path, tmp_path: Path) -> MutationTester:
    from engine.coding.verification.frameworks import detect_framework
    framework = detect_framework(root, sys.executable, "")
    assert framework is not None and framework.name == "pytest"
    return MutationTester(root, framework, work_dir=tmp_path / "work")


@pytest.mark.parametrize("tests, survivors", [(WEAK_TESTS, True), (STRONG_TESTS, False)])
def test_mutation_score_on_a_tiny_project(tmp_path, tests, survivors):
    root = write(tmp_path / "proj", {"calc.py": CALC, "tests/test_calc.py": tests})
    before = (root / "calc.py").read_text()
    report = run(_python_tester(root, tmp_path).run({"calc.py": None}, max_mutants=30, budget_s=240))
    assert not report.not_run, report.not_run
    assert report.mutants and report.tests == ["tests/test_calc.py"]
    assert (root / "calc.py").read_text() == before                      # the real files are never touched
    assert not (tmp_path / "work" / "mutation-copy").exists()
    if survivors:
        assert report.score is not None and report.score < 1
        descriptions = [m.description for m in report.survivors]
        assert "`age >= 18` -> `age > 18`" in descriptions                 # is_adult(30) does not see the boundary
        finding = report.finding()
        assert finding.kind == F.SURVIVING_MUTANT and not finding.blocking and "calc.py" in finding.lines
        assert "Tests do not catch" in finding.details and report.note_for_model()
    else:
        assert report.survivors == [] and report.score == 1.0 and report.finding() is None
        assert report.note_for_model() == ""
    card = report.to_dict()
    assert card["total"] == len(report.mutants) and card["killed"] + card["survived"] == card["total"]


def test_mutation_needs_green_tests_and_related_tests(tmp_path):
    broken = write(tmp_path / "broken", {"calc.py": CALC, "tests/test_calc.py": "from calc import is_adult\n\n\n"
                                         "def test_x():\n    assert is_adult(1)\n"})
    report = run(_python_tester(broken, tmp_path).run({"calc.py": None}, budget_s=120))
    assert report.not_run == "the related tests do not pass on the unmutated code"
    lonely = write(tmp_path / "lonely", {"calc.py": CALC, "tests/test_other.py": "def test_x():\n    assert True\n",
                                         "other.py": "x = 1\n"})
    framework = SimpleNamespace(name="pytest", go_module="", python=sys.executable)
    from engine.coding.verification.impact import Selection
    report = run(MutationTester(lonely, framework, work_dir=tmp_path / "w").run({"calc.py": None},
                                                                                selection=Selection()))
    assert report.not_run.startswith("no tests related to")
    report = run(MutationTester(lonely, framework, work_dir=tmp_path / "w").run({"README.md": None}))
    assert report.not_run.startswith("no mutable code")


def test_mutants_for_round_robin_cap(tmp_path):
    root = write(tmp_path / "p", {"calc.py": CALC, "tests/test_calc.py": WEAK_TESTS})
    chosen, generated = mutants_for(root, {"calc.py": None, "tests/test_calc.py": None}, limit=4)
    assert len(chosen) == 4 and generated > 4
    assert len({(m.line, m.operator) for m in chosen}) == 4               # spread over lines / operators
    assert all(m.file == "calc.py" for m in chosen)                       # tests are never mutated


def test_js_mutator_sanity():
    source = '''const re = /a<b && c/g; // x < y && z
function check(a, b) {
  const s = "a === b || c";
  const t = `x ${a === b} y`;
  /* if (a > 1) */
  if (a === b && b > 3) {
    return a + 1;
  }
  return true;
}
'''
    mutants = js_mutants("x.js", source, range(1, 20))
    lines = {m.line for m in mutants}
    assert lines == {6, 7, 9}                                          # regex, comments, strings, templates skipped
    descriptions = [m.description for m in mutants]
    assert any(d.startswith("`===` -> `!==`") for d in descriptions)
    assert any(d.startswith("`&&` -> `||`") for d in descriptions)
    assert any(d.startswith("`>` -> `>=`") for d in descriptions)
    assert any(d.startswith("`3` -> `4`") for d in descriptions)
    assert "`return a + 1;` -> `return null;`" in descriptions
    assert any(d.startswith("`true` -> `false`") for d in descriptions)
    for mutant in mutants:                                             # exactly one token changed
        assert mutant.source != source and mutant.source.count("\n") == source.count("\n")
        assert "/a<b && c/g" in mutant.source and '"a === b || c"' in mutant.source
    # TSX: no < / > mutations (tags); generics without spaces are never touched in TS
    tsx = "const el = <div>{a > 1 ? 1 : 2}</div>;\n"
    assert not any(m.description.startswith("`>`") for m in js_mutants("c.tsx", tsx, {1}))
    ts = "function f<T>(x: Array<T>): number { return x.length > 2 ? 1 : 0; }\n"
    assert all("Array<T>" in m.source and "f<T>" in m.source for m in js_mutants("c.ts", ts, {1}))
    spans = js_code_spans('a = "x"; b = 1;')
    assert all('"x"' not in 'a = "x"; b = 1;'[s:e] for s, e in spans)


# --------------------------------------------------------------------------- #
# Session, loop hooks and card integration
# --------------------------------------------------------------------------- #

def test_session_blocks_new_secret_and_card_separates_deterministic_checks(tmp_path):
    from engine.agents.review.card import build_card
    from engine.agents.review.evidence_port import collect_evidence

    root = write(tmp_path / "p", {"app.py": "x = 1\n"})
    session = VerificationSession(root, level="light", python=sys.executable, work_dir=tmp_path / "w")
    run(session.before_edit([root / "app.py"]))
    (root / "app.py").write_text(f'x = 1\nTOKEN = "{GITHUB}"\n')
    session.note_edit(root / "app.py")
    hits = session.secrets_after_edit(root / "app.py")
    assert [(h.file, h.line) for h in hits] == [("app.py", 2)]
    assert session.secrets_after_edit(root / "app.py") == []           # told once
    report = run(session.finalize())
    [finding] = [f for f in report.blocking if f.kind == F.SECRET_LEAK]
    assert "app.py:2" in finding.details and GITHUB not in report.note_for_model(fix=True)
    loop = SimpleNamespace(tool_log=[], tool_outputs=[], verification=session)
    evidence = collect_evidence(loop)
    assert evidence.security["secrets"][0]["masked"].startswith("ghp_")
    from engine.agents.review.coordinator import _verification_findings
    card = build_card(level="light", evidence=evidence, findings=_verification_findings(evidence))
    assert card["security"] and card["status"] == "issues"
    assert [row["source"] for row in card["findings"]] == ["verification"]
    assert GITHUB not in json.dumps(card)


def test_turn_end_gate_sends_surviving_mutants_once(tmp_path):
    from engine.coding.verification.loop_hooks import turn_end_gate

    root = write(tmp_path / "p", {"calc.py": "def is_adult(age):\n    return age > 17\n", "tests/test_calc.py": WEAK_TESTS
                                  .replace(", discount", "").split("def test_discount")[0]})
    session = VerificationSession(root, level="thorough", python=sys.executable, work_dir=tmp_path / "w", max_seconds=600)
    run(session.before_edit([root / "calc.py"]))
    (root / "calc.py").write_text(CALC)
    session.note_edit(root / "calc.py")
    notes: list[str] = []
    loop = SimpleNamespace(verification=session, add_note=notes.append)
    assert run(turn_end_gate(loop)) is True                             # not blocking, but sent once
    assert notes and notes[0].startswith("[Mutation testing of your changes]") and "calc.py:3" in notes[0]
    assert session.mutation_card()["survived"] >= 1
    assert any(f.kind == F.SURVIVING_MUTANT and not f.blocking for f in session.last_report.findings)
    session.final_generation = -1                                      # a new final verification of the same code
    assert run(turn_end_gate(loop)) is False and len(notes) == 1        # never twice
    session.cleanup()


def test_acceptance_first_note():
    from engine.coding.verification.acceptance import acceptance_first, acceptance_note

    def loop_with(level, requirements=("1",)):
        notes: list[str] = []
        return SimpleNamespace(verification=SimpleNamespace(level=level), requirements=list(requirements),
                               add_note=notes.append, notes=notes)

    loop = loop_with("standard")
    assert acceptance_first(loop, "Fix the bug in the parser: empty lines crash it") and loop.notes == [acceptance_note(None)]
    assert acceptance_first(loop_with("thorough"), "Aggiungi il supporto per i file YAML")
    assert not acceptance_first(loop_with("standard"), "Explain how the cache module works")
    assert not acceptance_first(loop_with("light"), "Fix the bug in the parser")
    assert not acceptance_first(loop_with("standard", ()), "Fix the bug in the parser")


def test_new_tools_are_registered_with_policies():
    from engine.core.settings import get_settings
    from engine.tools.framework.registry import default_tools

    names = {tool.name for tool in default_tools()}
    assert {"mutation_test", "generate_sbom"} <= names
    policies = get_settings().agent.permissions
    assert policies["mutation_test"] == "auto" and policies["generate_sbom"] == "auto"
    agent = get_settings().agent
    assert agent.security_license_blocking is False and agent.mutation_max_mutants > 0


# --------------------------------------------------------------------------- #
# MULTI-TURN: two turns in the same chat through the real chat runner
# --------------------------------------------------------------------------- #

MODEL = "m-test"


class ChatModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: edit the files."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def write_call(path, content):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "write_file",
                                                                     "arguments": {"path": path, "content": content}}}]},
            "done": True}


def read_call(path):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": path}}}]},
            "done": True}


def text(content):
    return {"message": {"content": content}, "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    fake = ChatModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("write_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.sandbox = "off"
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.set_policy("write_file", "auto")
    return ChatRunner(services), fake


async def drain(stream, timeout: float = 60.0):
    async def collect():
        return [json.loads(sse[6:]) async for sse in stream]
    return await asyncio.wait_for(collect(), timeout)


def test_multi_turn_chat_leaked_api_key_blocked_then_fixed(services, tmp_path):
    # (no "secret" / "token" in the test name: tmp_path contains it and write_file would ask for sensitive paths)
    from engine.agents.chat.runner import ChatTurnRequest

    project = write(tmp_path / "proj", {"app.py": "def main():\n    return 1\n",
                                        "notes.txt": f"ci token: GITHUB_TOKEN={GITHUB}\n"})
    runner, fake = offline_runner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    first = "Create config.py in the project with the OpenAI client settings for app.py."
    second = "Now read notes.txt of the project and tell me what it is about."

    async def scenario():
        # Turn 1: writes an API key -> blocking secret_leak given back -> reads it from the environment
        fake.scripts = [write_call("config.py", f'OPENAI_API_KEY = "{OPENAI}"\nMODEL = "gpt"\n'),
                        text("Done: config.py created."),
                        write_call("config.py", 'import os\n\nOPENAI_API_KEY = os.environ["OPENAI_API_KEY"]\nMODEL = "gpt"\n'),
                        text("Fixed: the key is read from the environment.")]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=first,
                                                                 model=MODEL, language="en", verification="light")))
        calls_before = len(fake.calls)
        # Turn 2: a tool output with a token: masked before the model, the chat and the stored transcript see it
        fake.scripts = [read_call("notes.txt"), text("It holds a CI token (masked).")]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="light")))
        await asyncio.wait_for(asyncio.gather(*runner._background, return_exceptions=True), 60)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    # Turn 1: the secret was given back with its location and the masked value, never the value itself
    notes = [str(m.get("content")) for call in fake.calls[:calls_before] for m in call if "secret_leak" in str(m.get("content"))]
    assert notes and "config.py:1" in notes[0] and "sk-proj-********" in notes[0] and OPENAI not in notes[0]
    assert "environment variable" in notes[0]
    assert OPENAI not in (project / "config.py").read_text()
    messages = services.conversations.list_messages(conversation_id)
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "verification"]
    assert cards and cards[0]["security"] is not None and "secrets" in cards[0]["security"]["checked"]
    assert OPENAI not in json.dumps(cards)
    # Turn 2 saw turn 1 and the token of the tool output was masked everywhere
    second_calls = fake.calls[calls_before:]
    assert second_calls and any(first in str(m.get("content")) for m in second_calls[0])
    flattened = json.dumps(second_calls)
    assert GITHUB not in flattened and "[secret masked: ghp_********" in flattened
    tool_events = [e for e in events2 if e["type"] == "tool_result"]
    assert tool_events and GITHUB not in json.dumps(tool_events)
    assert GITHUB not in json.dumps(services.conversations.list_messages(conversation_id))
