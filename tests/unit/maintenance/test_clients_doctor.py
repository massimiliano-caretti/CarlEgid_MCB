"""
I15: deterministic health checks (engine/maintenance/doctor.py), the owner's operations view, the support bundle with
the secrets redacted, the owner-only routes (engine/api/routes/system/health.py) and `carlegid doctor` in the CLI.
Ollama, nvidia-smi and the interface port are replaced: nothing outside the test is contacted.
"""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import doctor as cli_doctor  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402
from tests.support.network_guard import refused_url

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
OWNER_ONLY = "reserved for the owner"


@pytest.fixture()
def offline(monkeypatch):
    """Ollama answers with two models, an 8 GB GPU, the interface port closed, the tuning check unknown."""
    from engine.llm.residency import memory_planner, ollama_tuning
    from engine.llm.residency.gpu_memory import GpuMemory
    from engine.maintenance import doctor, doctor_blockers

    async def version(base_url):
        return "0.12.0"

    async def gpu():
        return GpuMemory(8192, 1024, 7168, True)

    async def tuning(*args, **kwargs):
        return {"status": "unknown", "message": "cannot be detected yet", "command": "x"}

    monkeypatch.setattr(doctor, "ollama_version", version)
    monkeypatch.setattr(memory_planner.planner, "query_gpu_memory", gpu)
    monkeypatch.setattr(ollama_tuning, "check", tuning)
    monkeypatch.setattr(doctor, "port_open", lambda host, port, timeout=0.5: False)
    monkeypatch.setattr(doctor_blockers, "gpu_programs", _no_programs)      # nvidia-smi's compute apps
    return doctor


async def _no_programs():
    return []


def _models(*names):
    async def listed():
        return [{"name": name} for name in names]
    return listed


def test_checks_are_deterministic_and_name_missing_models(isolated_settings, offline, monkeypatch, tmp_path):
    from engine.main import create_app

    project = tmp_path / "proj"
    project.mkdir()
    (project / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n[tool.pytest.ini_options]\n")
    (project / "test_a.py").write_text("def test_a():\n    assert True\n")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    with TestClient(create_app(), client=LOCAL) as local:
        services = local.app.state.services
        services.ollama.list_models = _models("qwen3.5:4b", "bge-m3:latest")
        services.settings.router.agent_model = "qwen3-coder:30b"
        report = local.get("/api/system/doctor", params={"project": str(project)}).json()
    checks = {row["id"]: row for row in report["checks"]}
    assert report["llm_used"] is False
    assert checks["engine"]["status"] == "ok"
    assert checks["ollama"]["status"] == "ok" and "0.12.0" in checks["ollama"]["detail"]
    assert checks["models"]["status"] == "warn" and "qwen3-coder:30b (agent)" in checks["models"]["detail"]
    assert checks["models"]["hint"] == "ollama pull qwen3-coder:30b"
    assert checks["models"]["detail_key"].startswith("{count} installed")         # translatable in the interface
    assert checks["gpu"]["status"] == "ok" and "8192 MB" in checks["gpu"]["detail"]
    assert checks["port_interface"]["status"] == "warn"
    assert checks["disk"]["status"] in ("ok", "warn", "fail")
    assert checks["sandbox"]["status"] in ("ok", "warn")
    assert checks["project_tests"]["status"] == "ok"
    assert "ruff" in checks["project_linters"]["detail"]
    assert checks["project_git"]["status"] == "ok" and "changed files" in checks["project_git"]["detail"]
    assert checks["mcp"]["status"] == "info"
    # Model precision (engine/llm/residency/precision.py) and the domain agents' optional backends (audit 2026-10-14)
    assert checks["precision"]["status"] in ("ok", "warn") and "suggest" in checks["precision"]["detail"]
    assert checks["agent_backends"]["status"] in ("ok", "info", "warn")
    assert "domain agents" in checks["agent_backends"]["detail"]
    assert report["status"] == "warn" and report["counts"]["fail"] == 0


def test_ollama_down_is_a_failure(isolated_settings, offline, monkeypatch):
    from engine.main import create_app

    async def down(base_url):
        return None
    monkeypatch.setattr(offline, "ollama_version", down)
    with TestClient(create_app(), client=LOCAL) as local:
        report = local.get("/api/system/doctor").json()
    checks = {row["id"]: row for row in report["checks"]}
    assert checks["ollama"]["status"] == "fail" and checks["ollama"]["hint"] == "ollama serve"
    assert "models" not in checks and "ollama_tuning" not in checks
    assert report["status"] == "fail"


def test_no_model_installed_points_to_the_model_guide(isolated_settings, offline):
    from engine.main import create_app

    with TestClient(create_app(), client=LOCAL) as local:
        local.app.state.services.ollama.list_models = _models()
        report = local.get("/api/system/doctor").json()
    models = next(row for row in report["checks"] if row["id"] == "models")
    assert models["status"] == "fail" and "model guide" in models["detail"]


def test_routes_are_owner_only(isolated_settings, offline):
    from engine.main import create_app

    isolated_settings.server.lan_access = True
    app = create_app()
    with TestClient(app, client=LOCAL):
        lan = TestClient(app, client=LAN)
        token = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123-test-passphrase"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        for method, path in (("get", "/api/system/doctor"), ("post", "/api/system/doctor"), ("get", "/api/system/doctor/bundle"),
                             ("get", "/api/system/operations"), ("get", "/api/system/model-catalogue"),
                             ("get", "/api/system/client-configs?reveal=true"), ("post", "/api/system/client-configs/test"),
                             ("get", "/api/system/agent-capabilities?cached_only=true")):
            response = getattr(lan, method)(path, headers=headers, **({"json": {}} if method == "post" else {}))
            assert response.status_code == 403, path
            assert OWNER_ONLY in response.json()["detail"], path
        assert lan.get("/api/config", headers=headers).json()["first_run_wizard"] is False    # the guide is the owner's
    with TestClient(app, client=LOCAL) as local:
        owner = local.get("/api/system/agent-capabilities", params={"agent": "academic", "cached_only": True}).json()
        assert [row["agent"] for row in owner["agents"]] == ["academic"] and owner["agents"][0]["requirements"]
        assert local.get("/api/system/agent-capabilities", params={"agent": "nobody"}).status_code == 404


