"""
Typed checks of the free settings sections (engine/core/settings/integration_sections.py): a typo in every section
is reported with the nearest valid key, wrong types are named, a valid overlay loads exactly as before, a problem
never stops the engine, and no value (secret) ever appears in a warning or in the doctor.
"""

from __future__ import annotations

import copy
import dataclasses
import logging
from types import SimpleNamespace

import pytest

from engine.core.settings.config_files import DEFAULT_CONFIG_PATH, load_raw_config
from engine.core.settings.integration_sections import INTEGRATION_SECTIONS, config_problems
from engine.core.settings.loading import INTEGRATION_DEFAULTS, _build_settings, integration_options

SECRET = "ghp_" + "Zq9Xw8Vu7Ts6Rq5Po4Nm" * 2


def free(integrations=None, calendar=None, specialists=None, mcp_servers=None):
    return SimpleNamespace(integrations=integrations or {}, calendar=calendar or {},
                           agent=SimpleNamespace(specialists=specialists or {}), mcp_servers=mcp_servers or {})


def shipped() -> dict:
    return load_raw_config(DEFAULT_CONFIG_PATH)


def test_the_shipped_configuration_has_no_problem():
    assert config_problems(_build_settings(shipped())) == []


@pytest.mark.parametrize("section", sorted(INTEGRATION_SECTIONS))
def test_a_key_typo_in_every_integrations_section_names_the_nearest_key(section):
    key = dataclasses.fields(INTEGRATION_SECTIONS[section])[-1].name
    typo = key[:-1] + key[-1] * 2                                # e.g. timeout_ss
    problems = config_problems(free(integrations={section: {typo: 1}}))
    assert problems == [f"integrations.{section}.{typo}: unknown key (did you mean `{key}`?)"]


def test_typos_in_section_names_calendar_specialists_and_connectors():
    problems = config_problems(free(
        integrations={"telegarm": {}, "mcp_serv": {"tools": []}},
        calendar={"caldav_ulr": "https://example.org"},
        specialists={"coder": {"modle": "x"}, "my-custom-agent": {"effort": "deep"}},
        mcp_servers={"github": {"comand": "npx", "args": []}, "remote": {"url": "http://127.0.0.1:8000/mcp"}}))
    assert problems == [
        "integrations.telegarm: unknown section (did you mean `telegram`?)",
        "integrations.mcp_serv: unknown section (did you mean `mcp_serve`?)",
        "calendar.caldav_ulr: unknown key (did you mean `caldav_url`?)",
        "agent.specialists.coder.modle: unknown key (did you mean `model`?)",      # any agent name is accepted
        "mcp_servers.github.comand: unknown key (did you mean `command`?)",
        "mcp_servers.github: needs `command` (a program) or `url` (an http address)",
    ]


def test_wrong_types_are_named_without_the_value():
    problems = config_problems(free(
        integrations={"webhooks": {"enabled": "yes"}, "triggers": {"max_per_minute": 1.5},
                      "mcp_bridge": {"reconnect_max_s": "60", "description_chars": True},
                      "mcp_serve": {"tools": "read_file, git_diff"}, "forge": {"hosts": None}, "telegram": "on"},
        specialists={"coder": {"think": "on", "max_steps": "ten"}}))
    assert problems == [
        "integrations.webhooks.enabled: expected true / false, found text",
        "integrations.triggers.max_per_minute: expected a whole number, found a number",
        "integrations.mcp_bridge.reconnect_max_s: expected a number, found text",
        "integrations.mcp_bridge.description_chars: expected a whole number, found true / false",
        "integrations.telegram: expected a mapping of keys, found text",
        "agent.specialists.coder.max_steps: expected a whole number, found text",
    ]                                                          # a comma list for tools, an empty hosts: accepted


def test_a_valid_overlay_loads_exactly_as_before_and_warns_nothing(caplog):
    raw = shipped()
    overlay = {"webhooks": {"enabled": True, "max_attempts": 5}, "mcp_bridge": {"http_check_s": 0},
               "telegram": {"enabled": False, "max_messages_per_minute": 3}, "forge": {"gh_path": "/opt/gh"}}
    for name, values in overlay.items():
        raw["integrations"].setdefault(name, {}).update(values)
    raw["agent"]["specialists"]["coder"] = {"model": "qwen3-coder:30b", "think": True, "model_required": True}
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        settings = _build_settings(copy.deepcopy(raw))
    assert not caplog.records
    assert settings.integrations == raw["integrations"] and settings.agent.specialists == raw["agent"]["specialists"]
    for name in INTEGRATION_DEFAULTS:
        assert integration_options(settings, name) == {**INTEGRATION_DEFAULTS[name], **raw["integrations"][name]}


def test_problems_are_warnings_that_never_stop_the_engine_and_never_carry_a_secret(caplog):
    raw = shipped()
    raw["integrations"]["openai_api"]["api_key"] = 12345678901234567890           # wrong type, secret-like value
    raw["integrations"]["telegram"]["token"] = SECRET                             # unknown key holding a token
    raw["mcp_servers"] = {"github": {"command": "npx", "env": {"GITHUB_TOKEN": SECRET}, "envv": {"X": SECRET},
                                     "oauth": {"client_secret": SECRET}, "enabled": "true"}}
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        settings = _build_settings(raw)                                            # no exception
    text = caplog.text
    assert "integrations.openai_api.api_key: expected text, found a whole number" in text
    assert "integrations.telegram.token: unknown key" in text and "mcp_servers.github.envv: unknown key" in text
    assert "mcp_servers.github.enabled: expected true / false, found text" in text
    assert SECRET not in text and "12345678901234567890" not in text

    from engine.maintenance.doctor_capabilities import settings_check
    row = settings_check(SimpleNamespace(settings=settings))
    assert row["status"] == "warn"
    assert SECRET not in str(row) and "mcp_servers.github.envv: unknown key" in row["detail"]


def test_the_doctor_reports_ok_with_the_nearest_key_otherwise():
    from engine.maintenance.doctor_capabilities import settings_check

    assert settings_check(SimpleNamespace(settings=free()))["status"] == "ok"
    row = settings_check(SimpleNamespace(settings=free(integrations={"webhooks": {"enabeld": True}})))
    assert row["status"] == "warn" and row["detail"] == (
        "integrations.webhooks.enabeld: unknown key (did you mean `enabled`?)")


def test_integration_defaults_agree_with_the_typed_sections():
    for name, defaults in INTEGRATION_DEFAULTS.items():
        typed = dataclasses.asdict(INTEGRATION_SECTIONS[name]())
        assert {key: typed[key] for key in defaults} == defaults, name
