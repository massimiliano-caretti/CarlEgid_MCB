"""
The trial gpu-artifact-answer-first (scripts/trials/trial_artifact_answer_first.py) without a model: its words part,
its rows read from a fake engine's stream, its pre-registered verdict, and its place in the plan (optional, its own
staging copies, run only when named). Nothing here starts an engine or touches the GPU.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "trials"))
import trial_artifact_answer_first as trial  # noqa: E402
import trial_plan  # noqa: E402

SHORT = "I am making the AppliCE now: it will appear here as soon as it is ready."


class FakeEngine:
    """A stream per request (first text at `first` s, the card at `ready` s) and the chat's AppliCE of `kind`."""

    def __init__(self, rows: list[dict]):
        self.rows, self.now, self.chats = list(rows), 0.0, 0
        self.current: dict = {}

    def clock(self) -> float:
        return self.now

    def stream_chat(self, body):
        self.chats += 1
        self.current = self.rows.pop(0)
        start = self.now
        yield {"type": "conversation", "conversation": {"id": f"c{self.chats}"}}
        self.now = start + self.current.get("first", 1.0)
        yield {"type": "token", "text": "Hi"}
        if self.current.get("short") is not None:
            yield {"type": "message_end", "message": {"content": self.current["short"], "answer_first": True}}
        self.now = start + self.current.get("ready", 60.0)
        if self.current.get("kind"):
            yield {"type": "attachment", "file": {"kind": "artifact"}}
        yield {"type": "done"}

    def get(self, path):
        if path.endswith("/source"):
            return {"content": self.current.get("source", "x" * 100)}
        kind = self.current.get("kind")
        return {"artifacts": [{"id": "a1", "kind": kind}] if kind else []}

    def post(self, path, body):
        return {}


def rows(on: bool, first: float = 2.0, ready: float = 60.0, kinds=None, shorts=None, sizes=None) -> list[dict]:
    found = []
    for index, (text, kind, news) in enumerate(trial.REQUESTS):
        short = (shorts[index] if shorts else SHORT + ("" if news else "\n\nIt has the parts the request names.")) \
            if on else None
        found.append({"first": first if on else ready, "ready": ready, "short": short,
                      "kind": (kinds[index] if kinds else kind), "source": "x" * (sizes[index] if sizes else 100)})
    return found


def measure(spec: list[dict]) -> list[dict]:
    engine = FakeEngine(spec)
    return trial.model_check(engine, "m", clock=engine.clock)


def test_every_request_is_an_applice_turn_of_its_kind():
    words = trial.words_check()
    assert words == {"requests": 10, "routed": 10, "wrong": []}
    assert sum(1 for _, _, news in trial.REQUESTS if news) == 1
    assert trial.judge(words, None, None)[0] == "not_measured"


def test_the_rows_read_the_times_the_short_answer_and_the_applice():
    found = measure(rows(True, first=3.0, ready=90.0))
    assert len(found) == 10 and found[0]["first_text_s"] == 3.0 and found[0]["applice_s"] == 90.0
    assert found[0]["short"].startswith(SHORT) and found[0]["chars"] == 100 and found[0]["kinds"] == ["document"]
    assert trial.gist_of(found[0]["short"]) == "It has the parts the request names."
    assert trial.gist_of(found[-1]["short"]) == ""                                   # the news one: template alone


def test_no_loss_and_a_gain_is_adopted():
    words = trial.words_check()
    assert trial.judge(words, measure(rows(False)), measure(rows(True)))[0] == "adopt"


def test_each_loss_keeps_it_off():
    words, off = trial.words_check(), measure(rows(False))
    late = measure(rows(True, first=20.0))
    assert "first text" in trial.judge(words, off, late)[1]
    wrong = [kind for _, kind, _ in trial.REQUESTS]
    wrong[:2] = ["page", "page"]
    assert trial.judge(words, off, measure(rows(True, kinds=wrong)))[0] == "keep_off"        # 8 of 10
    assert "lost content" in trial.judge(words, off, measure(rows(True, sizes=[50] * 10)))[1]
    said = [SHORT + "\n\nIt has 40 questions from 2025."] * 9 + [SHORT]
    assert "saying more" in trial.judge(words, off, measure(rows(True, shorts=said)))[1]
    news = [SHORT + "\n\nIt has the parts."] * 10                                           # a gist on the news one
    assert "saying more" in trial.judge(words, off, measure(rows(True, shorts=news)))[1]
    assert "as late" in trial.judge(words, off, measure(rows(True, ready=90.0)))[1]          # 1.5 times


def test_it_is_optional_with_its_own_staging_copies_and_a_cap():
    found = next(t for t in trial_plan.OPTIONAL if t.id == "gpu-artifact-answer-first")
    assert found.own_staging and not found.staging and found.estimate_min <= found.cap_min <= 110
    assert found.item == trial.SWITCH and found not in trial_plan.PLAN
    ctx = trial_plan.Ctx(out=Path("/r"), work=Path("/w"), python="py", engine="http://127.0.0.1:8783")
    command = found.command(ctx)
    assert Path(command[1]).name == "trial_artifact_answer_first.py" and Path(command[1]).is_file()
    assert "--own-staging" in command and "--engine" not in command
    assert command[command.index("--out") + 1] == "/r/gpu-artifact-answer-first"
    assert trial.TURN_TIMEOUT_S * 2 * len(trial.REQUESTS) / 60 <= found.cap_min