def test_operations_view_lists_users_turns_jobs_automations_and_errors(isolated_settings, offline):
    from engine.main import create_app

    log_dir = isolated_settings.paths.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "engine.log").write_text(
        "10:00:00 | INFO    | carlegid | started\n"
        "10:00:01 | ERROR   | carlegid.x | call failed with token ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"
        "10:00:02 | WARNING | carlegid.y | slow\n")
    with TestClient(create_app(), client=LOCAL) as local:
        services = local.app.state.services
        services.users.register("alice", "password123-test-passphrase")
        services.scheduler.tasks.create(None, "Morning news", "agent_task", "Summarise the news", "daily", {"time": "08:00"})
        view = local.get("/api/system/operations").json()
    assert [u["username"] for u in view["users"]] == ["alice"] and "password_hash" not in json.dumps(view["users"])
    assert view["turns"]["running"] == 0 and view["turns"]["queued"] == 0
    assert view["automations"][0]["title"] == "Morning news"
    assert view["gpu"]["total_mb"] == 8192
    assert len(view["recent_errors"]) == 2 and "ghp_abcdefghij" not in view["recent_errors"][0]
    assert view["backups"]["count"] == len(view["backups"]["latest"]) and "encryption" in view["backups"]


def test_support_bundle_redacts_secrets(isolated_settings, offline):
    from engine.main import create_app

    with TestClient(create_app(), client=LOCAL) as local:
        services = local.app.state.services
        services.settings.integrations.setdefault("openai_api", {})["api_key"] = "sk-verysecretkey-1234567890"
        services.users.register("bob", "password123-test-passphrase")
        response = local.get("/api/system/doctor/bundle")
    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith('attachment; filename="carlegid-support-')
    bundle = response.json()
    text = json.dumps(bundle)
    assert "sk-verysecretkey" not in text
    assert bundle["settings"]["integrations"]["openai_api"]["api_key"] == "[redacted]"
    assert isinstance(bundle["settings"]["agent"]["max_steps"], int)          # numbers under *token*/*key* names stay
    assert "bob" not in text                                                  # no user names in a bundle
    assert bundle["doctor"]["checks"] and bundle["operations"]["turns"]["running"] == 0


def test_bundle_carries_the_common_blockers_without_the_refused_arguments(isolated_settings, offline):
    from engine.main import create_app

    with TestClient(create_app(), client=LOCAL) as local:
        services = local.app.state.services
        services.audit.record("run_command", {"command": "curl -H 'Authorization: Bearer ghp_abcdefghijklmnopqrstuvwxyz0123456789'"},
                              "denied", "refused", None, None, decided_by="user")
        bundle = local.get("/api/system/doctor/bundle").json()
    rows = {row["id"]: row for row in bundle["doctor"]["checks"] if row["group"] == "blockers"}
    assert {"gpu_busy", "permission_denials", "update_blocked", "update_signature"} <= set(rows)
    assert rows["permission_denials"]["status"] == "warn" and "run_command 1" in rows["permission_denials"]["detail"]
    assert rows["update_signature"]["status"] in ("info", "ok")                  # the note never warns by itself
    assert "ghp_abcdefghij" not in json.dumps(bundle)


def test_redact_keeps_numbers_and_empty_values():
    from engine.maintenance.doctor import REDACTED, redact

    data = {"api_key": "abc", "max_tokens": 4096, "token_env_var": "", "nested": {"password": "x", "auth": True},
            "items": [{"secret": "s"}], "name": "ok"}
    assert redact(data) == {"api_key": REDACTED, "max_tokens": 4096, "token_env_var": "",
                            "nested": {"password": REDACTED, "auth": True}, "items": [{"secret": REDACTED}], "name": "ok"}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

