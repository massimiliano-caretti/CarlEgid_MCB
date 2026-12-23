"""
engine/core/container_link.py and engine/core/settings/extensions.py: the container connector's rules (protocol 1).

  - the path allow-list: "api/..." (data, the owner), the kit's static files (GET / HEAD, no account), else None (404):
    no "..", ".", empty segment, scheme, backslash or other prefix;
  - the address: loopback http(s) only (127.0.0.0/8, ::1, localhost), no path, user or query; any other address is
    off and said once in the log, never with the token;
  - the settings: off by default, unknown keys refused, the token never in a repr; /api/config's field to the owner
    only and only when configured.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from engine.core import container_link
from engine.core.container_link import container_url, kind, loopback_url, offered, static_request
from engine.core.settings.extensions import ContainerSettings, ExtensionsSettings


def _settings(url: str = "", token: str = "") -> SimpleNamespace:
    return SimpleNamespace(extensions=ExtensionsSettings(container=ContainerSettings(url=url, token=token)))


@pytest.mark.parametrize("path, expected", [
    ("api/host_kit/hello", "api"), ("api/chat", "api"), ("api/conversations/abc", "api"),
    ("js/host_kit/kit.js", "static"), ("css/host_kit.css", "static"), ("assets/shield.svg", "static"),
    ("i18n/pages/host_kit/it.json", "static"), ("js/utils/dom.js", "static"),
    ("api/", None), ("api", None), ("js/", None), ("", None), ("/api/chat", None), ("../api/chat", None),
    ("js/../api/chat", None), ("js/./kit.js", None), ("api//chat", None), ("api/..", None), ("js\\kit.js", None),
    ("http://evil/x", None), ("i18n/it.json", None), ("i18n/pages/other/it.json", None), ("index.html", None),
    ("docs/x", None), ("api/x\x00y", None),
])
def test_the_allow_list(path, expected):
    assert kind(path) == expected


def test_static_requests_are_reads_of_the_kit_files_only():
    assert static_request("GET", "/api/ext/container/js/host_kit/kit.js")
    assert static_request("head", "/api/ext/container/css/host_kit.css")
    assert not static_request("POST", "/api/ext/container/js/host_kit/kit.js")
    assert not static_request("GET", "/api/ext/container/api/host_kit/hello")
    assert not static_request("GET", "/api/ext/container/js/../api/interlocutors")
    assert not static_request("GET", "/api/ext/containerjs/kit.js") and not static_request("GET", "/api/other/js/x.js")


@pytest.mark.parametrize("url, expected", [
    ("http://127.0.0.1:8801", "http://127.0.0.1:8801"), ("http://127.0.0.1:8801/", "http://127.0.0.1:8801"),
    ("https://127.0.0.1:8790", "https://127.0.0.1:8790"), ("https://localhost:8790", "https://localhost:8790"),
    ("http://LOCALHOST:8801", "http://localhost:8801"), ("http://[::1]:8801", "http://[::1]:8801"),
    ("https://[::1]", "https://[::1]"), ("http://127.0.0.2:9", "http://127.0.0.2:9"),
    ("https://192.168.1.10:8790", ""), ("http://10.0.0.1:8801", ""), ("https://example.com", ""),
    ("http://localhost.example.com:8801", ""), ("http://127.0.0.1:8801/api", ""), ("http://u:p@127.0.0.1:8801", ""),
    ("http://127.0.0.1:8801?x=1", ""), ("ftp://127.0.0.1", ""), ("127.0.0.1:8801", ""), ("http://127.0.0.1:99999", ""),
    ("", ""), ("   ", ""),
])
def test_only_loopback_addresses_are_used(url, expected):
    assert loopback_url(url) == expected


def test_a_refused_address_is_off_and_said_once_without_the_token(caplog, monkeypatch):
    monkeypatch.setattr(container_link, "_SAID", set())
    settings = _settings("https://192.168.1.10:8790", token="host-token-123")
    with caplog.at_level(logging.WARNING, logger="engine.core.container_link"):
        assert container_url(settings) == "" and container_url(settings) == ""
    lines = [record.getMessage() for record in caplog.records]
    assert len(lines) == 1 and "stays off" in lines[0] and "host-token-123" not in lines[0]
    assert "192.168.1.10" not in lines[0]


def test_config_says_container_to_the_owner_only_and_only_when_configured():
    assert offered(_settings(), owner=True) == {}
    assert offered(_settings("http://127.0.0.1:8801"), owner=False) == {}
    assert offered(_settings("https://10.1.1.1:8801"), owner=True) == {}
    assert offered(_settings("http://127.0.0.1:8801"), owner=True) == {"container": True}
    assert offered(SimpleNamespace(), owner=True) == {}                        # settings without the section


def test_the_settings_are_off_by_default_and_strict():
    section = ExtensionsSettings()
    assert section.container.url == "" and section.container.token == ""
    assert ExtensionsSettings(container=None).container.url == ""
    assert ExtensionsSettings(container={"url": None}).container.url == ""
    built = ExtensionsSettings(container={"url": " http://127.0.0.1:8801 ", "token": "secret-host-token"})
    assert built.container.url == "http://127.0.0.1:8801" and "secret-host-token" not in repr(built)
    with pytest.raises(ValueError, match="extensions.container.entries"):
        ExtensionsSettings(container={"url": "", "entries": []})
    with pytest.raises(ValueError, match="must be text"):
        ExtensionsSettings(container={"url": 8801})
    with pytest.raises(ValueError, match="mapping"):
        ExtensionsSettings(container=["http://127.0.0.1"])


def test_the_shipped_settings_hold_the_section_off(isolated_settings):
    from engine.core.settings.loading import _construct_settings, unknown_keys

    assert isolated_settings.extensions.container.url == "" and isolated_settings.extensions.container.token == ""
    assert _construct_settings({}).extensions.container.url == ""
    assert unknown_keys({"extensions": {"container": {}}}) == ([], [])
    assert unknown_keys({"extensions": {"links": []}}) == ([], ["extensions.links"])
