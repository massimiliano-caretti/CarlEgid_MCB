"""
Decision D83 (privacy): the owner's town is not a default for everyone. society.local_area / region / province are
empty in the engine and in config/settings.yaml, no local newspaper is among the default news sources; the owner's
values live in config/settings.local.yaml (society.local_sources gives the local newspapers) and the Society agent
reads them. The plain-http IP geolocation service (ip-api.com) is gone from the location awareness.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import yaml

from engine.core import settings as settings_module

ROOT = Path(__file__).resolve().parents[5]


def test_no_personal_default_in_the_engine_or_the_versioned_config():
    from engine.core.settings import SocietySettings
    from engine.domains.humanities.society.sources import DEFAULT_SOURCES

    society = SocietySettings()
    assert (society.local_area, society.region, society.province, society.local_sources) == ("", "", "", [])
    versioned = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))["society"]
    assert versioned["local_area"] == versioned["region"] == versioned["province"] == ""
    assert versioned["local_sources"] == []
    assert "bologna" not in (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8").lower()
    assert not [s for s in DEFAULT_SOURCES if s.local or "bologna" in s.url]


def test_the_local_overlay_gives_the_owner_values(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    config = tmp_path / "settings.yaml"
    config.write_text((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "settings.local.yaml").write_text(yaml.safe_dump({"society": {
        "local_area": "Bologna", "region": "Emilia-Romagna", "province": "Bologna",
        "local_sources": [{"name": "Bologna in Diretta", "url": "https://www.bolognaindiretta.it/feed/"}]}}),
        encoding="utf-8")
    society = settings_module._build_settings(settings_module.load_raw_config(config)).society
    assert (society.local_area, society.region, society.province) == ("Bologna", "Emilia-Romagna", "Bologna")
    assert society.digest_hours == 24                                    # the other keys keep the versioned values

    from engine.domains.humanities.society.sources import SourceStore, local_sources

    store = SourceStore(tmp_path / "society", local_sources(society))
    assert [s.name for s in store.list() if s.local] == ["Bologna in Diretta"]


def _context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    return ToolContext(conversation_id="d83", model_name="m", services=services, emit=emit, interactive=True)


def test_society_agent_reads_the_local_area(services, monkeypatch):
    from engine.domains.humanities.society import tools as society_tools
    from engine.domains.humanities.society.tools import NewsDigestTool

    society = services.settings.society
    society.local_area = "Bologna"
    context = _context(services)
    refused = asyncio.run(NewsDigestTool().run({"local_only": True}, context))
    assert not refused.ok and "no local news source for Bologna" in refused.output and "local_sources" in refused.output

    society.local_sources = [{"name": "Bologna in Diretta", "url": "https://www.bolognaindiretta.it/feed/"}]

    async def no_network(context, sources):
        assert [s.name for s in sources] == ["Bologna in Diretta"]
        return []

    monkeypatch.setattr(society_tools, "read_sources", no_network)
    digest = asyncio.run(NewsDigestTool().run({"local_only": True}, context))
    assert digest.output.startswith("Local area of the user: Bologna.")
    society.local_area = ""
    assert society_tools.local_area_note(context) == ""


def test_ip_geolocation_uses_https_services_only():
    from engine.core.awareness.location_awareness import IP_SERVICES

    assert IP_SERVICES and all(url.startswith("https://") for _, url in IP_SERVICES)
    assert "ip-api.com" not in {name for name, _ in IP_SERVICES}