class FakeClient:
    base_url = refused_url()

    def __init__(self, report=None, error: EngineError | None = None, bundle=None):
        self.report, self.error, self.bundle, self.paths = report, error, bundle, []

    def get(self, path):
        self.paths.append(path)
        if self.error:
            raise self.error
        return self.bundle if path.startswith("/api/system/doctor/bundle") else self.report

    def post(self, path, body=None):
        self.paths.append(("POST", path, body))
        if self.error:
            raise self.error
        return self.report


def _args(**values):
    return Namespace(**{"project_path": None, "mcp": False, "json": False, "bundle": None, "lang": None, **values})


def test_cli_doctor_prints_checks_and_exit_code(tmp_path):
    report = {"checks": [{"id": "engine", "group": "system", "status": "ok", "title": "Engine", "detail": "Running"},
                         {"id": "models", "group": "system", "status": "warn", "title": "Models",
                          "detail": "missing x", "hint": "ollama pull x"}],
              "status": "warn", "counts": {"ok": 1, "warn": 1, "fail": 0, "info": 0}}
    out, err = io.StringIO(), io.StringIO()
    client = FakeClient(report, bundle={"carlegid": "support bundle", "secrets_masked": 2})
    bundle_file = tmp_path / "bundle.json"
    code = cli_doctor.cmd_doctor(client, _args(project_path="/p", mcp=True, bundle=str(bundle_file)), out, err, False)
    assert code == 0
    assert "✔ Engine: Running" in out.getvalue() and "! Models: missing x" in out.getvalue()
    assert "→ ollama pull x" in out.getvalue() and "no model was used" in out.getvalue()
    assert client.paths[0] == ("POST", "/api/system/doctor", {"project": "/p", "mcp": True})     # starts programs: POST
    assert json.loads(bundle_file.read_text())["secrets_masked"] == 2
    failing = {**report, "status": "fail", "checks": [{**report["checks"][0], "status": "fail"}]}
    assert cli_doctor.cmd_doctor(FakeClient(failing), _args(json=True), io.StringIO(), io.StringIO(), False) == 1


def test_cli_doctor_runs_local_checks_when_the_engine_is_down(monkeypatch):
    monkeypatch.setattr(cli_doctor.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("refused")))
    out, err = io.StringIO(), io.StringIO()
    client = FakeClient(error=EngineError(0, "CarlEgid engine not reachable"))
    assert cli_doctor.cmd_doctor(client, _args(), out, err, False) == 1
    text = out.getvalue()
    assert "✖ Engine: CarlEgid engine not reachable" in text and "carlegid start" in text
    assert "✖ Ollama" in text and "Disk space" in text


def test_cli_doctor_refused_for_a_network_user():
    err = io.StringIO()
    client = FakeClient(error=EngineError(403, "This feature is reserved for the owner of CarlEgid"))
    assert cli_doctor.cmd_doctor(client, _args(), io.StringIO(), err, False) == 1
    assert "CARLEGID_TOKEN" in err.getvalue()


def test_cli_parser_has_doctor_and_acp():
    from carlegid_cli import app

    parser = app.build_parser()
    args = parser.parse_args(["doctor", "--project", "/x", "--mcp", "--json"])
    assert (args.command, args.project_path, args.mcp, args.json) == ("doctor", "/x", True, True)
    assert parser.parse_args(["acp", "--engine", "http://h:1"]).engine == "http://h:1"


def test_cli_doctor_end_to_end_against_an_unreachable_engine(monkeypatch):
    from carlegid_cli import app

    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli_doctor.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("refused")))
    code = app.main(["doctor", "--engine", refused_url(), "--json"], stdout=out, stderr=err)
    assert code == 1
    report = json.loads(out.getvalue())
    assert report["engine"] is False and report["checks"][0]["id"] == "engine"


def test_mcp_checks_report_each_connector(isolated_settings, offline, monkeypatch):
    from engine.app.container import build_services

    services = build_services(isolated_settings)
    try:
        services.mcp_config.add("files", {"command": "true", "args": []})

        class Bridge:
            def describe(self):
                return [{"name": "files", "status": "error", "error": "exited", "tools": []}]
        services.mcp = Bridge()
        rows = asyncio.run(offline.mcp_checks(services))
        assert rows[0]["id"] == "mcp_files" and rows[0]["status"] == "warn" and "exited" in rows[0]["detail"]

        seen = {}

        async def diagnose(name, config, options=None):
            seen.update(options or {})
            return {"ok": True, "server": {"protocol": "2026-07-28"}}
        import engine.integrations.mcp_bridge as bridge
        monkeypatch.setattr(bridge, "diagnose_server", diagnose)
        rows = asyncio.run(offline.mcp_checks(services, diagnose=True))
        assert rows[0]["status"] == "ok" and "2026-07-28" in rows[0]["detail"]
        # the test start opens the handshake as the running connection does (integrations.mcp_bridge)
        assert seen["discover_probe"] is True and seen["http_check_s"] == 30
    finally:
        services.database.close()
