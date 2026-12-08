"""The launch plan's drivers (bench/latency/*): their pure parts, without an engine."""

from __future__ import annotations

from datetime import date

import pytest

from bench.latency import area_paths, soak, whole_request_bench
from engine.maintenance.evaluation import plans


def test_their_plans_are_pre_registered_and_valid():
    for name in ("l2-whole-request", "l3-coding", "l5-area-paths", "l5-area-paths-v2", "l6-soak", "l6-soak-v2"):
        assert plans.load(name)["id"] == name


def test_the_soak_mix_needs_no_domain_agent_and_records_under_its_own_plan():
    assert "agent_task" not in soak.MIX and all(cls in soak.REQUESTS for cls in soak.MIX)
    assert soak.PLAN == "l6-soak-v2" and "MIX v2" in plans.load(soak.PLAN)["sets"]["test"]


def test_agent_task_runs_only_when_the_profile_has_the_domain_agents():
    off = {"profile": "full", "features": [{"name": "core", "active": True}, {"name": "agents", "active": False}]}
    assert whole_request_bench.not_in_profile(off, ["one_line", "agent_task"]) == \
        {"agent_task": "not in profile (full: no agents)"}
    on = {"features": [{"name": "agents", "active": True}]}
    assert whole_request_bench.not_in_profile(on, ["agent_task"]) == {}
    assert whole_request_bench.not_in_profile(off, ["one_line"]) == {}


@pytest.mark.parametrize("bench, argv", [(whole_request_bench, ["--model", "m"]), (area_paths, ["--model", "m"]),
                                         (soak, ["--model", "m", "--pid", "1"])])
def test_the_benches_that_write_chats_refuse_the_live_engine(bench, argv, monkeypatch, capsys):
    monkeypatch.setattr(bench, "ENGINE", "https://127.0.0.1:8780")
    assert bench.main(argv) == 2 and "staging engine" in capsys.readouterr().err


def test_allow_live_on_the_live_engine_gets_no_guard(monkeypatch):
    """With --allow-live the bench's own turns are the live engine's chats: a LiveChatGuard would take each run for
    an overlapped one and rerun it for ever. bench_guard gives a NoGuard there, with every call the benches make."""
    import live_chat_guard

    monkeypatch.setenv("CARLEGID_LIVE_ENGINE", "https://127.0.0.1:8780")
    guard = live_chat_guard.bench_guard("https://127.0.0.1:8780")
    assert isinstance(guard, live_chat_guard.NoGuard)
    assert guard.measure(lambda: 1, ()) == 1 and soak.one_request.__name__
    guard.wait_idle(), guard.run_started()
    assert not guard.run_ended()["contended"] and (guard.summary() or {}).get("paused_s", 0) == 0


def test_the_area_checks_are_deterministic(tmp_path):
    run = area_paths.Run(tmp_path)
    check = area_paths.AREAS["computation"].check
    assert check("La media è 7,8.", run) and not check("La media è 8.", run)
    (tmp_path / "note.md").write_text("# Spesa\n- latte\n- pane\n- uova\n")
    assert area_paths.AREAS["documents"].check("fatto", run)
    assert area_paths.wilson(19, 20) == [0.764, 0.991] and area_paths.wilson(20, 20)[0] > 0.83


def test_the_v2_areas_check_files_by_their_header_and_tasks_by_the_engine(tmp_path):
    png, wav = tmp_path / "out" / "circle.png", tmp_path / "speech.wav"
    png.parent.mkdir()
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 16)
    wav.write_bytes(b"RIFF\0\0\0\0WAVEfmt " + b"\0" * 8)
    named = area_paths.Run(tmp_path / "elsewhere", tool_texts=[f"Created: {png} and its SVG"])
    (tmp_path / "elsewhere").mkdir()
    assert area_paths.AREAS["media"].check("", named)                       # the path named by the tool result
    assert area_paths.AREAS["voice"].check("", area_paths.Run(tmp_path))     # or a file in the path's folder
    spaced = tmp_path / "PYTHON CODE" / "speech.wav"                       # the engine's own folder may have a space
    spaced.parent.mkdir()
    spaced.write_bytes(wav.read_bytes())
    assert area_paths.AREAS["voice"].check("", area_paths.Run(tmp_path / "elsewhere", files=[spaced]))
    fake = tmp_path / "fake.png"
    fake.write_text("not an image")
    assert not area_paths.AREAS["media"].check(f"saved {fake}", area_paths.Run(tmp_path / "elsewhere"))
    day = date(2026, 11, 11)                 # a task by schedule_task or by CarlEgid from the request: due 14/11 09:00
    due = {"id": "t1", "prompt": "Comprare il pane", "schedule": {"at": "2026-11-14T09:00"}}
    tasks = area_paths.Run(tmp_path, created_tasks=[due], day=day)
    assert area_paths.AREAS["automations"].check("Fatto", tasks)
    today = {**due, "schedule": {"at": "2026-11-11T09:00"}}               # L5 2026-11-11: "tra 3 giorni" lost
    assert not area_paths.AREAS["automations"].check("Fatto", area_paths.Run(tmp_path, created_tasks=[today], day=day))
    assert not area_paths.AREAS["automations"].check("Fatto", area_paths.Run(tmp_path))
    assert not area_paths.AREAS["automations"].tool                        # the request itself schedules it
    assert area_paths.AREAS["agents"].check("180,16 g/mol", tasks) and area_paths.AREAS["research"].check("1642", tasks)


