"""
Change-approval policies (RG-6): the policy file's validation and the pure evaluator (engine/coding/approvals).

  - parse: a good policy; every unknown key, wrong value, missing field is an error (never ignored) and makes the
    policy unusable; not YAML / not a mapping / too large / missing; safe_load only (a Python tag is an error);
  - globs: `*` within a folder, `**` across folders, names at any depth, folders;
  - diff: files, renames, deletions, binaries, modes, lines (a removed "-- x" line is not a header);
  - evaluate: the first matching rule wins; ask on errors / not enabled / missing facts / no rule; refuse on the
    policy file, protected paths (fixed + the policy's), secrets, binaries, links, limits, failing checks, an upheld
    finding, a force-push, an unnamed base branch.
"""

from __future__ import annotations

import pytest

from engine.coding.approvals import evaluate as ev
from engine.coding.approvals.policy import DEFAULT_MAX_LINES, POLICY_FILE, matches, parse

GOOD = """
version: 1
enabled: true
branches: [main]
max_lines: 300
rules:
  - name: docs
    paths: ["docs/**", "*.md"]
    kinds: [md, txt]
    max_lines: 100
  - name: tests
    paths: ["tests/**"]
    checks: [unit]
    review: low
"""


def facts(*files, base="main", checks=(("unit", "pass"),), findings=(), ran=True, force=False, **extra):
    changed = [file if isinstance(file, ev.ChangedFile) else ev.ChangedFile(file, added=3, removed=1) for file in files]
    return ev.Facts(base, "a" * 40, changed, list(checks), ev.Review(ran, "", list(findings)), force, **extra)


def decide(text: str, *files, **kwargs) -> ev.Decision:
    return ev.evaluate(parse(text), facts(*files, **kwargs))


# --------------------------------------------------------------------------- #
# The policy file
# --------------------------------------------------------------------------- #

def test_a_good_policy_is_read_with_its_rules_in_order():
    parsed = parse(GOOD)
    assert parsed.errors == [] and parsed.policy is not None
    policy = parsed.policy
    assert policy.enabled is True and policy.branches == ("main",) and policy.max_lines == 300
    assert policy.max_files == 20 and policy.method == "" and policy.protected == ()
    assert [rule.name for rule in policy.rules] == ["docs", "tests"]
    assert policy.rules[0].kinds == ("md", "txt") and policy.rules[0].max_lines == 100
    assert policy.rules[1].checks == ("unit",) and policy.rules[1].review == "low"


@pytest.mark.parametrize("text, error", [
    (GOOD + "auto: yes\n", "policy: unknown key 'auto'"),
    (GOOD.replace("    kinds: [md, txt]\n", "    kind: [md]\n"), "rules[0]: unknown key 'kind'"),
    (GOOD.replace("version: 1", "version: 2"), "version: 1 is expected"),
    (GOOD.replace("enabled: true", "enabled: maybe"), "enabled: true or false is expected"),
    (GOOD.replace("branches: [main]\n", ""), "branches: a list of non-empty texts is expected"),
    (GOOD.replace("max_lines: 300", "max_lines: 99999"), "max_lines: a whole number from 1 to 2000 is expected"),
    (GOOD.replace("    max_lines: 100", "    max_lines: 500"), "rule 'docs' max_lines: a whole number from 1 to 300"),
    (GOOD.replace("review: low", "review: lenient"), "rule 'tests' review: one of clean, low is expected"),
    (GOOD.replace('    paths: ["tests/**"]\n', ""), "rule 'tests' paths: a list of non-empty texts is expected"),
    (GOOD.replace("name: tests", "name: docs"), "rule 'docs' is named twice"),
    (GOOD + "method: fast-forward\n", "method: one of squash, merge, rebase is expected"),
    ("version: 1\nenabled: true\nbranches: [main]\nrules: []\n", "rules: a non-empty list is expected"),
])
def test_every_error_is_reported_and_the_policy_is_not_used(text, error):
    parsed = parse(text)
    assert parsed.policy is None
    assert any(error in line for line in parsed.errors), parsed.errors


def test_not_yaml_not_a_mapping_too_large_missing_and_python_tags():
    assert "not valid YAML" in parse("rules: [unclosed").errors[0]
    assert "a mapping is expected" in parse("- a\n- b\n").errors[0]
    assert "larger than" in parse("# " + "x" * 70_000).errors[0]
    assert parse(None).errors == [f"no {POLICY_FILE} on the base branch"]
    tagged = parse("!!python/object/apply:os.system ['true']\n")     # safe_load: never constructs Python objects
    assert tagged.policy is None and "not valid YAML" in tagged.errors[0]


