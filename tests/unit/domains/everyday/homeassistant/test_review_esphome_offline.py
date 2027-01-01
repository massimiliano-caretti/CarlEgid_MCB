"""
ESPHome configurations stay offline (engine/domains/everyday/homeassistant/esphome.py, ha_esphome_check):

  - the remote sources a configuration names are found: external_components from git / GitHub, packages by URL or
    shorthand, fonts from Google Fonts, images from URLs or icon sets, micro wake word models by name or URL, also
    inside the local files it !includes (never secrets.yaml); ESPHome's own tags (!lambda, !secret, !extend) load;
  - a local-only configuration is validated with the network closed (proxies to nowhere, git local only);
  - a configuration with remote sources asks the user through online.py: without the OK the program never runs and
    the refusal names what would be fetched; with the OK it runs with the normal environment.
"""

from __future__ import annotations

import asyncio
import stat

from tests.unit.domains.everyday.homeassistant.test_homeassistant_agent import _context

REMOTE = """
esphome:
  name: hall
  on_boot:
    then:
      - lambda: !lambda 'ESP_LOGI("x", "boot");'
esp32:
  board: esp32dev
wifi:
  password: !secret wifi_password
external_components:
  - source: github://esphome/esphome@dev
    components: [ld2410]
  - source:
      type: git
      url: https://github.com/someone/components
  - source:
      type: local
      path: my_components
packages:
  remote: github://esphome/firmware/voice-assistant/esp32-s3-box.yaml@main
  by_url:
    url: https://github.com/esphome/non-existant-repo
    files: [common.yaml]
  local: !include common/local_package.yaml
font:
  - file: "gfonts://Roboto@700"
    id: roboto
  - file: fonts/local.ttf
    id: local
image:
  - file: mdi:home
    id: icon
  - file:
      type: web
      url: https://example.com/logo.png
    id: logo
  - file: images/local.png
    id: local_image
micro_wake_word:
  models:
    - model: okay_nabu
    - model: models/mine.json
"""

INCLUDED = """
external_components:
  - source: https://github.com/included/components.git
"""

LOCAL = """
esphome:
  name: kitchen
esp8266:
  board: d1_mini
wifi:
  ssid: !secret ssid
external_components:
  - source:
      type: local
      path: components
packages:
  base: !include base.yaml
font:
  - file: fonts/local.ttf
    id: f
sensor:
  - platform: template
    lambda: !lambda 'return 1.0;'
"""


def _write_remote(tmp_path):
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "local_package.yaml").write_text(INCLUDED, encoding="utf-8")
    node = tmp_path / "hall.yaml"
    node.write_text(REMOTE, encoding="utf-8")
    return node


def _write_local(tmp_path):
    (tmp_path / "base.yaml").write_text("logger:\n  level: INFO\n", encoding="utf-8")
    (tmp_path / "secrets.yaml").write_text("external_components:\n  - source: github://never/read\n",
                                           encoding="utf-8")
    node = tmp_path / "kitchen.yaml"
    node.write_text(LOCAL, encoding="utf-8")
    return node


def test_remote_sources_found_and_local_ones_not(tmp_path):
    from engine.domains.everyday.homeassistant.esphome import remote_sources

    found = "\n".join(remote_sources(_write_remote(tmp_path)))
    for expected in ("github://esphome/esphome@dev (git clone)", "https://github.com/someone/components (git clone)",
                     "packages.remote: github://esphome/firmware/voice-assistant/esp32-s3-box.yaml@main",
                     "https://github.com/esphome/non-existant-repo files common.yaml (git clone)",
                     "gfonts://Roboto@700 (Google Fonts)", "mdi:home (icon set download)",
                     "web https://example.com/logo.png (download)", "okay_nabu (model fetched by name",
                     "local_package.yaml (packages.local) external_components[0]: "
                     "https://github.com/included/components.git (git clone)"):
        assert expected in found, (expected, found)
    for local in ("my_components", "fonts/local.ttf", "images/local.png", "models/mine.json"):
        assert local not in found
    # local sources only, secrets.yaml never read even when it holds a remote-looking value
    assert remote_sources(_write_local(tmp_path)) == []


