"""
The home's state in the "here and now" note (engine/domains/everyday/presence/home_state.py, homeassistant/
last_read.py; I181, the presence row "layer 1" of docs/AGENT_REVIEW_2026-10-10.md), behind presence.home_state_note
(off by default):

  - off: no line, even after a read (the note is byte-identical to before);
  - on: the owner's last full read names lights on, open covers / doors / windows, unlocked locks, heating, the alarm
    and media playing, with how long ago; a network user's read is never kept and a network user never sees the line;
  - only to a model that runs here: an Ollama cloud model, a remote model server or a remote endpoint gets nothing;
  - a read older than 30 minutes says nothing; the states read back after ha_control update the kept ones;
  - the note never imports the Home Assistant module: no read in this process = no line, no import cost.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from engine.core.settings import PresenceSettings
from engine.domains.everyday.homeassistant import last_read
from engine.domains.everyday.homeassistant.home import Home
from engine.domains.everyday.presence import here_now, home_state

NOW = datetime(2026, 12, 24, 19, 0).astimezone()
STATES = [
    {"entity_id": "light.kitchen", "state": "on", "attributes": {"friendly_name": "Kitchen"}},
    {"entity_id": "light.desk", "state": "off", "attributes": {"friendly_name": "Desk lamp"}},
    {"entity_id": "cover.garage", "state": "open", "attributes": {"friendly_name": "Garage door"}},
    {"entity_id": "binary_sensor.bath_window", "state": "on",
     "attributes": {"friendly_name": "Bathroom window", "device_class": "window"}},
    {"entity_id": "binary_sensor.hall_motion", "state": "on",
     "attributes": {"friendly_name": "Hall motion", "device_class": "motion"}},
    {"entity_id": "lock.front", "state": "unlocked", "attributes": {"friendly_name": "Front door"}},
    {"entity_id": "climate.living", "state": "heat",
     "attributes": {"friendly_name": "Living room", "hvac_action": "heating", "temperature": 21}},
    {"entity_id": "media_player.tv", "state": "playing", "attributes": {"friendly_name": "TV"}},
    {"entity_id": "sensor.power", "state": "350", "attributes": {"friendly_name": "Power"}},
]
LOCAL = SimpleNamespace(name="qwen3.5:9b", source="ollama")


def _services(on: bool, base_url: str = "http://127.0.0.1:11434"):
    return SimpleNamespace(settings=SimpleNamespace(presence=PresenceSettings(home_state_note=on),
                                                    ollama=SimpleNamespace(base_url=base_url)))


@pytest.fixture(autouse=True)
def _clean():
    last_read.forget()
    yield
    last_read.forget()


def test_off_by_default_and_on_names_the_last_read():
    last_read.remember(Home.build(STATES))
    assert PresenceSettings().home_state_note is False
    assert home_state.lines(_services(False), PresenceSettings(), None, LOCAL) == []
    assert "Home as last read" not in "\n".join(here_now.situation(_services(False), None, NOW, LOCAL))
    situation = here_now.situation(_services(True), None, NOW, LOCAL)
    line = next(x for x in situation if x.startswith("- Home as last read"))
    assert line == ("- Home as last read from Home Assistant less than a minute ago (not read again for this note; "
                    "ha_state reads it now): lights on: Kitchen; open: Bathroom window, Garage door; unlocked: Front "
                    "door; climate: Living room heating to 21°; playing: TV")
    assert "Hall motion" not in line and "Desk lamp" not in line and "Power" not in line


def test_owner_and_local_model_only():
    last_read.remember(Home.build(STATES))
    settings = PresenceSettings(home_state_note=True)
    assert home_state.lines(_services(True), settings, "network-user", LOCAL) == []
    assert home_state.lines(_services(True), settings, None, None) == []
    assert home_state.lines(_services(True), settings, None, "gpt-oss:120b-cloud") == []
    assert home_state.lines(_services(True), settings, None, SimpleNamespace(name="gpt", source="remote")) == []
    assert home_state.lines(_services(True, "http://models.example.com:11434"), settings, None, LOCAL) == []
    assert home_state.lines(_services(True), settings, None, "qwen3.5:9b")          # a tool's model name


def test_old_read_says_nothing_and_an_empty_home_says_so(monkeypatch):
    settings = PresenceSettings(home_state_note=True)
    last_read.remember(Home.build([STATES[1], STATES[-1]]))
    assert home_state.lines(_services(True), settings, None, LOCAL)[0].endswith(": no light on, nothing open or "
                                                                                "unlocked")
    last_read.SNAPSHOT.read_at = time.monotonic() - 31 * 60
    assert home_state.lines(_services(True), settings, None, LOCAL) == []
    last_read.SNAPSHOT.read_at = time.monotonic() - 5 * 60 - 1
    assert "5 min ago" in home_state.lines(_services(True), settings, None, LOCAL)[0]


def test_only_the_owners_full_read_is_kept_and_read_back_updates_it():
    from engine.domains.everyday.homeassistant import access
    from engine.domains.everyday.homeassistant.client import HAError
    from engine.domains.everyday.homeassistant.tools.control import read_back

    class Client:
        async def states(self):
            return STATES

        def ws(self):
            raise HAError("no websocket")

        async def state(self, entity_id):
            return {"entity_id": entity_id, "state": "off", "attributes": {"friendly_name": "Kitchen"}}

    asyncio.run(access.load_home(Client(), SimpleNamespace(areas=[], entities=["light.kitchen"])))
    assert last_read.SNAPSHOT is None
    home = asyncio.run(access.load_home(Client()))
    assert last_read.SNAPSHOT.items["light.kitchen"] == ("lights on", "Kitchen")
    asyncio.run(read_back(Client(), home, ["light.kitchen"], settle_s=0.0))
    assert "light.kitchen" not in last_read.SNAPSHOT.items
    assert last_read.SNAPSHOT.items["lock.front"] == ("unlocked", "Front door")


def test_the_note_never_imports_the_home_assistant_module():
    code = ("import sys; from types import SimpleNamespace; from engine.core.settings import PresenceSettings;"
            "from engine.domains.everyday.presence import here_now, home_state;"
            "s = SimpleNamespace(settings=SimpleNamespace(presence=PresenceSettings(home_state_note=True)));"
            "from datetime import datetime; now = datetime.now().astimezone();"
            "assert not [x for x in here_now.situation(s, None, now, 'm') if 'Home as last' in x];"
            "assert home_state.LAST_READ_MODULE not in sys.modules;"
            "assert 'engine.domains.everyday.homeassistant' not in sys.modules; print('ok')")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert result.stdout.strip() == "ok", result.stderr[-800:]