@pytest.mark.parametrize("path, glob, expected", [
    ("docs/guide.md", "docs/**", True), ("docs/a/b/c.txt", "docs/**", True), ("src/docs/x.md", "docs/**", False),
    ("README.md", "*.md", True), ("a/b/NOTES.md", "*.md", True), ("a/b.mdx", "*.md", False),
    ("docs/x.md", "docs/*.md", True), ("docs/a/x.md", "docs/*.md", False), ("docs/a/x.md", "docs/**/*.md", True),
    ("docs/x.md", "docs/**/*.md", True), ("engine/security/k.py", "engine/security/**", True),
    ("x/engine/security/k.py", "engine/security/**", False), ("a/CODEOWNERS", "CODEOWNERS", True),
    ("infra/main.tf", "infra/", True), ("docs/v1.md", "docs/v?.md", True),
])
def test_globs(path, glob, expected):
    assert matches(path, glob) is expected


# --------------------------------------------------------------------------- #
# The diff
# --------------------------------------------------------------------------- #

DIFF = """diff --git a/docs/guide.md b/docs/guide.md
index 1111111..2222222 100644
--- a/docs/guide.md
+++ b/docs/guide.md
@@ -1,3 +1,4 @@
 Title
--- a removed line that starts with two dashes
+++ an added line that starts with two pluses
+more
diff --git a/old name.md b/docs/new name.md
similarity index 90%
rename from old name.md
rename to docs/new name.md
diff --git a/tools/run.sh b/tools/run.sh
old mode 100644
new mode 100755
diff --git a/img/logo.png b/img/logo.png
new file mode 100644
index 0000000..3333333
Binary files /dev/null and b/img/logo.png differ
diff --git a/gone.txt b/gone.txt
deleted file mode 100644
index 4444444..0000000
--- a/gone.txt
+++ /dev/null
@@ -1,2 +0,0 @@
-one
-two
diff --git a/link b/link
new file mode 120000
--- /dev/null
+++ b/link
@@ -0,0 +1 @@
+../engine/security
"""


def test_the_diff_is_read_file_by_file():
    files = {f.path: f for f in ev.parse_diff(DIFF)}
    assert list(files) == ["docs/guide.md", "docs/new name.md", "tools/run.sh", "img/logo.png", "gone.txt", "link"]
    guide = files["docs/guide.md"]
    assert (guide.added, guide.removed, guide.old_path) == (2, 1, "")         # "--- ..." inside a hunk is a line
    assert files["docs/new name.md"].old_path == "old name.md"
    assert files["tools/run.sh"].mode_changed and files["tools/run.sh"].mode == "100755"
    assert files["img/logo.png"].binary and files["gone.txt"].deleted and files["gone.txt"].removed == 2
    assert files["link"].mode == "120000" and files["link"].added == 1
    assert ev.parse_diff("") == [] and ev.parse_diff("not a diff") == []


# --------------------------------------------------------------------------- #
# The evaluation
# --------------------------------------------------------------------------- #

def test_a_docs_only_change_matches_the_first_rule():
    decision = decide(GOOD, "docs/guide.md", "README.md")
    assert decision.action == ev.MERGE and decision.rule == "docs" and decision.head_sha == "a" * 40
    tests = decide(GOOD, "tests/test_x.py", findings=[{"severity": "low", "message": "nit", "votes": {}}])
    assert tests.action == ev.MERGE and tests.rule == "tests"                  # review: low lets a low finding pass


def test_the_first_matching_rule_wins():
    both = GOOD.replace('paths: ["tests/**"]', 'paths: ["**"]').replace("name: tests", "name: anything")
    text = both.replace("rules:\n", "rules:\n  - name: first\n    paths: [\"docs/**\"]\n")
    assert decide(text, "docs/guide.md").rule == "first"
    assert decide(text, "src/a.py").rule == "anything"


def test_no_rule_matching_asks_with_each_rules_reasons():
    decision = decide(GOOD, "src/app.py")
    assert decision.action == ev.ASK and decision.reasons[0] == "no rule matches"
    assert "rule 'docs': src/app.py is outside its paths" in decision.reasons
    assert decide(GOOD, "docs/data.csv").reasons[1] == "rule 'docs': docs/data.csv is not of its kinds (md, txt)"
    big = ev.ChangedFile("docs/long.md", added=150)
    assert "150 changed lines, over its 100" in decide(GOOD, big).reasons[1]
    assert "required checks not passed: unit" in decide(GOOD, "tests/t.py", checks=[("lint", "pass")]).reasons[2]
    finding = {"severity": "medium", "message": "wrong", "votes": {}}
    assert "the review left 1 finding(s)" in decide(GOOD, "docs/a.md", findings=[finding]).reasons[1]


