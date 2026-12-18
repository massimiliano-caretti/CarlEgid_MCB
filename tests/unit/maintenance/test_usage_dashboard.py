"""
FEAT-21, the usage dashboard (engine/maintenance/usage_stats.py): input and output tokens per model, one row per
account for the owner (a chat used with two models counted once), an estimated cost only where the owner set a
price (the first matching pattern wins, a local model without a price costs nothing known: null), and the aggregates
of a year of turns in well under a second.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from engine.maintenance.usage_stats import UsageStats, price_of
from engine.storage.database import Database

PRICES = {"claude-*": [3.0, 15.0], "*": "not a price"}


def _stats(tmp_path):
    database = Database(tmp_path / "carlegid.db")
    with database.transaction() as conn:
        conn.execute("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES "
                     "('u1', 'anna', 'Anna B.', 'x', '2026-01-01')")
    return database, UsageStats(database, tmp_path / "bench.jsonl")


def _turn(stats, chat, user, model, prompt, output):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    stats.record_turn(chat, user, model, now, 2.0, 1, 0, 0, prompt, output, False, "auto")


def test_tokens_per_model_and_user_with_prices(tmp_path):
    _, stats = _stats(tmp_path)
    _turn(stats, "c1", "u1", "claude-sonnet", 1_000_000, 100_000)
    _turn(stats, "c1", "u1", "qwen3.5:9b", 5000, 700)
    _turn(stats, "c2", None, "qwen3.5:9b", 3000, 300)
    summary = stats.summary(None, 30, all_users=True, prices=PRICES)
    models = {row["model"]: row for row in summary["per_model"]}
    assert models["claude-sonnet"]["cost"] == 4.5 and models["qwen3.5:9b"]["cost"] is None
    assert models["qwen3.5:9b"]["prompt_tokens"] == 8000 and summary["totals"]["cost"] == 4.5
    users = {row["user_id"]: row for row in summary["per_user"]}
    assert users["u1"] == {"user_id": "u1", "name": "Anna B.", "turns": 2, "chats": 1, "prompt_tokens": 1_005_000,
                           "output_tokens": 100_700, "seconds": 4.0, "cost": 4.5, "top_model": "claude-sonnet",
                           "groups": []}
    assert users[None]["cost"] is None and users[None]["turns"] == 1
    mine = stats.summary("u1", 30)
    assert mine["per_user"] == [] and mine["totals"]["cost"] is None              # no price set: no cost


def test_price_patterns():
    assert price_of("Claude-Opus", PRICES) == (3.0, 15.0)
    assert price_of("llama3", PRICES) is None and price_of("x", None) is None
    assert price_of("gpt-5", {"gpt-*": [-1, 2]}) is None                           # a negative price is ignored


def test_a_year_of_turns_is_summed_quickly(tmp_path):
    database, stats = _stats(tmp_path)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = [(f"t{i}", f"c{i % 900}", f"u{i % 7}", f"model-{i % 5}", now, 3.0, 2, 1, 0, 500, 200, 0, "auto")
            for i in range(50_000)]
    with database.transaction() as conn:
        conn.executemany("INSERT INTO turn_stats (id, conversation_id, user_id, model, started_at, seconds, steps, "
                         "tool_calls, tool_errors, prompt_tokens, output_tokens, coding, effort) VALUES "
                         "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    started = time.process_time()              # CPU time: a loaded machine (parallel shards) never fails it
    summary = stats.summary(None, 365, all_users=True, prices={"model-1": [1, 2]})
    elapsed = time.process_time() - started
    assert summary["totals"]["turns"] == 50_000 and len(summary["per_user"]) == 7 and elapsed < 1.0, elapsed


def test_the_route_gives_accounts_and_prices_to_the_owner_only(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        services.settings.integrations["usage_prices"] = {"models": {"claude-*": [3, 15]}}
        _turn(services.usage, "c1", None, "claude-sonnet", 1_000_000, 0)
        stats = client.get("/api/stats?days=7&scope=all").json()
        assert stats["totals"]["cost"] == 3.0 and stats["per_user"][0]["cost"] == 3.0
        assert client.get("/api/stats?days=7").json()["per_user"] == []
        network = TestClient(client.app, client=("192.168.1.30", 50000))
        client.post("/api/auth/register", json={"username": "admin1", "password": "password123-test-passphrase"})  # the first: admin
        response = client.post("/api/auth/register", json={"username": "member1", "password": "password123-test-passphrase"})
        assert response.status_code == 200, response.text
        headers = {"Authorization": f"Bearer {response.json()['token']}"}
        other = network.get("/api/stats?scope=all", headers=headers).json()
        assert other["per_user"] == [] and other["totals"]["turns"] == 0 and other["benchmark"] == []


def test_the_csv_is_quoted_like_rfc_4180(tmp_path):
    import json
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    if shutil.which("node") is None:
        pytest.skip("Node.js is not installed")
    script = tmp_path / "check.mjs"
    script.write_text('globalThis.window = globalThis; globalThis.document = { documentElement: {} };\n'
                      'const { csvText } = await import(process.argv[2]);\n'
                      'process.stdout.write(JSON.stringify(csvText(["a", "b"], [["x,y", \'say "hi"\'], ["2", null]])));\n')
    module = Path(__file__).resolve().parents[3] / "interface" / "js" / "components" / "stats_panel.js"
    done = subprocess.run(["node", str(script), module.as_uri()], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == 'a,b\r\n"x,y","say ""hi"""\r\n2,\r\n'


