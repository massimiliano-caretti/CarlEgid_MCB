"""
Several attempts chosen by the tests ("best of N").

For a small model, generating a few different versions of a solution and
keeping the one that passes the tests works much better than a single attempt.
try_candidates:
  1. asks the model for N COMPLETE versions of the file (more varied sampling,
     one at a time: there is only one GPU)
  2. tries them one by one in place of the original file and runs the given tests
  3. restores the original and applies the best version, only if it passes more
     tests than the original (with a restore point, so it can be undone)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.strategies.arena import candidate_rank_key, introduced_failures, shown_names
from engine.core.atomic_write import atomic_write, encode_text, encoding_problem, read_text_file, replace_problem
from engine.coding.workspace.checkpoints import record_before_change
from engine.coding.analysis import serious_lint
from engine.coding.analysis.diagnostics import diagnose_file
from engine.coding.analysis.serious_lint import introduced_reason
from engine.coding.workspace.paths import display_path, is_freely_writable, resolve_code_path
from engine.coding.strategies.test_runner import TestSummary
from engine.coding.verification.run_counts import result_failing_names
from engine.core.i18n import msg
from engine.tools.framework.base import PROJECT_EDITS, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.files.edit import unified_diff
from engine.tools.files.files import looks_binary
from engine.tools.code.tests import RunTestsTool
from engine.core.service_views import ModelAccess, PermissionsSandbox

MIN_CANDIDATES, MAX_CANDIDATES = 2, 5
MAX_FILE_CHARS = 24_000
CANDIDATE_PROMPT = """You must rewrite a code file to satisfy this request.

REQUEST:
{instructions}