@pytest.mark.parametrize("files, reason", [
    ((POLICY_FILE,), "a change to the approval policy is never approved by the policy"),
    ((".carlegid/other.yml",), "a change to the approval policy is never approved by the policy"),
    ((ev.ChangedFile("docs/x.md", old_path=POLICY_FILE),), "a change to the approval policy"),
    (("engine/security/guard.py",), "engine/security/guard.py: protected path (engine/security/**)"),
    ((ev.ChangedFile("docs/moved.md", old_path="engine/security/a.md"),), "engine/security/a.md: protected path"),
    ((".github/workflows/ci.yml",), "protected path (.github/**)"),
    (("docs/CODEOWNERS",), "protected path (CODEOWNERS)"),
    ((ev.ChangedFile("docs/token.md", sensitive=True),), "docs/token.md: its name may hold secrets"),
    ((ev.ChangedFile("docs/logo.png", binary=True),), "docs/logo.png: a binary file"),
    ((ev.ChangedFile("docs/link", mode="120000"),), "docs/link: a symbolic link"),
    ((ev.ChangedFile("docs/run.md", mode="100755", mode_changed=True),), "its file mode changes"),
    ((ev.ChangedFile("docs/huge.md", added=301),), "301 changed lines, over the policy's limit of 300"),
])
def test_hard_limits_refuse_whatever_the_rules_say(files, reason):
    everything = GOOD.replace('paths: ["docs/**", "*.md"]', 'paths: ["**"]').replace("    kinds: [md, txt]\n", "")
    decision = decide(everything.replace("    max_lines: 100\n", ""), *files)
    assert decision.action == ev.REFUSE and decision.rule == ""
    assert any(reason in line for line in decision.reasons), decision.reasons


def test_the_policys_own_protected_paths_and_file_limit():
    text = GOOD + "protected: [\"docs/legal/**\"]\nmax_files: 2\n"
    assert "protected path (docs/legal/**)" in decide(text, "docs/legal/terms.md").reasons[0]
    assert "3 changed files, over the policy's limit of 2" in decide(text, "a.md", "b.md", "c.md").reasons[0]
    assert parse(GOOD).policy.max_lines == 300 and DEFAULT_MAX_LINES == 200


def test_checks_review_force_push_and_branch():
    failing = decide(GOOD, "docs/a.md", checks=[("unit", "pass"), ("lint", "fail")])
    assert failing.action == ev.REFUSE and "failing checks: lint" in failing.reasons
    assert decide(GOOD, "docs/a.md", checks=[("e2e", "cancelled")]).action == ev.REFUSE
    pending = decide(GOOD, "docs/a.md", checks=[("unit", "pass"), ("e2e", "pending")])
    assert pending.action == ev.ASK and "checks not finished: e2e" in pending.reasons
    assert "no check passed on the head commit" in decide(GOOD, "docs/a.md", checks=[]).reasons
    assert "no check passed on the head commit" in decide(GOOD, "docs/a.md", checks=[("x", "skipped")]).reasons
    upheld = {"severity": "low", "message": "off by one", "votes": {"upheld": 2, "refuted": 1, "verifiers": 3}}
    voted = decide(GOOD, "tests/t.py", findings=[upheld])                      # even under review: low
    assert voted.action == ev.REFUSE and "1 review finding(s) upheld by the verifiers: off by one" in voted.reasons
    refuted = {**upheld, "votes": {"upheld": 1, "refuted": 2}}
    assert decide(GOOD, "tests/t.py", findings=[refuted]).action == ev.MERGE
    assert "the branch was force-pushed" in decide(GOOD, "docs/a.md", force=True).reasons
    unknown = decide(GOOD, "docs/a.md", force=None)
    assert unknown.action == ev.ASK and "the forge could not tell whether the branch was force-pushed" in unknown.reasons
    other = decide(GOOD, "docs/a.md", base="release")
    assert other.action == ev.REFUSE and "the base branch 'release' is not among the policy's branches (main)" in other.reasons
    assert "the review did not run" in decide(GOOD, "docs/a.md", ran=False).reasons


def test_errors_disabled_draft_and_closed_ask():
    broken = ev.evaluate(parse(GOOD + "colour: red\n"), facts("docs/a.md"))
    assert broken.action == ev.ASK and "unknown key 'colour'" in broken.reasons[0]
    off = decide(GOOD.replace("enabled: true", "enabled: false"), "docs/a.md")
    assert off.action == ev.ASK and "not enabled" in off.reasons[0]
    assert "the pull request is a draft" in decide(GOOD, "docs/a.md", draft=True).reasons
    assert "the pull request is not open" in decide(GOOD, "docs/a.md", open=False).reasons
    assert "no changed file was read" in decide(GOOD).reasons
    # a refusal comes before what is missing: a protected path in a draft is refused, not asked
    assert decide(GOOD, "engine/security/a.py", draft=True).action == ev.REFUSE
