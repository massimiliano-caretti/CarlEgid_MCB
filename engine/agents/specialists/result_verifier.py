"""
Result verifier ("critic") for complex tasks.

After the agent has declared a task finished, before delivering it:
  1. objective checks: the produced files exist and are not empty, how many
     tools failed and whether the last attempt of each one succeeded;
  2. judgement of the model: does the final answer really satisfy the request?

If problems emerge the agent receives a reminder with the list and one more
chance to fix them (only one, so as not to enter a loop). Three outcomes (engine/agents/review/verdict.py):
passed, failed (with the problems), could not verify (the judgement failed or its answer is not a valid verdict):
the last one is never reported as a clean result.

When the agent loop is available the judgement is asked as a "side question" that
extends the conversation of the turn (AgentLoop.side_query): the backend reuses its
prompt cache instead of replacing it with an unrelated prompt.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.agents.review.verdict import COULD_NOT_VERIFY, FAILED, PASSED, could_not_verify, exception_reason, \
    parse_model_verdict
from engine.llm.backends.ollama_client import OllamaClient

logger = logging.getLogger(__name__)

VERIFIER_PROMPT = """You are the quality reviewer of an AI assistant. Assess whether the work done satisfies the request.

USER REQUEST:
{request}

ACTIONS PERFORMED (tool -> outcome):
{actions}

FILES PRODUCED:
{files}

FINAL ANSWER OF THE ASSISTANT:
{answer}

Check: has the request been fully satisfied? Do the promised files exist? Are there unresolved errors
or claims not supported by the actions? Be practical: report only real and important problems.
Judge only against what the request literally says: never demand something it does not ask (pictures above all).
Reply ONLY with JSON: {{"ok": true|false, "problems": ["concrete problem 1", ...]}}"""

# Same review, asked at the end of the conversation of the turn (request and answer are already above)
IN_CONTEXT_VERIFIER_PROMPT = """[Automatic quality review, not written by the user] Act now as the quality reviewer of the work
done in this turn (the user's request and your final answer are above). Do NOT call tools.

ACTIONS PERFORMED (tool -> outcome):
{actions}

FILES PRODUCED:
{files}

Check: has the request been fully satisfied? Do the promised files exist? Are there unresolved errors
or claims not supported by the actions? Be practical: report only real and important problems.
Judge only against what the request literally says: never demand something it does not ask (pictures above all).
Reply ONLY with JSON: {{"ok": true|false, "problems": ["concrete problem 1", ...]}}"""

# Asks the main model a question at the end of the current conversation (AgentLoop.side_query)
SideQuery = Callable[[str], Awaitable[str]]
# Text -> the false statements it makes about this computer, with the truth (engine/agents/loop/absence_claims.py)
FactCheck = Callable[[str], list[str]]

FEEDBACK_NOTE = (
    "[Automatic check of the result] Before delivering, fix these problems that were found:\n{problems}\n"
    "Fix them using the tools, then give the final answer again. If a problem cannot be solved, "
    "explain it clearly to the user."
)


@dataclass
class VerificationReport:
    status: str                                  # passed | failed | could_not_verify (verdict.py)
    problems: list[str] = field(default_factory=list)
    reason: str = ""                             # could_not_verify: why no verdict was obtained

    @property
    def ok(self) -> bool:
        """Clean only when verified and passed: "could not verify" is never ok."""
        return self.status == PASSED

    @property
    def verified(self) -> bool:
        return self.status != COULD_NOT_VERIFY

    def as_note(self) -> str:
        return FEEDBACK_NOTE.format(problems="\n".join(f"- {p}" for p in self.problems))


def objective_problems(tool_log: list[tuple[str, bool]], produced_files: list[dict]) -> list[str]:
    """Problems that can be checked without a model: missing/empty files and tools that never succeeded."""
    problems = []
    for info in produced_files:
        path = Path(info.get("path", ""))
        if not path.exists():
            problems.append(f"the file {path.name} is reported as produced but does not exist")
        elif path.stat().st_size == 0:
            problems.append(f"the file {path.name} is empty")
    last_outcome: dict[str, bool] = {}
    for name, ok in tool_log:
        last_outcome[name] = ok
    failed = [name for name, ok in last_outcome.items() if not ok and name not in {"web_search", "recall"}]
    if failed:
        problems.append("the last attempt of these tools failed: " + ", ".join(failed))
    return problems


def asked_only(request: str, problems: list[str]) -> list[str]:
    """The model's problems without the demands for pictures that the request never made (live 2026-12-14: the
    reviewer read "impagini" as "immagini", and the turn then made up photos of real events to satisfy it)."""
    from engine.assistant.artifacts.turn_intent import PICTURES, asks_pictures

    if asks_pictures(request):
        return problems
    return [problem for problem in problems if not PICTURES.search(str(problem).lower())]


class ResultVerifier:
    def __init__(self, client: OllamaClient, model: str):
        self._client = client
        self._model = model

    async def verify(self, request: str, answer: str, tool_log: list[tuple[str, bool]], produced_files: list[dict],
                     ask: SideQuery | None = None, facts: FactCheck | None = None) -> VerificationReport:
        """ask: side question to the main model in the conversation of the turn (prompt cache reused); facts: the
        answer's false statements about this computer (a program "not installed" that is, a tool "not available" the
        turn can enable), objective problems too, and a reviewer's problem that repeats one is dropped."""
        problems = objective_problems(tool_log, produced_files)
        if facts is not None:
            problems += [f"the answer says something is missing that is not: {truth}" for truth in facts(answer)]
        actions = "\n".join(f"- {name}: {'ok' if ok else 'ERROR'}" for name, ok in tool_log[-25:]) or "(none)"
        files = "\n".join(f"- {f.get('name')} ({Path(f.get('path', '')).stat().st_size if Path(f.get('path', '')).exists() else 0} bytes)"
                          for f in produced_files) or "(none)"
        try:
            if ask is not None:
                content = await ask(IN_CONTEXT_VERIFIER_PROMPT.format(actions=actions, files=files))
            else:
                reply = await self._client.chat(
                    self._model,
                    [{"role": "user", "content": VERIFIER_PROMPT.format(request=request[:3000], actions=actions, files=files, answer=answer[:4000])}],
                    think=False, options={"temperature": 0.1},
                )
                content = reply.get("content") or ""
            verdict = parse_model_verdict(content)
        except Exception as exc:
            logger.warning("Result verification failed: %s", exc)
            verdict = could_not_verify(exception_reason(exc))
        if verdict.failed:
            found = asked_only(request, list(verdict.problems))
            problems += [problem for problem in found if not (facts and facts(str(problem)))][:5]
        if problems:                              # the objective problems hold even without the model's verdict
            return VerificationReport(FAILED, problems, verdict.reason)
        if not verdict.verified:
            return VerificationReport(COULD_NOT_VERIFY, [], verdict.reason)
        return VerificationReport(PASSED)