FILE {name} (current version):
```
{content}
```
{feedback}
Return the COMPLETE updated file in a single ``` block, without explanations. Keep everything that is not
related to the request. This is attempt {number}: {variety}"""
VARIETY = ["the most direct and simple solution.", "reason about the edge cases and handle them all.",
           "a solution different from the most obvious ones, robust.", "write very clear and careful code.",
           "mentally check every test before answering."]


@dataclass
class Attempt:
    number: int
    content: str
    passed: int = 0
    failed: int = 0
    errors: int = 0
    note: str = ""
    repro_ok: bool | None = None          # the bug's reproduction test passes (None = no reproduction test)
    failing_names: list[str] | None = None    # names of the failing tests (None: unknown, the count rule decides)
    lint_new: list = field(default_factory=list)  # serious lint findings it introduces (analysis/serious_lint.py)

    @property
    def score(self) -> int:
        return self.passed * 2 - self.failed - self.errors * 3


def counts_from(output: str) -> TestSummary:
    summary = TestSummary("?")
    match = re.search(r"(\d+) passed, (\d+) failed, (\d+) errors", output)
    if match:
        summary.passed, summary.failed, summary.errors = (int(g) for g in match.groups())
    else:
        summary.errors = 1
    return summary


class TryCandidatesTool(Tool):
    name = "try_candidates"
    project_writes = PROJECT_EDITS        # changes the project's files in place (engine/agents/delegation/writers.py)
    path_scope = "file_write"
    group = "code"
    description = (
        "Best of N: 2-5 COMPLETE rewrites of one file (max 24,000 characters) are tested and the best is applied "
        "only if it beats the current one (undoable). For a hard function whose first attempt fails the tests; a "
        "normal change: edit_file."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File"},
            "instructions": {"type": "string", "description": "What the code must do, edge cases"},
            "test_target": {"type": "string", "default": "", "description": "run_tests target (empty: all)"},
            "candidates": {"type": "integer", "default": 3,
                           "description": f"Versions, clamped {MIN_CANDIDATES}-{MAX_CANDIDATES}"},
        },
        "required": ["path", "instructions"],
    }

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return not is_freely_writable(resolve_code_path(str(arguments.get("path", "")), context), context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file() or looks_binary(path):
            return ToolResult.failure(f"text file does not exist: {path}")
        services: PermissionsSandbox = context.services
        problem = services.file_reads.changed_since_read(context.conversation_id, path) or replace_problem(path)
        if problem:
            return ToolResult.failure(problem)
        original, fmt, original_bytes = read_text_file(path)    # "\n" text; the bytes go back exactly
        if len(original) > MAX_FILE_CHARS:
            return ToolResult.failure("file too large to rewrite it whole: work with edit_file on a part")
        instructions = str(arguments.get("instructions", "")).strip()
        try:
            count = min(max(int(arguments.get("candidates") or 3), MIN_CANDIDATES), MAX_CANDIDATES)
        except (TypeError, ValueError):
            return ToolResult.failure(f"candidates must be a number from {MIN_CANDIDATES} to {MAX_CANDIDATES}")
        tests = {"target": str(arguments.get("test_target") or "")}
        runner = RunTestsTool()

        baseline_result = await runner.run(tests, context)
        if "no tests recognized" in baseline_result.output:
            return ToolResult.failure("no tests to use as a judge: write the tests of the function first")
        baseline = counts_from(baseline_result.output)
        baseline_attempt = Attempt(0, original, baseline.passed, baseline.failed, baseline.errors)
        baseline_attempt.failing_names = result_failing_names(baseline_result, baseline.failed + baseline.errors)
        # Bug task with a confirmed reproduction test (engine/coding/analysis/reproduction.py): every candidate must pass it
        from engine.coding.analysis.reproduction import current_test
        reproduction = current_test(context)
        repro_target = (reproduction.absolute or reproduction.path) if reproduction is not None else ""
        if reproduction is not None and reproduction.absolute and Path(reproduction.absolute).resolve() == path.resolve():
            repro_target = ""                               # the file being rewritten IS the test
        if repro_target:
            baseline_attempt.repro_ok = await self._reproduction_passes(runner, repro_target, context)
        feedback = f"\nCurrent test result:\n{baseline_result.output[:2500]}\n" if not baseline_result.ok else ""

        attempts: list[Attempt] = []
        # Restore point BEFORE the candidates overwrite the file: a crash in the loop can still be undone
        record_before_change(context, path, original_bytes)
        try:
            for number in range(1, count + 1):
                await context.status(msg("Attempt {number} of {count}: generating a version of {name}",
                                         number=number, count=count, name=path.name))
                content = await self._generate(context, path, original, instructions, feedback, number)
                attempt = Attempt(number, content or "")
                if not content:
                    attempt.note, attempt.errors = "no code in the answer", 1
                    attempts.append(attempt)
                    continue
                atomic_write(path, encode_text(content, fmt) if not encoding_problem(content, fmt, path) else content)
                problems = await diagnose_file(path, limit=None)
                attempt.lint_new = await self._serious_lint_introduced(context, path, original, content, problems)
                await context.status(msg("Attempt {number} of {count}: running the tests", number=number, count=count))
                run = await runner.run(tests, context)
                summary = counts_from(run.output)
                attempt.passed, attempt.failed, attempt.errors = summary.passed, summary.failed, summary.errors
                attempt.failing_names = result_failing_names(run, summary.failed + summary.errors)
                attempt.note = "; ".join(problems[:2])
                if repro_target:
                    attempt.repro_ok = await self._reproduction_passes(runner, repro_target, context)
                attempts.append(attempt)
                if (attempt.failed == 0 and attempt.errors == 0 and attempt.passed and attempt.repro_ok is not False
                        and not attempt.lint_new):
                    break                                   # all tests passed: no point in continuing
        finally:
            atomic_write(path, original_bytes)                # the original always goes back to its place (exact bytes)

        # Eligibility first: an attempt that makes a test fail that passed on the current version (by name when both
        # runs name their failures, else failing more tests) is never applied, even when its total went down
        failing_before = baseline.failed + baseline.errors

        def broken(a: Attempt) -> tuple[bool, list[str]]:
            return introduced_failures(a.failed + a.errors, a.failing_names, failing_before, baseline_attempt.failing_names)

        def key(a: Attempt) -> tuple:
            return candidate_rank_key(a.score, a.repro_ok, introduced=broken(a)[0] or bool(a.lint_new))

        report = [f"Current version: {baseline.passed} passed, {baseline.failed} failed, {baseline.errors} errors"]
        report += [f"Attempt {a.number}: {a.passed} passed, {a.failed} failed, {a.errors} errors"
                   + (f", reproduction test {'passes' if a.repro_ok else 'FAILS'}" if a.repro_ok is not None else "")
                   + (f", breaks {shown_names(broken(a)[1])}" if broken(a)[1] else "")
                   + (f", {introduced_reason(a.lint_new)}" if a.lint_new else "")
                   + (f" ({a.note})" if a.note else "") for a in attempts]

        best = max(attempts, key=lambda a: (key(a), -a.number), default=None)
        if not best or key(best) <= key(baseline_attempt) or best.repro_ok is False or not key(best)[0]:
            return ToolResult("\n".join(report) + "\n\nNo attempt is better than the current version without breaking "
                              "a test that passes on it or adding a serious lint error: file unchanged. Read the failures again and try a different "
                              "approach.", ok=False)
        problem = encoding_problem(best.content, fmt, path)
        if problem:
            return ToolResult("\n".join(report) + f"\n\nAttempt {best.number} was the best but cannot be applied: {problem}",
                              ok=False)
        atomic_write(path, encode_text(best.content, fmt))
        services.file_reads.record(context.conversation_id, path)
        return ToolResult("\n".join(report) + f"\n\nApplied attempt {best.number} to {display_path(path, context)}:\n"
                          + unified_diff(original, best.content, path.name), ok=best.failed == 0 and best.errors == 0)

    @staticmethod
    async def _serious_lint_introduced(context: ToolContext, path: Path, original: str, content: str,
                                       problems: list[str]) -> list:
        """The serious lint findings of `content` not in the original (by identity; [] when lint did not run)."""
        root = getattr(context, "project_root", None)
        try:
            relative = path.resolve().relative_to(Path(root).resolve()).as_posix() if root else path.name
        except ValueError:
            relative = path.name
        try:
            base, scan = await serious_lint.compare_change(
                relative, original, serious_lint.serious_from_diagnostics(relative, problems),
                Path(root) if root else None, content, getattr(context.services, "settings", None))
        except (OSError, ValueError):
            return []
        return (serious_lint.introduced(base.findings, scan.findings) or []) if base.checked and scan.checked else []

    @staticmethod
    async def _reproduction_passes(runner: RunTestsTool, target: str, context: ToolContext) -> bool:
        from engine.coding.analysis.reproduction import outcome_passed
        summary = counts_from((await runner.run({"target": target}, context)).output)
        return outcome_passed(summary.passed, summary.failed, summary.errors)

    async def _generate(self, context: ToolContext, path, original: str, instructions: str, feedback: str, number: int) -> str:
        prompt = CANDIDATE_PROMPT.format(instructions=instructions, name=path.name, content=original, feedback=feedback,
                                         number=number, variety=VARIETY[(number - 1) % len(VARIETY)])
        options = {"temperature": 0.8, "top_p": 0.95, "seed": 1000 + number}
        services: ModelAccess = context.services
        reply = await services.ollama.chat(context.model_name, [{"role": "user", "content": prompt}], think=False,
                                                   options=options)
        blocks = re.findall(r"```[\w+-]*\n(.*?)```", reply.get("content", ""), re.DOTALL)
        return max(blocks, key=len) if blocks else ""