def test_the_profile_and_the_doctor_rule_out_areas_before_any_run():
    features = {"profile": "minimal", "features": [{"name": "core", "active": True},
                                                   {"name": "coding", "active": False}]}
    doctor = {"checks": [{"id": "models", "status": "ok"}, {"id": "gpu", "status": "fail"}]}
    out = area_paths.gate(features, doctor, ["computation", "coding", "voice"])
    assert out == {"coding": "not in profile (minimal: no coding)", "voice": "not in profile (minimal: no voice)"}
    broken = {"checks": [{"id": "ollama", "status": "fail"}]}
    assert area_paths.gate(features, broken, ["computation"]) == {"computation": "dependency missing (ollama)"}


def test_a_failure_is_classified_by_what_the_turn_did(tmp_path):
    area = area_paths.AREAS["agents"]
    assert area_paths.classify(False, area, area_paths.Run(tmp_path), False) == "no tool called"
    assert area_paths.classify(False, area, area_paths.Run(tmp_path, tool_names=["calculator"]), False) == \
        "chem_molar_mass not called"
    called = area_paths.Run(tmp_path, tool_names=["chem_molar_mass"])
    assert area_paths.classify(False, area, called, True) == "tool error"
    assert area_paths.classify(False, area, called, False) == "wrong result"


def test_a_budget_stops_the_rounds_and_a_short_run_is_a_pilot():
    assert area_paths.round_fits(0, 0, 60) and area_paths.round_fits(10_000, 0, 60)     # the first round always runs
    assert area_paths.round_fits(5_000, 3, 0)                                           # no budget
    assert area_paths.round_fits(600, 3, 900) and not area_paths.round_fits(700, 3, 900)
    assert area_paths.run_name("full", "qwen3.5:4b", 20, 20, "20261201-0600") == "full-qwen3.5-4b-20261201-0600"
    assert area_paths.run_name("full", "qwen3.5:4b", 7, 20, "20261201-0600").endswith("-pilot")
    assert area_paths.run_name("full", "m", 7, 20, "x", named="mine") == "mine-pilot"      # --run is marked too
    assert area_paths.run_name("full", "m", 20, 20, "x", named="mine") == "mine"


def test_a_folder_the_engine_refuses_is_found_before_any_model_runs(tmp_path):
    import httpx

    seen = []

    def engine(refuse: bool):
        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request.method)
            if request.method == "POST":
                return httpx.Response(200, json={"id": "c1"})
            if request.method == "PATCH" and refuse:
                return httpx.Response(400, json={"detail": "Hidden folders cannot be opened as a project"})
            return httpx.Response(200, json={})
        return httpx.Client(transport=httpx.MockTransport(handle))

    assert area_paths.folder_refused(engine(False), tmp_path) == ""
    assert "Hidden folders" in area_paths.folder_refused(engine(True), tmp_path)
    assert seen.count("DELETE") == 2                                     # the probe chat never stays


def test_the_benches_talk_to_the_https_engine_with_its_own_authority():
    chosen = {"CARLEGID_ENGINE", "CARLEGID_ENGINE_URL", "CARLEGID_CONFIG"} & set(__import__("os").environ)
    assert whole_request_bench.ENGINE.startswith("https://") or chosen
    assert whole_request_bench.VERIFY is True or str(whole_request_bench.VERIFY).endswith("authority.pem")


def test_p90_and_the_soak_slope():
    assert whole_request_bench.p90(list(range(1, 11))) == 9
    flat = [{"at": hour * 3600.0 + minute * 300, "rss_mb": 500.0} for hour in range(6) for minute in range(12)]
    growing = [{**point, "rss_mb": 500.0 + (point["at"] / 3600) * 10} for point in flat]
    assert soak.slope(flat, "rss_mb")["slope_per_h"] == 0.0
    found = soak.slope(growing, "rss_mb")
    assert abs(found["slope_per_h"] - 10.0) < 1e-6 and found["interval"][0] > 0


def test_the_latency_bench_answers_a_permission_with_a_decision_the_engine_accepts():
    """The bench approved permissions with "allow", which the engine refuses (400): the request then waited ~10 min
    and every coding cell of the 2026-12-08 run measured that wait. Every decision it sends must be a valid one."""
    import inspect
    import re

    from engine.security.permissions.permission_manager import VALID_DECISIONS

    sent = re.findall(r'"decision":\s*"([a-z_]+)"', inspect.getsource(whole_request_bench))
    assert sent and set(sent) <= VALID_DECISIONS


def test_coding_busy_holds_the_busy_model_and_says_when_the_cpu_lane_cannot_answer(monkeypatch, tmp_path):
    """The CPU lane never takes a model a running turn uses: with the busy coding turn on the measured model itself
    (the run of 2026-12-08) every light request waited for its own model and the lane never answered. --busy-model
    puts the coding turn on another model; the default stays --model, and the bench says what that cannot measure."""
    assert "CPU lane never answers" in whole_request_bench.lane_note("qwen3.5:4b", "qwen3.5:4b")
    assert whole_request_bench.lane_note("qwen3.5:4b", "qwen3.5:9b") == ""
    sent: list[tuple[str, str]] = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def delete(self, url):
            return None

    def send(client, chat, model, message):
        sent.append((chat, model))
        return {"ttft_s": 1.0, "total_s": 1.0, "lane": False}

    chats = iter(["measured", "busy"])
    monkeypatch.setattr(whole_request_bench, "send", send)
    monkeypatch.setattr(whole_request_bench, "_chat", lambda client, folder=None: next(chats))
    monkeypatch.setattr(whole_request_bench, "_copy_micro", lambda base: base)
    monkeypatch.setattr(whole_request_bench.httpx, "Client", Client)
    monkeypatch.setattr(whole_request_bench.time, "sleep", lambda seconds: None)
    whole_request_bench.run_once(Client(), "one_line", "coding_busy", "qwen3.5:4b", tmp_path, "qwen3.5:9b")
    assert sorted(sent) == [("busy", "qwen3.5:9b"), ("measured", "qwen3.5:4b")]
