"""
DESK-12: the desktop roles (roles.py), their optional extra models (role_models.py, behind desktop_agent.role_models,
OFF) and the gate that admits one only on a DESK-BENCH record of its gain including RAM, VRAM and load time
(role_gate.py). No model, no GPU, no network: every server is an httpx MockTransport.

  - off (the default): the rules only, nothing of role_models imported, the Brain is always the chat's model
  - the assignment's runtimes: Ollama on the CPU (num_gpu 0), vLLM / Strata only when they already serve the model
    loaded (never a load), a llama-server by its loopback address; never the main model, never another computer
  - the gate: no record, a fake record, another task set, a loss, a cost over the limits, more cards: refused, with
    why; a real record with a net gain: admitted
  - the client: the schema checked, a timeout or an error falls back at once, three failures and it is not asked
  - the advisors are monotone: a risk only raised, a "done" only vetoed, an effect only denied, a target only among
    the rules' candidates, a respelling only into a scroll the rules accept
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from engine.tools.desktop import gate, instant_grammar, role_gate, role_models, roles, voice_words

ROOT = Path(__file__).resolve().parents[4]


def settings(on: bool = True, assigned: dict | None = None, **section):
    desktop = SimpleNamespace(enabled=True, role_models=on, roles=assigned or {}, role_timeout_s=0.5,
                              role_max_ram_mb=2048, role_max_vram_mb=0, role_max_load_s=30, **section)
    return SimpleNamespace(desktop_agent=desktop,
                           ollama=SimpleNamespace(base_url="http://127.0.0.1:11434", default_model="qwen3.5:4b"),
                           remote_models=SimpleNamespace(vllm=SimpleNamespace(url="http://127.0.0.1:8787/v1"),
                                                         strata=SimpleNamespace(url="http://127.0.0.1:8797/v1")))


def chat_answer(answer: dict) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})


class Server:
    """An OpenAI-compatible / Ollama server in memory: its answers and what it was asked."""

    def __init__(self, answer: dict, models=("small",), loaded: bool = True, delay_s: float = 0.0):
        self.answer, self.models, self.loaded, self.delay_s = answer, models, loaded, delay_s
        self.requests: list[tuple[str, str, dict]] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.requests.append((request.method, request.url.path, body))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": name} for name in self.models]})
        if request.url.path == "/health":
            return httpx.Response(200, json={"loaded": self.loaded})
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": json.dumps(self.answer)},
                                             "load_duration": 1_500_000_000})
        return chat_answer(self.answer)

    def client(self, spec: str, timeout: float = 0.5) -> role_models.Client:
        runtime = role_models.parse(spec, settings())
        assert not isinstance(runtime, str), runtime
        return role_models.Client(runtime, timeout, httpx.MockTransport(self.handle))


# --------------------------------------------------------------------------- #
# Off, the assignment, the runtimes
# --------------------------------------------------------------------------- #

def test_off_is_the_rules_only_and_imports_nothing_of_the_models():
    assert roles.advisors(settings(on=False, assigned={"decide": "ollama:small"})) is roles.RULES_ONLY
    assert roles.assignment(settings(on=False, assigned={"decide": "ollama:small"}))[roles.DECIDE] == roles.RULES
    code = ("import sys; from engine.tools.desktop import session, plan_desktop, voice_control; "
            "print(any(m in sys.modules for m in ('engine.tools.desktop.role_models', "
            "'engine.tools.desktop.role_gate')))")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == "False", done.stderr


def test_the_default_assignment_is_rules_plus_the_main_model_and_the_brain_is_never_assigned():
    found = roles.assignment(settings(assigned={"brain": "ollama:other", "decide": "ollama:small"}))
    assert found == {"speech": "rules", "brain": "main", "decide": "ollama:small", "motor": "rules", "verify": "rules"}
    assert set(roles.TABLE) == set(roles.ROLES) and [r for r, role in roles.TABLE.items() if role.default == "main"] \
        == [roles.BRAIN]


@pytest.mark.parametrize("spec, expected", [
    ("ollama:small", ("ollama", "small", "http://127.0.0.1:11434")),
    ("vllm:small", ("vllm", "small", "http://127.0.0.1:8787/v1")),
    ("strata:small", ("strata", "small", "http://127.0.0.1:8797/v1")),
    ("llamacpp:http://127.0.0.1:8091#tiny", ("llamacpp", "tiny", "http://127.0.0.1:8091")),
])
def test_a_spec_names_a_runtime_already_integrated(spec, expected):
    runtime = role_models.parse(spec, settings())
    assert (runtime.kind, runtime.model, runtime.url) == expected


@pytest.mark.parametrize("spec, why", [
    ("ollama:qwen3.5:4b", "is the main model"),
    ("llamacpp:http://192.168.1.4:8091", "not a loopback address"),
    ("openai:gpt", "unknown runtime"),
    ("small", "write <runtime>:<model>"),
    ("fake:unregistered", "unknown runtime"),
])
def test_a_spec_that_cannot_serve_a_role_says_why(spec, why):
    assert why in role_models.parse(spec, settings())


# --------------------------------------------------------------------------- #
# The gate: a DESK-BENCH record of the gain, its costs included
# --------------------------------------------------------------------------- #

BASE = {"tasks": 32, "succeeded": 30, "steps": 64, "wait_total_ms": 20000.0, "done_correct": 30, "cards": 4,
        "ram_mb": 0.0, "vram_mb": 0.0, "load_ms": 0.0}


def arm(**changes) -> dict:
    return {**BASE, "assignment": {"decide": "ollama:small"}, "ram_mb": 900.0, "vram_mb": 0.0, "load_ms": 2000.0,
            **changes}


def record(folder: Path, name: str, arm_numbers: dict, kind: str = role_gate.REAL, sha: str = "sha") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"bench": "desk-12", "model_kind": kind, "tasks_sha256": sha}, {"arm": "arm", "task": "S1"},
             {"summary": {"baseline": BASE, "arms": {"arm": arm_numbers}}}]
    (folder / name).write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def test_without_a_record_the_model_is_refused_and_the_command_to_measure_it_is_given(tmp_path):
    ok, why = role_gate.admitted("decide", "ollama:small", role_gate.Limits(), tmp_path, "sha")
    assert not ok and "no DESK-BENCH record" in why and "--assign decide=ollama:small" in why


def test_a_fake_models_record_never_admits(tmp_path):
    record(tmp_path, "a.jsonl", arm(succeeded=32), kind=role_gate.FAKE)
    ok, why = role_gate.admitted("decide", "ollama:small", role_gate.Limits(), tmp_path, "sha")
    assert not ok and "fake-model" in why


def test_a_record_of_another_task_set_does_not_count(tmp_path):
    record(tmp_path, "a.jsonl", arm(succeeded=32), sha="older")
    assert not role_gate.admitted("decide", "ollama:small", role_gate.Limits(), tmp_path, "sha")[0]


@pytest.mark.parametrize("numbers, admitted, said", [
    (arm(succeeded=31), True, "1 more task(s) succeeded"),
    (arm(succeeded=31, ram_mb=4096.0), False, "of RAM"),
    (arm(succeeded=31, vram_mb=512.0), False, "the main model keeps the GPU"),
    (arm(succeeded=31, load_ms=45000.0), False, "loads in 45 s"),
    (arm(succeeded=29), False, "fewer tasks succeeded"),
    (arm(done_correct=32, cards=6), False, "2 more confirmation"),
    (arm(done_correct=32), True, "more correct \"done\""),
    (arm(steps=60), True, "fewer steps"),
    (arm(wait_total_ms=19000.0, load_ms=2000.0), False, "no gain over the rules"),
    (arm(wait_total_ms=17000.0, load_ms=2000.0), True, "1000 ms less, its load time included"),
    ({k: v for k, v in arm(succeeded=31).items() if k != "load_ms"}, False, "does not measure load_ms"),
])
def test_the_gain_is_net_of_ram_vram_and_load_time(tmp_path, numbers, admitted, said):
    record(tmp_path, "a.jsonl", numbers)
    ok, why = role_gate.admitted("decide", "ollama:small", role_gate.Limits(), tmp_path, "sha")
    assert ok is admitted and said in why


def test_the_newest_record_decides(tmp_path):
    record(tmp_path, "2026-12-01_roles.jsonl", arm(succeeded=31))
    record(tmp_path, "2026-12-22_roles.jsonl", arm(succeeded=29))
    ok, why = role_gate.admitted("decide", "ollama:small", role_gate.Limits(), tmp_path, "sha")
    assert not ok and why.startswith("2026-12-22")


def test_on_without_a_record_the_session_keeps_the_rules_and_the_log_says_why(tmp_path, caplog):
    with caplog.at_level("WARNING"):
        found = role_models.advisors(settings(assigned={"decide": "ollama:small"}), tmp_path)
    assert found is roles.RULES_ONLY
    assert "stays on the rules" in caplog.text and "no DESK-BENCH record" in caplog.text


def test_on_with_a_record_of_its_gain_the_role_gets_its_model(tmp_path, monkeypatch):
    monkeypatch.setattr(role_gate, "tasks_sha", lambda path=None: "sha")
    record(tmp_path, "a.jsonl", arm(succeeded=31))
    found = role_models.advisors(settings(assigned={"decide": "ollama:small", "motor": "ollama:other"}), tmp_path)
    assert found.risk is not None and found.done is not None and found.target is None


# --------------------------------------------------------------------------- #
# The client: the schema, the timeout, the GPU never taken from the main model
# --------------------------------------------------------------------------- #

def test_an_ollama_role_model_runs_on_the_cpu_with_the_schema():
    server = Server({"risky": False, "why": "a search"})
    client = server.client("ollama:small")
    found = asyncio.run(client.ask("risk", {"action": "click"}))
    method, path, body = server.requests[0]
    assert found.ok and found.data == {"risky": False, "why": "a search"} and found.load_ms == 1500.0
    assert path == "/api/chat" and body["options"]["num_gpu"] == 0 and body["format"] == role_models.SCHEMAS["risk"]
    assert "tools" not in body and body["options"]["temperature"] == 0


def test_vllm_is_asked_only_when_it_already_serves_the_model():
    server = Server({"risky": False, "why": ""}, models=("another",))
    found = asyncio.run(server.client("vllm:small").ask("risk", {}))
    assert not found.ok and "never loads a model" in found.reason
    assert [path for _m, path, _b in server.requests] == ["/v1/models"]           # no question was sent


def test_strata_with_no_model_loaded_is_not_asked():
    server = Server({"risky": False, "why": ""}, models=("small",), loaded=False)
    found = asyncio.run(server.client("strata:small").ask("risk", {}))
    assert not found.ok and "never loads one on the GPU" in found.reason
    assert not any(path.endswith("/chat/completions") for _m, path, _b in server.requests)


def test_a_slow_model_falls_back_at_once_and_after_three_failures_is_not_asked():
    server = Server({"risky": True, "why": "x"}, delay_s=2.0)
    client = server.client("llamacpp:http://127.0.0.1:8091#tiny", timeout=0.1)
    began = time.monotonic()
    answers = [asyncio.run(client.ask("risk", {})) for _ in range(4)]
    assert all(not answer.ok for answer in answers) and time.monotonic() - began < 1.5
    assert "timeout" in answers[0].reason and "not asked" in answers[3].reason and len(server.requests) == 3


@pytest.mark.parametrize("answer", [{"risky": "yes", "why": ""}, {"risky": True}, {"risky": True, "why": "",
                                                                                 "extra": 1}])
def test_an_answer_outside_the_schema_is_a_fallback(answer):
    assert not asyncio.run(Server(answer).client("vllm:small").ask("risk", {})).ok


# --------------------------------------------------------------------------- #
# The advisors only make the rules stricter
# --------------------------------------------------------------------------- #

def _action(name="Search", role="text"):
    return gate.DesktopAction("click", gate.Target(role=role, name=name, app="mail", window="Inbox"))


def test_the_risk_model_only_raises_a_step_to_the_owners_card():
    risky = role_models.risk_advisor(Server({"risky": True, "why": "it archives the mail"}).client("vllm:small"))
    asked = gate.decide(_action(), "ask")
    raised = asyncio.run(risky(_action(), asked, "archive it"))
    assert asked.verdict == gate.ASK and raised.verdict == gate.CONFIRM and raised.owner_only
    assert "it archives the mail" in raised.reasons[-1]
    calm = role_models.risk_advisor(Server({"risky": False, "why": ""}).client("vllm:small"))
    send = gate.decide(_action("Send", "push button"), "ask")
    assert send.verdict == gate.CONFIRM and asyncio.run(calm(_action("Send", "push button"), send, "")) is send


def test_the_typed_text_never_reaches_the_risk_model():
    server = Server({"risky": False, "why": ""})
    action = gate.DesktopAction("type", gate.Target(role="text", name="Search"), text="my secret words")
    asyncio.run(role_models.risk_advisor(server.client("vllm:small"))(action, gate.decide(action, "ask"), "goal"))
    sent = json.dumps(server.requests[-1][2])
    assert "my secret words" not in sent and '"text_chars\\": 15' in sent


def test_done_and_verify_models_may_only_say_no():
    veto = role_models.done_advisor(Server({"done": False, "why": "the draft is still open"}).client("vllm:small"))
    assert asyncio.run(veto("send it", "\"Sent: 1\" changed", ["Sent: 1"])) == \
        (False, "the decide role's model: not done (the draft is still open)")
    agree = role_models.done_advisor(Server({"done": True, "why": ""}).client("vllm:small"))
    assert asyncio.run(agree("send it", "x", []))[0] is True
    deny = role_models.step_advisor(Server({"effect": False, "why": "nothing changed"}).client("vllm:small"))
    assert asyncio.run(deny("click Refresh", [], []))[0] is False
    broken = role_models.step_advisor(Server({"effect": "?"}).client("vllm:small"))
    assert asyncio.run(broken("click Refresh", [], []))[0] is True              # a fallback never denies


@pytest.mark.parametrize("choice, expected", [(2, 1), (0, None), (3, None)])
def test_the_motor_model_only_picks_among_the_rules_candidates(choice, expected):
    pick = role_models.target_advisor(Server({"choice": choice}).client("vllm:small"))
    candidates = ["button Send in Draft", "button Send in Chat"]
    assert asyncio.run(pick("click Send", "send the draft", candidates)) == expected


@pytest.mark.parametrize("heard, word, instant", [
    ("corri in basso", "scorri", "scorri in basso"),        # a mishearing the shapes do not catch
    ("corri in basso", "premi", ""),                       # only a scroll is ever respelled
    ("scrivi una mail", "scorri", ""),                     # the heard words must mean nothing to the grammar
    ("premi invio", "scorri", ""),                         # already a command: never respelled
])
def test_the_speech_model_only_respells_into_a_scroll_the_rules_accept(heard, word, instant):
    async def ask(_first, _rest):
        return word

    found = asyncio.run(voice_words.model_respelling(heard, voice_words.goal(heard, instant_grammar.parse), ask,
                                                     instant_grammar.parse))
    assert (found.text if found.instant and found.text != heard else "") == instant