def _fake_program(tmp_path, monkeypatch):
    from engine.domains.framework import dependencies

    marker = tmp_path / "ran.txt"
    program = tmp_path / "esphome"
    program.write_text(f"#!/bin/sh\necho \"proxy=$HTTPS_PROXY git=$GIT_ALLOW_PROTOCOL\" > '{marker}'\n"
                       "echo 'INFO Configuration is valid!'\n", encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IEXEC)
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: str(program))
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL", raising=False)
    return marker


def _check(services, context, events, node, decision=None):
    from engine.domains.everyday.homeassistant.tools import HAESPHomeCheckTool

    async def scenario():
        job = asyncio.create_task(HAESPHomeCheckTool().run({"path": str(node)}, context))
        while not job.done():
            await asyncio.sleep(0.01)
            for event in events:
                if event.type == "permission_request" and not event.data.get("_answered"):
                    event.data["_answered"] = True
                    assert decision is not None, "unexpected dialog"
                    services.permissions.resolve(event.data["request_id"], decision)
        return await job
    return asyncio.run(scenario())


def test_local_configuration_validated_with_the_network_closed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.homeassistant.esphome import DEAD_PROXY

    marker = _fake_program(tmp_path, monkeypatch)
    context, events = _context(services)
    result = _check(services, context, events, _write_local(tmp_path))
    assert result.ok and "VALID" in result.output
    assert marker.read_text(encoding="utf-8").strip() == f"proxy={DEAD_PROXY} git=file"
    assert not [e for e in events if e.type == "permission_request"]                  # nothing to ask
    dependencies.clear_cache()


def test_remote_configuration_refused_without_consent(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies

    marker = _fake_program(tmp_path, monkeypatch)
    node = _write_remote(tmp_path)
    # nobody can answer (automation, channel): refused without a dialog, the program never runs
    context, events = _context(services, interactive=False)
    result = _check(services, context, events, node)
    assert not result.ok and not marker.exists()
    assert "Nothing was fetched" in result.output and "github://esphome/esphome@dev" in result.output
    assert "gfonts://Roboto@700" in result.output and "type: local" in result.output
    # the user says no in the dialog: refused too
    context, events = _context(services)
    result = _check(services, context, events, node, decision="deny")
    assert not result.ok and not marker.exists() and "did not allow ESPHome remote sources" in result.output
    dialog = [e for e in events if e.type == "permission_request"]
    assert len(dialog) == 1 and dialog[0].data["tool"] == "online:esphome_sources"
    assert "github://esphome/esphome@dev" in dialog[0].data["arguments"]["purpose"]
    dependencies.clear_cache()


def test_remote_configuration_runs_online_with_consent(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies

    marker = _fake_program(tmp_path, monkeypatch)
    context, events = _context(services)
    result = _check(services, context, events, _write_remote(tmp_path), decision="allow_once")
    assert result.ok and "VALID" in result.output
    assert marker.read_text(encoding="utf-8").strip() == "proxy= git="                # the normal environment
    dependencies.clear_cache()


def test_declared_on_the_agent_and_offline_environment():
    from engine.domains.everyday.homeassistant.agent import AGENT
    from engine.domains.everyday.homeassistant.esphome import ESPHOME_SOURCES, offline_environment

    assert ESPHOME_SOURCES in AGENT.online and ESPHOME_SOURCES.consent
    env = offline_environment({"PATH": "/bin", "NO_PROXY": "*"})
    assert env["PATH"] == "/bin" and env["NO_PROXY"] == "" and env["GIT_ALLOW_PROTOCOL"] == "file"
    assert all(env[name] == "http://127.0.0.1:9" for name in ("HTTP_PROXY", "https_proxy", "ALL_PROXY"))
