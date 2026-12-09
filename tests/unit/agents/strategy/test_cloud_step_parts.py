"""
PC-2.1, the parts of the cloud step that need no turn (engine/agents/strategy/cloud_step, engine/security/privacy/
never_leaves.py), no network and no real cloud call:

  - off by default: nothing set, no file written, the status says "off", the monitor shows nothing;
  - the chain: only a remote model at the END of agent.escalation_models is the cloud step's (a server on this
    computer never is); the prices are the owner's (agent.cloud_prices; in USD the Statistics' prices too), never
    guessed; the cost is tokens x price;
  - the ledger (data/cloud_spend.json): one day's calls, tokens and spend, owner-only file, a day first counted in
    another currency marked, old days dropped, a broken file read as empty;
  - the status (GET /api/system/cloud-step, owner only, its contract) names the first reason the step would not run;
  - the never-leaves flag: global, the project's switch (column projects.never_leaves, migration 35, the project
    route), CarlEgid.md's front matter; the remote gate and the expert calls refuse such a chat before sending;
  - the live metrics mark a call that left the computer, with its cost; the live monitor's `cloud` part.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from types import SimpleNamespace

import pytest

from engine.agents.strategy.cloud_step import config, ledger, report

MODEL = "claude-x@anthropic"


def set_agent(settings, **values):
    for name, value in values.items():
        setattr(settings.agent, name, value)
    return settings


def usable_backend(local=False):
    return SimpleNamespace(handles=lambda model: True, stays_local=lambda model: local)


def switched_on(settings, **values):
    """The cloud step on with every check passing (a backend is passed separately)."""
    return set_agent(settings, escalation_cloud="on", escalation_models=["qwen3-coder:30b", MODEL],
                     cloud_prices={"claude-*@anthropic": [3, 15]}, cloud_daily_budget=2.0, **values)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def test_off_by_default_nothing_is_written_and_nothing_shown(isolated_settings):
    settings = isolated_settings
    agent = settings.agent
    assert (agent.escalation_cloud, agent.cloud_approval, agent.cloud_daily_budget, agent.cloud_prices,
            agent.never_leaves) == ("off", "ask", 0.0, {}, False)
    assert not config.switched_on(settings) and config.cloud_model(settings) == ""
    assert config.budget(settings) == 0.0 and config.currency(settings) == "USD" and config.approval(settings) == "ask"
    assert config.price(settings, MODEL) is None                        # no price is ever guessed
    state = report.status(settings, usable_backend())
    assert state["problem"] == report.OFF and not state["usable"] and state["price"] is None
    assert state["today"]["spent"] == 0 and state["recent"] == []
    assert report.monitor_part(settings, usable_backend()) is None
    assert not ledger.path_of(settings.paths.data_dir).exists()          # reading writes nothing


def test_the_cloud_model_is_only_a_remote_last_entry(isolated_settings):
    settings = isolated_settings
    for value, on in ((True, True), ("on", True), ("ON ", True), ("yes", True), (False, False), ("off", False),
                      ("", False), (None, False)):
        set_agent(settings, escalation_cloud=value)
        assert config.switched_on(settings) is on, value
    for chain, expected in ((["qwen3:8b", MODEL], MODEL), ([MODEL, "qwen3:8b"], ""), (["qwen3:8b"], ""),
                            (["qwen3:8b", "inkling@colibri"], ""), (["x@vllm"], ""), (["x@strata"], ""),
                            ("qwen3:8b, gpt-y@openai", "gpt-y@openai"), ([], ""), (None, "")):
        set_agent(settings, escalation_models=chain)
        assert config.cloud_model(settings) == expected, chain
    set_agent(settings, cloud_max_steps="x", cloud_daily_budget=-3, cloud_currency=" eur ", cloud_approval="AUTO")
    assert (config.max_steps(settings), config.budget(settings), config.currency(settings),
            config.approval(settings)) == (12, 0.0, "EUR", "auto")
    set_agent(settings, cloud_approval="yes please")
    assert config.approval(settings) == "ask"                            # anything else asks


def test_prices_are_the_owners_and_the_cost_is_counted_from_them(isolated_settings):
    settings = isolated_settings
    set_agent(settings, cloud_prices={"claude-*@anthropic": [3, 15], "bad@x": ["a", 1], "neg@x": [-1, 2]})
    assert config.price(settings, MODEL) == (3.0, 15.0)
    assert config.price(settings, "bad@x") is None and config.price(settings, "neg@x") is None
    settings.integrations["usage_prices"] = {"models": {"gpt-*": [1.25, 10]}}
    set_agent(settings, cloud_prices={})
    assert config.price(settings, "gpt-y@openai") == (1.25, 10.0)        # USD: the Statistics' prices count too
    set_agent(settings, cloud_currency="EUR")
    assert config.price(settings, "gpt-y@openai") is None                # other currency: only agent.cloud_prices
    assert config.cost((3.0, 15.0), 120, 7) == pytest.approx(0.000465)
    assert config.cost((3.0, 15.0), 1_000_000, 100_000) == pytest.approx(4.5)
    assert config.cost(None, 10**6, 10**6) == 0.0 and config.cost((3.0, 15.0), -5, -5) == 0.0
    assert config.price(SimpleNamespace(agent=SimpleNamespace()), MODEL) is None     # no integrations: no crash


# --------------------------------------------------------------------------- #
# The ledger
# --------------------------------------------------------------------------- #

def test_the_ledger_counts_a_day_in_an_owner_only_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "today", lambda: "2026-12-09")
    assert ledger.day(tmp_path)["spent"] == 0 and not ledger.path_of(tmp_path).exists()
    first = ledger.add(tmp_path, model=MODEL, currency="USD", input_tokens=1000, output_tokens=100, cost=0.0045,
                       new_turn=True)
    second = ledger.add(tmp_path, model=MODEL, currency="USD", input_tokens=2000, output_tokens=4096, cost=0.0674,
                        estimated=True)
    assert first["calls"] == 1 and first["turns"] == 1
    assert (second["calls"], second["turns"], second["input_tokens"], second["output_tokens"],
            second["estimated_calls"]) == (2, 1, 3000, 4196, 1)
    assert second["spent"] == pytest.approx(0.0719) and second["models"][MODEL]["calls"] == 2
    path = ledger.path_of(tmp_path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["version"] == 1 and stored["days"]["2026-12-09"]["spent"] == pytest.approx(0.0719)
    assert ledger.day(tmp_path)["date"] == "2026-12-09" and ledger.day(tmp_path, "2026-12-08")["calls"] == 0
    other = ledger.add(tmp_path, model=MODEL, currency="EUR", input_tokens=1, output_tokens=1, cost=0.01)
    assert other["mixed_currency"] and other["currency"] == "USD"        # the day keeps its first currency
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_the_ledger_keeps_the_recent_days_and_reads_a_broken_file_as_empty(tmp_path, monkeypatch):
    for when in ("2026-09-01", "2026-12-07", "2026-12-08", "2026-12-09"):
        monkeypatch.setattr(ledger, "today", lambda when=when: when)
        ledger.add(tmp_path, model=MODEL, currency="USD", input_tokens=10, output_tokens=10, cost=0.5)
    recent = ledger.recent(tmp_path, 7)
    assert [row["date"] for row in recent] == ["2026-12-09", "2026-12-08", "2026-12-07"]   # older than 62 days: gone
    assert recent[0] == {"date": "2026-12-09", "spent": 0.5, "currency": "USD", "calls": 1}
    assert ledger.recent(tmp_path, 1)[0]["date"] == "2026-12-09"
    ledger.path_of(tmp_path).write_text("{not json", encoding="utf-8")
    assert ledger.day(tmp_path)["spent"] == 0 and ledger.recent(tmp_path) == []
    assert ledger.add(tmp_path, model=MODEL, currency="USD", input_tokens=1, output_tokens=1, cost=0.1)["calls"] == 1


# --------------------------------------------------------------------------- #
# The status (Settings, the CLI, the monitor)
# --------------------------------------------------------------------------- #

def test_the_status_names_the_first_reason_it_would_not_run(isolated_settings, monkeypatch):
    settings = isolated_settings
    monkeypatch.setattr(ledger, "today", lambda: "2026-12-09")

    def problem(backend=None):
        return report.status(settings, backend)["problem"]

    set_agent(settings, escalation_cloud="on")
    assert problem() == report.NO_CLOUD_MODEL
    set_agent(settings, escalation="off")
    assert problem() == report.ESCALATION_OFF                            # the chain itself is off
    set_agent(settings, escalation="auto", escalation_models=["qwen3-coder:30b", MODEL])
    assert problem() == report.NOT_SET_UP and problem(usable_backend(local=True)) == report.NOT_SET_UP
    assert problem(usable_backend()) == report.NO_PRICE
    set_agent(settings, cloud_prices={"claude-*@anthropic": [3, 15]})
    assert problem(usable_backend()) == report.NO_BUDGET
    set_agent(settings, cloud_daily_budget=2.0)
    state = report.status(settings, usable_backend())
    assert state["usable"] and state["problem"] == "" and state["model"] == MODEL
    assert state["price"] == {"input": 3.0, "output": 15.0, "per": "1M tokens"}
    assert (state["approval"], state["max_steps"], state["currency"], state["budget"]) == ("ask", 12, "USD", 2.0)
    set_agent(settings, never_leaves=True)
    assert problem(usable_backend()) == report.NEVER_LEAVES
    set_agent(settings, never_leaves=False)
    ledger.add(settings.paths.data_dir, model=MODEL, currency="USD", input_tokens=500_000, output_tokens=40_000,
               cost=2.1, new_turn=True)
    state = report.status(settings, usable_backend())
    assert state["problem"] == report.BUDGET_USED and state["today"]["left"] == 0
    assert state["today"]["spent"] == 2.1 and state["today"]["turns"] == 1 and state["recent"][0]["calls"] == 1
    part = report.monitor_part(settings, usable_backend())
    assert part == {"model": MODEL, "usable": False, "problem": report.BUDGET_USED, "currency": "USD", "budget": 2.0,
                    "never_leaves": False, "spent": 2.1, "calls": 1}
    set_agent(settings, cloud_daily_budget=5.0, cloud_currency="EUR")
    assert problem(usable_backend()) == report.BUDGET_USED                # today counted in USD: read as used up


def route_app(settings, backend=None):
    from fastapi import FastAPI

    from engine.api.errors import install_error_handlers
    from engine.api.network_gate import NetworkGateMiddleware
    from engine.api.routes.system import cloud_step

    tokens = {"admin-token": {"id": "u1", "role": "admin"}, "user-token": {"id": "u2", "role": "user"}}
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(cloud_step.router)
    app.add_middleware(NetworkGateMiddleware, interface_port=8781, lan_access=True)
    app.state.services = SimpleNamespace(settings=settings, remote_models=backend,
                                         users=SimpleNamespace(user_for_token=lambda token: tokens.get(token or "")))
    return app


def test_the_route_is_owner_only_and_matches_its_contract(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.api.contracts.owner_tools import CloudStepState

    monkeypatch.setattr(ledger, "today", lambda: "2026-12-09")
    switched_on(isolated_settings)
    ledger.add(isolated_settings.paths.data_dir, model=MODEL, currency="USD", input_tokens=41234, output_tokens=2890,
               cost=0.42, new_turn=True)
    app = route_app(isolated_settings, usable_backend())
    answer = TestClient(app, client=("127.0.0.1", 50000)).get("/api/system/cloud-step")
    assert answer.status_code == 200
    data = answer.json()
    CloudStepState.model_validate(data)
    assert data["usable"] and data["model"] == MODEL and data["today"]["spent"] == 0.42
    assert data["today"]["left"] == pytest.approx(1.58) and data["today"]["input_tokens"] == 41234
    lan = TestClient(app, client=("192.168.1.50", 50001))
    assert lan.get("/api/system/cloud-step").status_code == 401
    assert lan.get("/api/system/cloud-step", headers={"Authorization": "Bearer user-token"}).status_code == 403
    assert lan.get("/api/system/cloud-step", headers={"Authorization": "Bearer admin-token"}).status_code == 200


def test_the_live_monitor_shows_the_cloud_part_only_while_on(tmp_path):
    from engine.maintenance import live_monitor
    from tests.unit.maintenance.test_live_monitor import runner, services, take

    agent = SimpleNamespace(escalation_cloud="off")
    settings = SimpleNamespace(server=SimpleNamespace(max_parallel_turns=2), agent=agent, integrations={},
                               paths=SimpleNamespace(data_dir=tmp_path))
    assert take(services(settings=settings), runner())["cloud"] is None
    agent.escalation_cloud, agent.escalation_models = "on", ["qwen3:8b", MODEL]
    part = take(services(settings=settings, remote_models=usable_backend()), runner())["cloud"]
    assert part["model"] == MODEL and part["problem"] == report.NO_PRICE and part["spent"] == 0
    assert live_monitor._cloud(SimpleNamespace(settings=settings))["problem"] == report.NOT_SET_UP


def test_the_live_metrics_mark_a_call_that_left_the_computer():
    from engine.llm.speeds.inference_metrics import InferenceMetrics

    store = InferenceMetrics(clock=lambda: 100.0, wall=lambda: 1_800_000_000.0)
    for final in ({"done": True, "remote": True, "prompt_eval_count": 120, "eval_count": 7, "cloud_cost": 0.000465,
                   "cloud_currency": "USD"}, {"done": True, "prompt_eval_count": 50, "eval_count": 5}):
        call = store.begin(MODEL, "chat", True, 200000)
        call.piece()
        call.final = final
        call.end("endpoint", "ok", "")
    local, remote = store.snapshot(10)["records"]                       # newest first
    assert (remote["remote"], remote["cost"], remote["currency"]) == (True, 0.000465, "USD")
    assert (local["remote"], local["cost"], local["currency"]) == (False, None, None)


# --------------------------------------------------------------------------- #
# Never leaves this computer
# --------------------------------------------------------------------------- #

def test_the_flag_comes_from_the_settings_the_project_or_carlegid_md(services, tmp_path):
    from engine.security.privacy import never_leaves as nl

    settings = services.settings
    project = services.projects.create(None, "Clinic data")
    chat = services.conversations.create_conversation(project_id=project["id"])["id"]
    plain = services.conversations.create_conversation()["id"]
    assert not nl.flag_of(services, chat).flagged and not nl.flag_of_context(None, settings).flagged
    settings.agent.never_leaves = True
    assert nl.flag_of(services, plain) == nl.LocalOnly(nl.GLOBAL, nl.SETTING)
    assert nl.flag_of_context(None, settings).where == "agent.never_leaves"
    settings.agent.never_leaves = False
    services.projects.update(project["id"], never_leaves=True)
    assert services.projects.get(project["id"])["never_leaves"] == 1
    assert nl.flag_of(services, chat) == nl.LocalOnly(nl.PROJECT, "Clinic data")
    assert not nl.flag_of(services, plain).flagged
    services.projects.update(project["id"], never_leaves=False)
    assert not nl.flag_of(services, chat).flagged
    folder = tmp_path / "code"
    folder.mkdir()
    notes = folder / "CarlEgid.md"
    notes.write_text("# Rules\n\nnever_leaves: true (in the text, not the front matter)\n", encoding="utf-8")
    assert nl.notes_flag(folder) == "" and nl.notes_flag(None) == ""
    for front in ("never_leaves: true", "local_only: yes", "never_leaves: on"):
        notes.write_text(f"---\n{front}\n---\n# Rules\n", encoding="utf-8")
        assert nl.notes_flag(folder) == str(notes), front
    services.conversations.update_conversation(plain, code_folder=str(folder))
    found = nl.flag_of(services, plain)
    assert found.source == nl.NOTES and found.where == str(notes) and found.as_dict()["never_leaves"]
    context = SimpleNamespace(services=services, conversation_id="unknown-chat", project_root=folder)
    assert nl.flag_of_context(context).source == nl.NOTES                 # the turn's folder counts too
    notes.write_text("---\nnever_leaves: false\n---\n", encoding="utf-8")
    assert not nl.flag_of(services, plain).flagged
    broken = SimpleNamespace(settings=settings, conversations=SimpleNamespace(get_conversation=lambda cid: 1 / 0))
    assert not nl.flag_of(broken, chat).flagged                          # a broken store: this source says nothing
    assert nl._shown(nl.Path.home() / "work" / "CarlEgid.md") == "~/work/CarlEgid.md"


def test_the_project_switch_through_the_route_and_its_migration(services):
    from engine.api.routes.knowledge import projects as rp
    from engine.api.contracts.records import Project
    from engine.security.auth.access_policy import Access
    from engine.storage.main_migrations_more import project_never_leaves

    owner = services.users.register("owner_nl", "a long password 1", role="admin")
    access = Access(owner, local=True)
    created = asyncio.run(rp.create_project(rp.ProjectBody(name="Local", never_leaves=True), owner["id"], services,
                                            access))
    saved = services.projects.get(created["id"])
    assert saved["never_leaves"] == 1 and Project.model_validate(saved).never_leaves == 1
    renamed = asyncio.run(rp.update_project(created["id"], rp.ProjectBody(name="Local 2"), owner["id"], services,
                                            access))
    assert renamed["never_leaves"] == 1                                   # not sent: unchanged
    cleared = asyncio.run(rp.update_project(created["id"], rp.ProjectBody(never_leaves=False), owner["id"], services,
                                            access))
    assert cleared["never_leaves"] == 0
    with services.database.transaction() as connection:
        columns = {row[1]: row for row in connection.execute("PRAGMA table_info(projects)")}
        project_never_leaves(connection)                                  # idempotent
    assert columns["never_leaves"][2] == "INTEGER" and columns["never_leaves"][4] == "0"
    assert services.projects.create(None, "Old style")["never_leaves"] == 0


def test_the_remote_gate_refuses_a_chat_that_never_leaves(services):
    from engine.agents.loop import remote_gate
    from engine.agents.loop.remote_gate import RemoteModelRefused
    from tests.unit.llm.backends.test_anthropic_provider import FakeAnthropic, backend, collect

    server = FakeAnthropic()
    remote = backend(server)
    remote.gate = remote_gate.before_send
    services.remote_models = remote
    project = services.projects.create(None, "Private work")
    services.projects.update(project["id"], never_leaves=True)
    chat = services.conversations.create_conversation(project_id=project["id"])["id"]
    context = SimpleNamespace(services=services, restricted=False, user_id=None, conversation_id=chat)

    async def send():
        remote_gate.bind(context)
        return await collect(remote.chat_stream(MODEL, [{"role": "user", "content": "x"}]))

    with pytest.raises(RemoteModelRefused) as refused:
        asyncio.run(send())
    assert "never leaves this computer (set by Private work)" in str(refused.value)
    assert server.requests == []                                         # nothing was sent
    services.projects.update(project["id"], never_leaves=False)
    assert asyncio.run(send())[-1]["remote"] is True                     # switched off: it goes, marked remote
    services.settings.agent.never_leaves = True
    remote_gate.attach_settings(services.settings)
    try:
        with pytest.raises(RemoteModelRefused) as refused:
            asyncio.run(remote_gate.before_send("coder-x@work", "work"))  # outside a turn: the global flag holds
        assert "never leaves this computer (set by agent.never_leaves)" in str(refused.value)
    finally:
        remote_gate.attach_settings(None)


def test_an_expert_call_of_a_chat_that_never_leaves_is_not_sent(services):
    from engine.agents.strategy.expert_call import ExpertSession

    agent = services.settings.agent
    agent.expert_endpoint, agent.expert_model, agent.expert_calls_approval = "http://127.0.0.1:9999/v1", "big", "auto"
    shown, sent = [], []

    async def emit(event):
        shown.append(event)

    async def transport(endpoint, model, key, messages, timeout):
        sent.append(messages)
        return "advice"

    project = services.projects.create(None, "Kept here")
    services.projects.update(project["id"], never_leaves=True)
    chat = services.conversations.create_conversation(project_id=project["id"])["id"]
    session = ExpertSession(services, chat, "fix it", emit)
    session.transport = transport
    assert asyncio.run(session.ask("failure", "x", "the code fails")) == ""
    assert asyncio.run(session.ask("stuck", "y", "still failing")) == ""
    assert sent == [] and session.denied == 2 and session.calls == []
    statuses = [e for e in shown if e.type == "status"]
    assert len(statuses) == 1 and "never leaves this computer (set by Kept here)" in str(statuses[0].data)
    log = (services.settings.paths.data_dir / "expert_calls.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in log]
    assert [r["refused"] for r in rows] == ["never_leaves", "never_leaves"] and all(r["chars_sent"] == 0 for r in rows)
    services.projects.update(project["id"], never_leaves=False)
    session = ExpertSession(services, chat, "fix it", emit)
    session.transport = transport
    assert asyncio.run(session.ask("failure", "x", "the code fails")) == "advice" and len(sent) == 1
