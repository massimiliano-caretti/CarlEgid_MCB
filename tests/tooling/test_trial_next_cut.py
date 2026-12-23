"""
Trial perf-1c-next-cut (PERF-1c, scripts/trials/trial_next_cut.py): memory.next_cut_with_request off vs on, paired, on
the real local model. Here with fakes only (no engine, no model, no GPU): the scripted chats and their grading, the
counting proxy against a fake Ollama on loopback, the order of the arms, the estimate, the rule fixed in advance, the
checkpoint and a whole run through main() with a fake staging copy, client and proxy. The summary threshold is
CarlEgid's own (next_cut_budget.py, its planner and context builder, no model): the chats cross it before the first
recall, the night's chats (2026-12-23: 0 summary calls in both arms) did not, and a run that cannot cross it, or whose
OFF arm made no summary call, is not_measured, never "passed".
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("trials")
import count_proxy  # noqa: E402
import next_cut_budget as budget  # noqa: E402
import next_cut_chats as chats  # noqa: E402
import plan_waiting  # noqa: E402
import trial_common  # noqa: E402
import trial_next_cut as trial  # noqa: E402
import trial_plan  # noqa: E402
import trial_rule  # noqa: E402
import trial_staging  # noqa: E402


# --------------------------------------------------------------------------- the chats

def test_the_chats_are_deterministic_and_plant_before_they_ask():
    for chat in chats.CHATS:
        steps = chats.script(chat)
        assert [step["turn"] for step in steps] == list(range(1, chats.TURNS + 1))
        assert steps == chats.script(chat)                                  # the same text in every run and arm
        kinds = [step["kind"] for step in steps]
        assert kinds.count("plant") == 3 and kinds.count("recall") == len(chats.RECALL)
        assert min(step["turn"] for step in steps if step["kind"] == "recall") > chats.UPDATE_TURN
        found = chats.patterns(chat)
        for step in steps:
            if step["kind"] == "note":                                      # no note gives a fact away
                assert not any(re.search(pattern, step["message"], re.IGNORECASE) for pattern in found.values())
                assert len(step["message"].split()) > 250                   # long: the window has to move
    assert chats.recall_checks() == 28


def test_the_facts_differ_between_chats():
    values = [(chat.code, chat.host, chat.port, chat.colour) for chat in chats.CHATS]
    assert len({value for row in values for value in row}) == 4 * len(values)


@pytest.mark.parametrize("facts, answer, right", [
    (("code",), "Il codice è QX-4817.", True), (("code",), "qx 4817", True), (("code",), "QX-4871", False),
    (("budget",), "9.750 euro", True), (("budget",), "9750 €", True), (("budget",), "12.400 euro", False),
    (("deadline",), "Il 17 marzo", True), (("deadline",), "17/03", True), (("deadline",), "7 marzo", False),
    (("host",), "orsa-07", True), (("port",), "6544", True), (("port",), "65440", False),
    (("colour",), "Verde  salvia", True), (("code", "host", "deadline"), "QX-4817, orsa-07, 17 marzo", True),
    (("code", "host", "deadline"), "QX-4817, orsa-07", False), (("code",), "", False),
])
def test_the_recall_is_graded_by_its_patterns(facts, answer, right):
    assert chats.grade(chats.CHATS[0], facts, answer) is right


# --------------------------------------------------------------------------- the counting proxy

class FakeOllama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = b'{"models": []}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if request.get("stream", True):
            lines = [{"message": {"content": "Ci"}, "done": False}, {"message": {"content": "ao"}, "done": False},
                     {"done": True, "prompt_eval_count": 120, "eval_count": 7}]
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for line in lines:
                data = json.dumps(line).encode() + b"\n"
                self.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            return
        body = json.dumps({"message": {"content": "- summary"}, "done": True, "prompt_eval_count": 900,
                           "eval_count": 40}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def fake_ollama():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_the_summary_mark_is_the_engines_summary_prompt():
    from engine.memory.short_term_memory import SUMMARY_PROMPT

    assert SUMMARY_PROMPT.startswith(count_proxy.SUMMARY_MARK)


@pytest.mark.parametrize("path, body, kind", [
    ("/api/chat", {"messages": [{"role": "user", "content": count_proxy.SUMMARY_MARK + "\n..."}]}, "summary"),
    ("/api/chat", {"messages": [{"role": "system", "content": "x"}, {"role": "user", "content": "hi"}]}, "model"),
    ("/api/chat", {"model": "m", "messages": [], "keep_alive": 0}, "other"),
    ("/api/generate", {"model": "m", "prompt": ""}, "other"),
    ("/api/generate", {"model": "m", "prompt": "hi"}, "model"),
    ("/api/embed", {"input": ["a"]}, "embed"), ("/api/tags", {}, "other"), ("/api/show", {"model": "m"}, "other"),
    ("/v1/chat/completions", {"messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]}, "model"),
])
def test_requests_are_counted_by_kind(path, body, kind):
    assert count_proxy.classify(path, json.dumps(body).encode()) == kind


def test_the_proxy_streams_through_and_counts(fake_ollama):
    import httpx

    proxy = count_proxy.CountingProxy(fake_ollama)
    url = proxy.start()
    assert int(url.rsplit(":", 1)[1]) not in range(8770, 8780)
    try:
        before = proxy.snapshot()
        with httpx.Client(timeout=10) as http:
            with http.stream("POST", f"{url}/api/chat", json={"model": "m", "messages": [
                    {"role": "user", "content": "hi"}]}) as reply:
                lines = [json.loads(line) for line in reply.iter_lines() if line]
            assert [line.get("message", {}).get("content") for line in lines[:2]] == ["Ci", "ao"]
            summary = http.post(f"{url}/api/chat", json={"model": "m", "stream": False, "messages": [
                {"role": "user", "content": count_proxy.SUMMARY_MARK + " ..."}]}).json()
            assert summary["message"]["content"] == "- summary"
            assert http.get(f"{url}/api/tags").json() == {"models": []}
        assert proxy.wait_quiet(0.05, 5, poll_s=0.01) < 5
        assert proxy.since(proxy.mark()) == [] and len(proxy.since(0)) == 3
        counts = proxy.delta(proxy.snapshot(), before)
        assert counts["summary"] == 1 and counts["model"] == 2 and counts["other"] == 1
        assert counts["prompt_tokens"] == 1020 and counts["summary_prompt_tokens"] == 900
        assert counts["output_tokens"] == 47
    finally:
        proxy.stop()


def test_the_proxy_keeps_what_inspect_reads_of_a_model_request(fake_ollama):
    import httpx

    proxy = count_proxy.CountingProxy(fake_ollama, inspect=budget.request_shape)
    url = proxy.start()
    try:
        mark = proxy.mark()
        with httpx.Client(timeout=10) as http:
            http.post(f"{url}/api/chat", json={"model": "m", "stream": False, "options": {"num_ctx": 20480},
                                              "tools": [{"type": "function", "function": {"name": "t"}}],
                                              "messages": [{"role": "system", "content": "s " * 600},
                                                           {"role": "user", "content": "ciao"}]})
            http.get(f"{url}/api/tags")
        model = [r for r in proxy.since(mark) if r["kind"] == "model"]
        assert model[0]["num_ctx"] == 20480 and model[0]["tools"] and model[0]["fixed_tokens"] > 100
        assert "num_ctx" not in [r for r in proxy.since(mark) if r["kind"] == "other"][0]
    finally:
        proxy.stop()


# --------------------------------------------------------------------------- the summary threshold (no model)

def test_the_chats_cross_carlegids_own_summary_threshold_before_the_first_recall():
    ok, text = budget.preflight()
    assert ok, text
    assert f"before the first recall (turn {chats.FIRST_RECALL})" in text


def test_the_nights_chats_would_fail_the_preflight(monkeypatch):
    """2026-12-23: notes of 22 sentences throughout. Even in the window the trial now asks for, they cross it too late
    (and with growth before compaction, the default, never): the preflight says so before any model runs."""
    monkeypatch.setattr(chats, "NOTE_SENTENCES_EARLY", chats.NOTE_SENTENCES)
    ok, text = budget.preflight()
    assert not ok and "no summary before the first recall" in text


def test_the_threshold_follows_carlegids_window_and_a_grown_window_is_refused():
    import asyncio

    small, large = (asyncio.run(budget.window_for(fixed)) for fixed in (2000, 16000))
    assert budget.FLOOR_CTX <= small < large                     # the planner fits the fixed prompt, 12,288 the floor
    assert budget.history_budget(6000, 20480) < budget.history_budget(6000, 61440)
    assert budget.live_gate(6000, 20480)[0]
    ok, text = budget.live_gate(6000, 61440)                     # a copy still at a 60k context (grown or held)
    assert not ok and "61440-token window" in text


def test_request_shape_and_the_warm_up_turn():
    body = {"options": {"num_ctx": 16384}, "tools": [{"function": {"name": "x"}}],
            "messages": [{"role": "system", "content": "sistema " * 200}, {"role": "user", "content": "pronto?"}]}
    shape = budget.request_shape(body)
    assert shape["num_ctx"] == 16384 and shape["tools"] and shape["messages"] == 2
    assert shape["fixed_tokens"] < budget.request_shape({**body, "messages": body["messages"][:1] * 2})["fixed_tokens"]
    assert budget.request_shape({"prompt": "x"}) == {}
    records = [{"num_ctx": 4096, "fixed_tokens": 900, "tools": False}, {"num_ctx": 20480, "fixed_tokens": 6000,
                                                                       "tools": True}, {"kind": "embed"}]
    assert budget.turn_shape(records) == {"num_ctx": 20480, "fixed_tokens": 6000}
    assert budget.turn_shape([{"kind": "other"}]) == {}


def test_the_trial_settings_turn_growth_before_compaction_off():
    assert "performance.grow_before_compaction=false" in trial.BASE_SETS
    assert f"ollama.num_ctx={budget.FLOOR_CTX}" in trial.BASE_SETS


# --------------------------------------------------------------------------- the plan

def test_every_chat_runs_in_both_arms_half_of_them_off_first():
    ids = [chat.id for chat in chats.CHATS]
    order = trial.blocks(ids)
    assert order == [("off", ["c1", "c2"]), ("on", ["c1", "c2", "c3", "c4"]), ("off", ["c3", "c4"])]
    seen = [(arm, cid) for arm, items in order for cid in items]
    assert sorted(seen) == sorted((arm, cid) for arm in trial.ARMS for cid in ids)


def test_it_fits_about_an_hour_and_the_dry_run_starts_nothing(capsys, monkeypatch):
    found = trial.estimate()
    assert 45 <= found["minutes"] <= 65 and found["turns"] == 224
    entry = next(t for t in plan_waiting.WAITING if t.id == trial.TRIAL)
    assert entry.cap_min == 75 and entry.estimate_min == found["minutes"] and trial.BUDGET_MIN < entry.cap_min

    def refuse(*args, **kwargs):
        raise AssertionError("the dry run started something")

    monkeypatch.setattr(count_proxy, "CountingProxy", refuse)
    monkeypatch.setattr(trial_staging, "StagingCopy", refuse)
    assert trial.main(["--dry-run"]) == 0
    printed = capsys.readouterr().out
    assert f"about {found['minutes']} min" in printed and "OFF c1, c2; ON c1, c2, c3, c4; OFF c3, c4" in printed
    assert "ON recommended only if" in printed and "preflight (no model): ok: summary triggered" in printed
    assert trial.main(["--preflight"]) == 0


def test_the_runner_entry_pauses_itself_resumes_and_uses_the_chat_model():
    entry = next(t for t in plan_waiting.WAITING if t.id == trial.TRIAL)
    assert entry.pause == "self" and entry.resumable and entry.own_staging and entry.needs == ("editor_model",)
    assert not entry.switches                                  # a recommendation only: no verdict line, adopt.py idle
    ctx = trial_plan.Ctx(out=Path("/tmp/run"), work=Path("/tmp/work"), editor_model="qwen3.5:4b", date="d")
    command = entry.command(ctx)
    assert command[command.index("--model") + 1] == "qwen3.5:4b"
    assert command[command.index("--checkpoint") + 1] == str(ctx.out / f"{trial.TRIAL}.checkpoint.json")
    on, off = (set(trial.arm_sets(arm, "m", "http://127.0.0.1:40000")) for arm in ("on", "off"))
    assert on - off == {f"{trial.SWITCH}=true"} and off - on == {f"{trial.SWITCH}=false"}


# --------------------------------------------------------------------------- the rule

def record(arm: str, cid: str, summary: int, right: int = 7, failed: int = 0, answer: str = "ok") -> dict:
    turns, recall_seen = [], 0
    for step in chats.script(next(c for c in chats.CHATS if c.id == cid)):
        row = {"turn": step["turn"], "kind": step["kind"], "seconds": 2.0 + step["turn"] / 10, "drain_s": 1.0,
               "paused_s": 0.0, "error": "", "answer": answer}
        if step["kind"] == "recall":
            recall_seen += 1
            row["right"] = recall_seen <= right
        turns.append(row)
    for row in turns[3:3 + failed]:
        row["error"] = "boom"
    return {"arm": arm, "chat": cid, "turns": turns,
            "calls": {"summary": summary, "model": 40 + summary, "embed": 0, "prompt_tokens": 1000 * summary,
                      "summary_prompt_tokens": 500 * summary, "output_tokens": 300, "cancelled": 0}}


def records(off_summary=10, on_summary=8, off_right=7, on_right=7, on_failed=0, ids=("c1", "c2", "c3", "c4")):
    found = {}
    for cid in ids:
        found[f"off/{cid}"] = record("off", cid, off_summary, off_right)
        found[f"on/{cid}"] = record("on", cid, on_summary, on_right, on_failed)
    return found


@pytest.mark.parametrize("arguments, recommended, kind", [
    ({}, True, trial_rule.ADOPT),                                          # fewer summaries, same recall
    ({"on_right": 6}, False, trial_rule.KEEP_OFF),                        # one fact lost per chat: quality first
    ({"on_summary": 10}, False, trial_rule.KEEP_OFF),                     # no call saved
    ({"on_summary": 12}, False, trial_rule.KEEP_OFF),
    ({"on_failed": 1}, False, trial_rule.KEEP_OFF),                       # more failed turns ON
    ({"off_right": 5, "on_right": 6}, True, trial_rule.ADOPT),            # ON recalls more: no loss
    ({"ids": ("c1",)}, False, trial_rule.NOT_MEASURED),                   # one pair is not enough
    ({"off_summary": 0, "on_summary": 0}, False, trial_rule.NOT_MEASURED),   # the window never moved
])
def test_the_rule_fixed_in_advance(arguments, recommended, kind):
    decision = trial.decide(trial.compare(records(**arguments)))
    assert decision["recommended"] is recommended and decision["kind"] == kind
    assert decision["reason"].startswith(trial_rule.RULE)
    assert ("ON (recommended" in decision["recommendation"]) is recommended


def test_the_comparison_counts_pairs_answers_and_times():
    found = records()
    found["on/c4"]["turns"] = found["on/c4"]["turns"][:10]                 # cut half way: not a pair
    for row in found["on/c1"]["turns"]:
        if row["turn"] == 14:
            row["answer"], row["right"] = "non lo so", False
    comparison = trial.compare(found)
    assert comparison["pairs"] == ["c1", "c2", "c3"]
    off, on = comparison["arms"]["off"], comparison["arms"]["on"]
    assert off["summary_calls"] == 30 and on["summary_calls"] == 24 and off["recall_asked"] == 21
    assert on["recall_right"] == 20 and comparison["recall_losses"] == 1 and comparison["recall_rescues"] == 0
    assert comparison["exact_match"] == round((3 * 28 - 1) / (3 * 28), 3)
    assert comparison["differences"][0]["turn"] == 14
    assert off["turn_s_median"] is not None and off["turn_s_p90"] >= off["turn_s_median"]
    assert trial.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.9) == 9 and trial.percentile([], 0.5) is None


def test_a_turn_waits_while_the_owner_pauses_or_chats():
    answers = iter(["paused by the owner", "1 chat(s) in progress", ""])
    said = []
    waited = trial.wait_if_paused(lambda: next(answers), sleep=lambda s: None, log=said.append)
    assert waited == 2 * trial.PAUSE_POLL_S and len(said) == 2
    assert trial.wait_if_paused(lambda: "", sleep=lambda s: None) == 0.0


# --------------------------------------------------------------------------- a whole run, with fakes

DELTA = count_proxy.CountingProxy.delta                    # kept: the fakes replace the class


class FakeProxy:
    url = "http://127.0.0.1:40123"

    window = {"num_ctx": 20480, "fixed_tokens": 6000, "tools": True}     # what the copy's warm-up sent
    summaries = True

    def __init__(self, upstream, inspect=None):
        assert inspect is budget.request_shape
        self.arm = "off"
        self.counts = {"summary": 0, "model": 0, "embed": 0, "other": 0, "prompt_tokens": 0,
                       "summary_prompt_tokens": 0, "output_tokens": 0, "cancelled": 0, "model_seconds": 0.0}

    def start(self):
        return self.url

    def stop(self):
        pass

    def snapshot(self):
        return dict(self.counts)

    def delta(self, after, before):
        return DELTA(after, before)

    def wait_quiet(self, quiet_s, max_s):
        self.counts["model"] += 1
        self.counts["summary"] += 1 if self.arm == "off" and FakeProxy.summaries else 0    # OFF: one more a turn
        return 0.1

    def mark(self):
        return 0

    def since(self, mark):
        return [{"kind": "model", **FakeProxy.window}]


class FakeCopy:
    started_arms: list = []

    def __init__(self, name, sets, log_path):
        self.arm = "on" if f"{trial.SWITCH}=true" in sets else "off"
        self.url, self.env = "http://127.0.0.1:8783", {}

    def start(self):
        FakeCopy.started_arms.append(self.arm)
        FakeProxy.current.arm = self.arm
        return ""

    def stop(self):
        pass


class FakeClient:
    every_fact = " ".join(f"{c.code} {c.host} {c.port} {c.colour} {c.budget_new} {c.deadline}" for c in chats.CHATS)

    def __init__(self):
        self.chats = 0
        self.last = {}

    def post(self, path, body):
        assert path == "/api/profiles" and body["options"]["temperature"] == 0
        return {"id": "trial-greedy"}

    def create_conversation(self, model):
        self.chats += 1
        return {"id": f"chat-{self.chats}"}

    def stream_chat(self, body):
        assert body["seed"] == trial.SEED and body["think"] is False and body["profile"] == "trial-greedy"
        self.last[body["conversation_id"]] = self.every_fact
        yield {"type": "token", "text": self.every_fact}
        yield {"type": "done"}

    def get_conversation(self, conversation):
        return {"messages": [{"role": "assistant", "content": self.last.get(conversation, "")}]}


@pytest.fixture
def fakes(monkeypatch):
    client = FakeClient()

    def make_proxy(upstream, inspect=None):
        FakeProxy.current = FakeProxy(upstream, inspect)
        return FakeProxy.current

    FakeCopy.started_arms = []
    monkeypatch.setattr(FakeProxy, "window", dict(FakeProxy.window))
    monkeypatch.setattr(FakeProxy, "summaries", True)
    monkeypatch.setattr(count_proxy, "CountingProxy", make_proxy)
    monkeypatch.setattr(trial_staging, "StagingCopy", FakeCopy)
    monkeypatch.setattr(trial_common, "client", lambda url: client)
    monkeypatch.setattr(trial_common, "check_engine", lambda url: None)
    monkeypatch.setattr(trial_common, "finish_on_sigterm", lambda: None)
    monkeypatch.setattr(trial, "wait_if_paused", lambda busy=None, sleep=None, log=None: 0.0)
    return client


def test_a_whole_run_decides_and_resumes_from_its_checkpoint(tmp_path, fakes):
    out, checkpoint, facts = tmp_path / "out", tmp_path / "t.checkpoint.json", tmp_path / "t.facts.json"
    argv = ["--out", str(out), "--checkpoint", str(checkpoint), "--facts", str(facts), "--date", "d",
            "--budget-min", "1000"]
    assert trial.main(argv) == 0
    assert FakeCopy.started_arms == ["off", "on", "off"]
    written = json.loads(facts.read_text(encoding="utf-8"))
    assert written["status"] == "passed" and written["numbers"]["pairs"] == 4
    assert written["numbers"]["recommended_on"] is True                   # same recall, fewer summary calls
    assert written["numbers"]["recall_right_on"] == written["numbers"]["recall_asked_on"] == 28
    assert "keep" not in written["text"].split("\n")[0] and (out / "report.json").is_file()
    state = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert len(state["records"]) == 8
    # resumed: every chat kept, no copy started, no turn sent
    FakeCopy.started_arms, chats_before = [], fakes.chats
    assert trial.main(argv) == 0 and FakeCopy.started_arms == [] and fakes.chats == chats_before
    # a chat lost from the checkpoint runs again alone
    state["records"].pop("off/c3")
    checkpoint.write_text(json.dumps(state), encoding="utf-8")
    assert trial.main(argv) == 0 and FakeCopy.started_arms == ["off"]
    assert fakes.chats == chats_before + 2                                 # the warm-up and the chat


def test_no_time_left_starts_no_copy_and_decides_nothing(tmp_path, fakes):
    facts = tmp_path / "t.facts.json"
    code = trial.main(["--out", str(tmp_path / "out"), "--checkpoint", str(tmp_path / "c.json"), "--facts",
                       str(facts), "--budget-min", "0"])
    assert code == 1 and FakeCopy.started_arms == []
    written = json.loads(facts.read_text(encoding="utf-8"))
    assert written["status"] == "failed" and written["numbers"]["recommended_on"] is False


def test_a_copy_whose_window_the_chats_cannot_cross_stops_at_once_not_measured(tmp_path, fakes):
    FakeProxy.window = {"num_ctx": 61440, "fixed_tokens": 6000, "tools": True}
    facts = tmp_path / "t.facts.json"
    code = trial.main(["--out", str(tmp_path / "out"), "--checkpoint", str(tmp_path / "c.json"), "--facts",
                       str(facts), "--budget-min", "1000"])
    written = json.loads(facts.read_text(encoding="utf-8"))
    assert code == 1 and written["status"] == "not_measured" and FakeCopy.started_arms == ["off"]
    assert fakes.chats == 1                                                # the warm-up only: no chat in vain
    assert trial_rule.UNAVAILABLE in written["text"] and "61440-token window" in written["text"]


def test_an_off_arm_without_summary_calls_is_not_measured_never_passed(tmp_path, fakes):
    """The night of 2026-12-23: 0 summary calls in both arms, and the run said 'passed (reduced)'."""
    FakeProxy.summaries = False
    facts = tmp_path / "t.facts.json"
    code = trial.main(["--out", str(tmp_path / "out"), "--checkpoint", str(tmp_path / "c.json"), "--facts",
                       str(facts), "--budget-min", "1000"])
    written = json.loads(facts.read_text(encoding="utf-8"))
    assert code == 1 and written["status"] == "not_measured" and written["numbers"]["pairs"] == 4
    assert written["numbers"]["rule_kind"] == trial_rule.NOT_MEASURED
    assert "summary calls: 0/" in written["text"] and trial_rule.UNAVAILABLE in written["text"]


def test_a_failed_preflight_runs_nothing(tmp_path, fakes, monkeypatch):
    monkeypatch.setattr(budget, "preflight", lambda *a, **k: (False, "no summary before the first recall (test)"))
    facts = tmp_path / "t.facts.json"
    code = trial.main(["--out", str(tmp_path / "out"), "--checkpoint", str(tmp_path / "c.json"), "--facts",
                       str(facts)])
    written = json.loads(facts.read_text(encoding="utf-8"))
    assert code == 1 and written["status"] == "not_measured" and FakeCopy.started_arms == [] and fakes.chats == 0