def test_the_sub_agents_telemetry_per_agent(tmp_path):
    """MCP plan block D: every delegated run's row (record_agent_run), one summary row per agent, per account."""
    from pathlib import Path
    from types import SimpleNamespace

    _, stats = _stats(tmp_path)

    def run(agent, status, complete, seconds, user="u1", accepted=None):
        outcome = SimpleNamespace(agent=agent, kind="custom", model="m", status=status, complete=complete,
                                  accepted=accepted, steps=4, seconds=seconds, tool_calls=5, failed_calls=1,
                                  files=[Path("a.py")])
        stats.record_agent_run(user, outcome, prompt_tokens=100, output_tokens=20)

    run("reviewer", "FINISHED", True, 10)
    run("reviewer", "PARTIAL", False, 30, accepted=False)
    run("researcher", "FINISHED", True, 5, user="u2")
    mine = {row["agent"]: row for row in stats.summary("u1")["per_agent"]}
    assert set(mine) == {"reviewer"}
    reviewer = mine["reviewer"]
    assert (reviewer["runs"], reviewer["complete"], reviewer["complete_percent"], reviewer["rejected"]) == (2, 1, 50.0, 1)
    assert (reviewer["avg_seconds"], reviewer["avg_steps"], reviewer["failed_calls"], reviewer["tool_calls"]) == (20.0, 4.0, 2, 10)
    assert reviewer["prompt_tokens"] == 200 and reviewer["output_tokens"] == 40
    everyone = stats.summary(None, all_users=True)["per_agent"]
    assert [row["agent"] for row in everyone] == ["reviewer", "researcher"]


def test_usage_per_group_and_the_group_filter(tmp_path):
    """FEAT-21 by group: one row per group (a member of two groups counts in both, marked), the groups of each
    account, a group filter that keeps that group's members in every figure, a group with no turns kept."""
    database, stats = _stats(tmp_path)
    with database.transaction() as conn:
        conn.executemany("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES "
                         "(?, ?, ?, 'x', '2026-01-01')", [("u2", "acct2", "Account 2"), ("u3", "acct3", "Account 3")])
        conn.executemany("INSERT INTO user_groups (id, name, created_at) VALUES (?, ?, '2026-01-01')",
                         [("g1", "lab"), ("g2", "office"), ("g3", "empty")])
        conn.executemany("INSERT INTO user_group_members (group_id, user_id) VALUES (?, ?)",
                         [("g1", "u1"), ("g1", "u2"), ("g2", "u2"), ("g2", "u3")])
    _turn(stats, "c1", "u1", "claude-sonnet", 1_000_000, 0)          # 3.0 USD
    _turn(stats, "c2", "u2", "qwen3.5:9b", 100, 10)
    _turn(stats, "c2", "u2", "claude-sonnet", 0, 100_000)            # 1.5 USD, same chat
    _turn(stats, "c3", "u3", "qwen3.5:9b", 50, 5)
    _turn(stats, "c4", None, "qwen3.5:9b", 7, 1)                    # this computer: in no group
    summary = stats.summary(None, 30, all_users=True, prices=PRICES)
    assert [group["name"] for group in summary["groups"]] == ["empty", "lab", "office"]
    groups = {row["name"]: row for row in summary["per_group"]}
    assert groups["lab"] == {"group_id": "g1", "name": "lab", "members": 2, "shared_members": 1, "active_accounts": 2,
                             "chats": 2, "turns": 3, "prompt_tokens": 1_000_100, "output_tokens": 100_010,
                             "seconds": 6.0, "cost": 4.5}
    assert groups["office"]["turns"] == 3 and groups["office"]["chats"] == 2 and groups["office"]["cost"] == 1.5
    assert groups["office"]["shared_members"] == 1 and groups["office"]["prompt_tokens"] == 150
    assert groups["empty"]["members"] == 0 and groups["empty"]["turns"] == 0 and groups["empty"]["cost"] is None
    users = {row["user_id"]: row for row in summary["per_user"]}
    assert users["u2"]["groups"] == ["lab", "office"] and users["u1"]["groups"] == ["lab"] and users[None]["groups"] == []
    assert summary["totals"]["turns"] == 5 and summary["group"] is None

    office = stats.summary(None, 30, all_users=True, prices=PRICES, group_id="g2")
    assert office["group"] == "g2" and office["totals"]["turns"] == 3 and office["totals"]["cost"] == 1.5
    assert {row["user_id"] for row in office["per_user"]} == {"u2", "u3"}
    assert [row["name"] for row in office["per_group"]] == ["office"] and len(office["groups"]) == 3
    assert sum(day["turns"] for day in office["per_day"]) == 3
    assert stats.summary(None, 30, all_users=True, group_id="nope")["totals"]["turns"] == 0
    mine = stats.summary("u1", 30, group_id="g2")                     # not the owner's view: the filter is ignored
    assert mine["group"] is None and mine["totals"]["turns"] == 1 and mine["per_group"] == [] and mine["groups"] == []


