"""
Review r2: defects found in engine/agents/review/coordinator.py and engine/agents/modes/documents_only.py.

1. A blocking finding that is still there after the last fix round must stay "open" (not "sent to fix"): the
   findings of a later check replace the earlier copies of the same finding.
2. "Not found in your documents" statements whose matched word continues ("non è indicato", "não encontrado")
   are recognised.
"""

import asyncio
from types import SimpleNamespace

from engine.agents.modes.documents_only import says_not_found
from engine.agents.review.card import build_card
from engine.agents.review.coordinator import review_coding_turn


class _Loop:
    def __init__(self):
        self.tool_log, self.tool_outputs, self.notes = [("edit_file", True)], ["ok"], []
        self.modified_files, self.closed_by_system = [], False
        self.output_tokens, self.eval_seconds = 0, 0.0
        self.runs = 0

    def add_note(self, text):
        self.notes.append(text)

    async def run(self):
        self.runs += 1
        return f"answer {self.runs}"


class _StaticErrorSource:
    """A verification source whose blocking finding is never fixed (the same finding at every check)."""

    def summary(self):
        return {"findings": [{"severity": "error", "kind": "static_error", "message": "undefined name 'x' (calc.py:3)",
                              "files": ["calc.py"]}]}


def _context(tmp_path):
    services = SimpleNamespace(working_memory=SimpleNamespace(get=lambda cid: ""))
    return SimpleNamespace(conversation_id="chat-r2", services=services, project_root=tmp_path, code_root=tmp_path)


def test_blocking_finding_left_after_the_last_round_stays_open(tmp_path):
    async def clean_verify(*args, **kwargs):
        return []

    async def emit(event):
        return None

    loop = _Loop()
    outcome = asyncio.run(review_coding_turn(
        loop, _context(tmp_path), user_text="fix it", final_text="first", model_name="m", level="light", emit=emit,
        verify=clean_verify, diff_fn=lambda ctx: "+x", verification=_StaticErrorSource(),
        ripple_fn=lambda *a, **k: _none()))
    assert outcome.rounds == 1 and loop.runs == 1               # one fix round was used, the finding came back
    still_open = [f for i, f in enumerate(outcome.findings) if f.blocking and i not in outcome.sent_to_fix]
    assert [f.message for f in still_open] == ["undefined name 'x' (calc.py:3)"]
    card = build_card(level="light", evidence=outcome.evidence, findings=outcome.findings,
                      sent_to_fix=outcome.sent_to_fix, rounds=outcome.rounds, max_rounds=1)
    assert card["status"] == "issues"


async def _none():
    return None


def test_not_found_statements_with_word_endings_are_recognised():
    assert says_not_found("Non è indicato nei tuoi documenti.")
    assert says_not_found("A informação não foi encontrada nos documentos.")
    assert says_not_found("Não encontrei nada sobre isso.")
    assert not says_not_found("The contract is indicated on page 3.")
