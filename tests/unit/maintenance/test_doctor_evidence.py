"""
F163 / E006: every health check says how far its evidence goes (engine/maintenance/doctor_evidence.py): off,
configured, executed, checked, verified, not checked; the report counts the levels and carries their legend.
"""

from __future__ import annotations

from pathlib import Path

from engine.api.contracts.system import DoctorReport
from engine.core.i18n import msg
from engine.maintenance import doctor_evidence as evidence
from engine.maintenance.doctor import FAIL, INFO, OK, WARN, check, summary_of

DOCTOR_SOURCES = "\n".join(path.read_text(encoding="utf-8") for path in
                           (Path(evidence.__file__).parent).glob("doctor*.py") if path.name != "doctor_evidence.py")


def test_a_live_answer_is_verified_and_its_silence_too():
    assert evidence.level_of(check("ollama", "system", OK, msg("Ollama"), msg("Running at {url} (version {version})",
                                                                              url="u", version="1"))) == "verified"
    assert evidence.level_of(check("ollama", "system", FAIL, msg("Ollama"),
                                   msg("Ollama does not answer at {url}", url="u"))) == "verified"
    assert evidence.level_of(check("remote_model_cloud", "system", WARN, "Remote", "refused")) == "verified"


def test_what_was_read_against_a_threshold_is_checked():
    row = check("disk", "system", OK, msg("Disk space"),
                msg("{free} GB free of {total} GB ({percent}%) where the data is kept", free=1, total=2, percent=50))
    assert evidence.level_of(row) == "checked"


def test_a_switch_off_and_a_check_that_could_not_run():
    assert evidence.level_of(check("telemetry", "system", INFO, "Telemetry", msg("Off"))) == "off"
    assert evidence.level_of(check("lsp", "coding", INFO, "LSP", msg("Turned off (agent.lsp_enabled)"))) == "off"
    assert evidence.level_of(check("sandbox", "system", WARN, "Sandbox",
                                   msg("The sandbox is turned off (agent.sandbox: off)"))) == "off"
    assert evidence.level_of(check("ollama_tuning", "system", INFO, "Tuning",
                                   msg("Not checked: {error}", error="x"))) == "not_checked"
    assert evidence.level_of(check("light_lane", "system", INFO, "Lane", "Not estimated: boom")) == "not_checked"


def test_a_connector_test_started_running_or_only_set_up():
    started = check("mcp_git", "connectors", OK, "MCP", msg("Test start: {result}", result="ok"))
    running = check("mcp_git", "connectors", OK, "MCP", msg("{status}, {tools} tools", status="connected", tools=3))
    idle = check("mcp_git", "connectors", WARN, "MCP", msg("{status}, {tools} tools", status="not started", tools=0))
    assert [evidence.level_of(row) for row in (started, running, idle)] == ["verified", "executed", "configured"]
    channel = check("channel_slack", "connectors", OK, "Chat", msg("{status}: {error}", status="Slack", error="on"))
    assert evidence.level_of(channel) == "executed"


def test_a_check_may_state_its_own_level():
    row = {**check("x", "system", OK, "X", "y"), "level": "configured"}
    assert evidence.level_of(row) == "configured"
    assert evidence.level_of({**row, "level": "nonsense"}) == "checked"


def test_the_report_counts_the_levels_and_carries_the_legend():
    checks = [check("engine", "system", OK, "Engine", "pid"), check("disk", "system", OK, "Disk", "free"),
              check("telemetry", "system", INFO, "Telemetry", msg("Off")), check("ram", "system", WARN, "RAM", "low")]
    summary = summary_of(checks)
    assert [row["level"] for row in checks] == ["verified", "checked", "off", "checked"]
    assert summary["levels"] == {"off": 1, "checked": 2, "verified": 1}
    assert list(summary["levels"]) == ["off", "checked", "verified"]                  # in LEVELS order
    legend = {row["level"]: row for row in summary["evidence_levels"]}
    assert set(legend) == set(evidence.LEVELS)
    assert legend["verified"]["label_key"] == "Verified" and legend["verified"]["meaning_key"]
    report = DoctorReport.model_validate({"checks": checks, **summary})
    assert report.checks[0].level == "verified" and report.levels == summary["levels"]
    assert report.evidence_levels[0].level == "off"


def test_the_tables_name_messages_the_checks_still_send():
    """A message renamed in a check would silently fall back to "checked": the tables follow the checks."""
    for key in (*evidence.NOT_CHECKED_PREFIXES, *evidence.OFF_KEYS, *evidence.OFF_PREFIXES, *evidence.MCP_TEST_START):
        assert key in DOCTOR_SOURCES, key
    for check_id in evidence.VERIFIED_IDS:
        assert f'"{check_id}"' in DOCTOR_SOURCES, check_id