def test_the_route_filters_by_group_for_the_owner_only(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        with services.database.transaction() as conn:
            conn.execute("INSERT INTO user_groups (id, name, created_at) VALUES ('g1', 'lab', '2026-01-01')")
        _turn(services.usage, "c1", None, "qwen3.5:9b", 10, 1)
        everything = client.get("/api/stats?days=7&scope=all").json()
        assert everything["groups"] == [{"id": "g1", "name": "lab"}] and everything["per_group"][0]["members"] == 0
        lab = client.get("/api/stats?days=7&scope=all&group=g1").json()
        assert lab["group"] == "g1" and lab["totals"]["turns"] == 0 and everything["totals"]["turns"] == 1
        assert client.get("/api/stats?days=7&group=g1").json()["group"] is None


def test_the_prices_are_checked():
    from engine.maintenance.usage_stats import checked_prices, valid_prices

    assert checked_prices({" claude-* ": [3, 15], "gpt-5*": [1.25, 10.0]}) == {"claude-*": [3.0, 15.0],
                                                                              "gpt-5*": [1.25, 10.0]}
    for wrong in ({"": [1, 2]}, {"x" * 121: [1, 2]}, {"a\nb": [1, 2]}, {"m": [1]}, {"m": [-1, 2]}, {"m": [1, 1e6]},
                  {"m": [True, 2]}, {"m": "3,15"}, {f"m{i}": [1, 1] for i in range(101)}):
        try:
            checked_prices(wrong)
        except ValueError:
            continue
        raise AssertionError(wrong)
    assert valid_prices({"claude-*": [3, 15], "*": "not a price", "x": [1, -2]}) == {"claude-*": [3.0, 15.0]}
    assert valid_prices(None) == {} and valid_prices(["a"]) == {}


def test_the_owner_sets_the_prices_and_the_figures_follow(isolated_settings):
    """PUT /api/stats/prices: saved into settings.local.yaml (the old file backed up, its other lines kept), the next
    statistics priced with them at once; a wrong entry refused with nothing written; another account refused."""
    import yaml
    from fastapi.testclient import TestClient

    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.main import create_app

    local = local_config_path(config_file())
    assert str(local).startswith(str(isolated_settings.paths.data_dir.parent))     # the test's own folder only
    local.write_text("# notes\nserver:\n  lan_access: false  # kept\n", encoding="utf-8")
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        _turn(services.usage, "c1", None, "claude-sonnet", 1_000_000, 100_000)
        assert client.get("/api/stats/prices").json() == {"models": {}}
        assert client.get("/api/stats?days=7&scope=all").json()["totals"]["cost"] is None
        saved = client.put("/api/stats/prices", json={"models": {"claude-*": [3, 15]}})
        assert saved.status_code == 200 and saved.json() == {"models": {"claude-*": [3.0, 15.0]}}
        assert client.get("/api/stats?days=7&scope=all").json()["totals"]["cost"] == 4.5
        assert client.get("/api/stats/prices").json() == {"models": {"claude-*": [3.0, 15.0]}}
        text = local.read_text(encoding="utf-8")
        assert text.startswith("# notes\nserver:\n  lan_access: false  # kept\n")
        assert yaml.safe_load(text)["integrations"]["usage_prices"]["models"] == {"claude-*": [3.0, 15.0]}
        assert list((services.settings.paths.data_dir / "settings_backups").glob("settings.local.yaml.*usage-prices"))

        refused = client.put("/api/stats/prices", json={"models": {"claude-*": [3, -1]}})
        assert refused.status_code == 400 and "claude-*" in refused.json()["detail"]
        assert local.read_text(encoding="utf-8") == text
        assert client.put("/api/stats/prices", json={"models": {}}).json() == {"models": {}}
        assert client.get("/api/stats?days=7&scope=all").json()["totals"]["cost"] is None

        client.post("/api/auth/register", json={"username": "admin1", "password": "password123-test-passphrase"})  # the first: admin
        response = client.post("/api/auth/register", json={"username": "member1", "password": "password123-test-passphrase"})
        network = TestClient(client.app, client=("192.168.1.30", 50000))
        headers = {"Authorization": f"Bearer {response.json()['token']}"}
        assert network.get("/api/stats/prices", headers=headers).status_code == 403
        assert network.put("/api/stats/prices", json={"models": {"x": [1, 1]}}, headers=headers).status_code == 403
