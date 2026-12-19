"""
EV-10: the Setup check (engine/maintenance/setup_check.py, setup_advice.py) on five fixture computers, through the real
fact reading (the model guide's catalogue_report and fit math, the doctor's disk check) with only the probes of this
computer faked (nvidia-smi, /proc/meminfo, Ollama's model list, its tuning, the disk, llama.cpp):

  fresh        8 GB GPU, 32 GB RAM, Ollama with no model: download commands only, nothing to apply
  existing     8 GB GPU, models installed, the owner's own chat model and keep_alive in settings.local.yaml: kept as
               "your choice", the missing coding model replaced by an installed one only on a click; reset takes it back
  offline      the WEB button red: an installed model usable at once, the downloads marked as needing the Internet
  low memory   4 GB GPU, 7.6 GB RAM: a shorter keep_alive (at the next start), a model that fits instead of one too big
  CPU only     no NVIDIA GPU, 32 GB RAM: said so, no calibration offered, the installed coder proposed

Every reason carries its measured figures; an unknown fact is "unknown", never zero or fine; nothing is downloaded,
no model is asked anything and no GPU job starts (the fakes would record it).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import yaml

from engine.llm.catalogue import model_catalogue
from engine.llm.residency import gpu_memory, ollama_tuning
from engine.maintenance import doctor, setup_advice, setup_check

MB = 1024 * 1024


class FakeOllama:
    def __init__(self, models: dict[str, int] | None):
        self.models = models               # name -> MB; None = Ollama does not answer
        self.calls: list[str] = []

    async def list_models(self):
        self.calls.append("tags")
        if self.models is None:
            raise ConnectionError("fake-ollama-down")
        return [{"name": name, "size": size * MB} for name, size in self.models.items()]

    async def chat(self, *args, **kwargs):            # pragma: no cover - a model call would fail the test
        raise AssertionError("the Setup check never calls a model")


class FakePlanner:
    def __init__(self, vram_mb: int):
        self.vram_mb = vram_mb
        self.policy = SimpleNamespace(vram_reserve_mb=0, quality_caps=None, cpu_max_reread_s=90)

    async def gpu(self, fresh=False):
        return SimpleNamespace(total_mb=self.vram_mb, free_mb=self.vram_mb, available=self.vram_mb > 0)


PROFILES = {
    "fresh": dict(vram=8188, ram=32000, models={}, tuning="unknown", disk="ok", llamacpp=False),
    "existing": dict(vram=8188, ram=32000, tuning="tuned", disk="ok", llamacpp=True,
                     models={"qwen3.5:4b": 3400, "qwen3:8b": 5200, "qwen2.5-coder:7b": 4700, "gemma3:12b": 8100,
                             "bge-m3": 1200}),
    "offline": dict(vram=8188, ram=32000, models={"qwen3:1.7b": 1400}, tuning="tuned", disk="ok", llamacpp=False,
                    web=True),
    "low_memory": dict(vram=4096, ram=7800, tuning="not_tuned", disk="warn", llamacpp=False,
                       models={"qwen3.5:4b": 3400, "qwen3.5:9b": 6600, "qwen3:4b": 2500, "bge-m3": 1200}),
    "cpu_only": dict(vram=0, ram=32000, tuning="tuned", disk="ok", llamacpp=True,
                     models={"qwen3.5:4b": 3400, "qwen2.5-coder:1.5b": 1000, "bge-m3": 1200}),
}


@pytest.fixture()
def machine(isolated_settings, monkeypatch):
    """Builds the services of a profile; returns (services, ollama, local settings path)."""
    from engine.app.launch import config_file
    from engine.core.platform import net_block
    from engine.core.settings.config_files import local_config_path

    local = local_config_path(config_file())

    def build(name: str, local_text: str = ""):
        profile = PROFILES[name]
        setup_check.forget()
        if local_text:
            local.write_text(local.read_text(encoding="utf-8") + local_text if local.exists() else local_text,
                             encoding="utf-8")
        monkeypatch.setattr(model_catalogue, "gpu_names", _names(profile["vram"]))
        monkeypatch.setattr(gpu_memory, "query_ram_memory", lambda: {"total_mb": profile["ram"], "available_mb": 4000})
        monkeypatch.setattr(ollama_tuning, "check", _tuning(profile["tuning"]))
        monkeypatch.setattr(ollama_tuning, "_cache", None)               # a cache type an earlier check left behind
        monkeypatch.setattr(doctor, "disk_check", lambda path: _disk(profile["disk"]))
        monkeypatch.setattr(net_block, "blocked_for", lambda user: bool(profile.get("web")))
        ollama = FakeOllama(profile["models"])
        backend = SimpleNamespace(binary=lambda: "/fake/llama-server" if profile["llamacpp"] else None)
        services = SimpleNamespace(settings=isolated_settings, ollama=ollama, memory_planner=FakePlanner(profile["vram"]),
                                   llamacpp=backend, router=SimpleNamespace(fast_model="", agent_model=""))
        return services, ollama, local

    return build


def _names(vram: int):
    async def names():
        return ["NVIDIA GeForce RTX 4060 Laptop GPU"] if vram else []
    return names


def _tuning(status: str):
    async def check(ollama, base_url, force=False):
        return {"status": status, "command": "bash scripts/install/ollama_tuning.sh" if status == "not_tuned" else ""}
    return check


def _disk(status: str) -> dict:
    free = 300.0 if status == "ok" else 9.0
    return {"status": status, "detail_params": {"free": free, "total": 500.0, "percent": round(free / 5)}}


def _card(services, user=None):
    found = asyncio.run(setup_check.card(services, user, refresh=True))
    return found, {row["id"]: row for row in found["rows"]}


def _local(local) -> dict:
    return (yaml.safe_load(local.read_text(encoding="utf-8")) if local.exists() else None) or {}


def test_fresh_install_gets_download_commands_and_nothing_to_apply(machine):
    services, ollama, _ = machine("fresh")
    card, rows = _card(services)
    assert rows["ollama"]["state"] == "ok" and rows["ollama"]["params"]["count"] == 0
    chat = rows["chat_model"]
    assert chat["state"] == "suggest" and chat["reason"] == "not_installed" and chat["value"] is None
    assert chat["command"] == "ollama pull qwen3.5:4b" and chat["internet"] is True      # the configured one fits here
    coding = rows["coding_model"]
    assert coding["reason"] == "not_installed" and coding["value"] is None
    assert coding["command"] == "ollama pull qwen2.5-coder:7b"     # the guide's proposal: qwen3.5:9b's fit is unknown
    assert rows["embedding_model"]["command"] == "ollama pull bge-m3"
    assert rows["ollama_tuning"]["state"] == "unknown"                    # not readable yet: never "fine"
    assert rows["keep_alive"]["state"] == "ok" and rows["keep_alive"]["params"]["ram_gb"] == 31.2
    assert rows["hardware"]["params"] == {"vram_gb": 8.0, "name": "NVIDIA GeForce RTX 4060 Laptop GPU"}
    assert "calibration" not in rows and "offline" not in rows          # one engine; WEB not pressed
    assert not any(row["value"] for row in card["rows"]) and card["skipped"] is False
    assert card["facts"]["ollama"]["installed"] == [] and card["facts"]["web_blocked"] is False
    assert ollama.calls == ["tags"]                                      # read once, never pulled


def test_existing_install_keeps_the_owners_choices_and_reset_takes_back_only_the_cards(machine):
    services, _, local = machine("existing", "router:\n  fast_model: gemma3:12b   # mine\nollama:\n  keep_alive: 2h\n")
    services.settings.router.fast_model, services.settings.ollama.keep_alive = "gemma3:12b", "2h"
    _, rows = _card(services)
    assert rows["chat_model"]["state"] == "yours" and rows["chat_model"]["origin"] == "yours"
    assert rows["keep_alive"]["state"] == "yours" and rows["keep_alive"]["value"] is None
    coding = rows["coding_model"]
    assert coding["state"] == "suggest" and coding["value"] == "qwen2.5-coder:7b" and coding["command"] == ""
    assert rows["calibration"]["state"] == "info" and rows["calibration"]["reason"] == "optional"   # a GPU job: optional
    assert rows["ollama_tuning"]["state"] == "ok"
    with pytest.raises(setup_check.NotApplicable):                      # the owner's own value is never written
        asyncio.run(setup_check.apply(services, None, "chat_model"))
    applied = asyncio.run(setup_check.apply(services, None, "coding_model"))
    assert applied["written"] == "router.agent_model" and applied["applied"] == 1
    assert services.settings.router.agent_model == "qwen2.5-coder:7b" and services.router.agent_model == "qwen2.5-coder:7b"
    written = _local(local)
    assert written["router"] == {"fast_model": "gemma3:12b", "agent_model": "qwen2.5-coder:7b"}
    assert "# mine" in local.read_text(encoding="utf-8")
    assert {row["id"]: row for row in applied["rows"]}["coding_model"]["state"] == "applied"
    reset = asyncio.run(setup_check.reset(services, None))
    assert reset["removed"] == ["router.agent_model"] and reset["applied"] == 0
    assert _local(local)["router"] == {"fast_model": "gemma3:12b"} and _local(local)["ollama"] == {"keep_alive": "2h"}
    assert services.settings.router.agent_model == "qwen3.5:9b"           # settings.yaml's default again


def test_a_value_changed_by_hand_after_the_card_wrote_it_survives_the_reset(machine):
    services, _, local = machine("existing")
    asyncio.run(setup_check.apply(services, None, "coding_model"))
    local.write_text(local.read_text(encoding="utf-8").replace("qwen2.5-coder:7b", "qwen3:8b"), encoding="utf-8")
    _, rows = _card(services)
    assert rows["coding_model"]["origin"] == "yours" and rows["coding_model"]["state"] == "yours"
    local.write_text(local.read_text(encoding="utf-8").replace("qwen3:8b", "devstral:24b"), encoding="utf-8")
    services.settings.router.agent_model = "devstral:24b"         # in force after the restart a hand edit needs
    yours = _card(services)[1]["coding_model"]                # their own model, not installed: made to work, not replaced
    assert yours["state"] == "yours" and yours["value"] is None and yours["command"] == "ollama pull devstral:24b"
    local.write_text(local.read_text(encoding="utf-8").replace("devstral:24b", "qwen3:8b"), encoding="utf-8")
    assert asyncio.run(setup_check.reset(services, None))["removed"] == []
    assert _local(local)["router"]["agent_model"] == "qwen3:8b"


def test_offline_uses_what_is_installed_and_marks_the_downloads(machine):
    services, _, _ = machine("offline")
    card, rows = _card(services)
    assert card["facts"]["web_blocked"] is True and rows["offline"]["reason"] == "web_blocked"
    chat = rows["chat_model"]
    assert chat["value"] == "qwen3:1.7b" and chat["command"] == "ollama pull qwen3.5:4b" and chat["internet"] is True
    assert rows["embedding_model"]["internet"] is True and rows["embedding_model"]["value"] is None


def test_low_memory_gets_a_shorter_keep_alive_and_models_that_fit(machine):
    services, _, local = machine("low_memory")
    _, rows = _card(services)
    keep = rows["keep_alive"]
    assert keep["state"] == "suggest" and keep["value"] == "5m" and keep["restart"] is True
    assert keep["params"] == {"ram_gb": 7.6, "keep_alive": "30m"}
    assert rows["chat_model"]["state"] == "ok" and rows["chat_model"]["params"]["fit"] == "split"
    coding = rows["coding_model"]                  # qwen3.5:9b: not in the guide, 6.6 GB within VRAM + RAM: unknown
    assert coding["state"] == "ok" and coding["reason"] == "fit_unknown"
    services.settings.router.agent_model = "qwen3-coder:30b"
    services.ollama.models["qwen3-coder:30b"] = 19000
    setup_check.forget()
    coding = _card(services)[1]["coding_model"]
    assert coding["reason"] == "too_big" and coding["params"]["size_mb"] == 19000 and coding["value"] is None
    assert coding["command"] == f"ollama pull {coding['params']['download']}" and coding["params"]["download"] != ""
    assert rows["ollama_tuning"]["command"] == "bash scripts/install/ollama_tuning.sh"
    assert rows["disk"]["state"] == "suggest" and rows["disk"]["params"]["free_gb"] == 9.0
    done = asyncio.run(setup_check.apply(services, None, "keep_alive"))
    assert done["restart"] is True and _local(local)["ollama"]["keep_alive"] == "5m"


def test_cpu_only_says_so_and_offers_no_gpu_measure(machine):
    services, _, _ = machine("cpu_only")
    _, rows = _card(services)
    assert rows["hardware"]["state"] == "info" and rows["hardware"]["params"] == {"seconds": 90}
    assert "calibration" not in rows                                     # llama.cpp found, but nothing to compare on
    assert rows["coding_model"]["value"] == "qwen2.5-coder:1.5b" and rows["coding_model"]["command"] == ""
    chat = rows["chat_model"]
    assert chat["reason"] == "short_context" and chat["params"]["model"] == "qwen3.5:4b"
    assert chat["params"]["context"] < chat["params"]["needed"] == 8192     # what the CPU re-reads in 90 s, measured
    assert chat["command"].startswith("ollama pull ") and chat["value"] is None


def test_unknown_facts_are_said_unknown(machine, monkeypatch):
    services, _, _ = machine("fresh")
    services.ollama.models = None                                        # Ollama does not answer
    _, rows = _card(services)
    assert rows["ollama"]["state"] == "suggest" and rows["ollama"]["command"] == "ollama serve"
    for row_id in ("chat_model", "coding_model", "embedding_model", "ollama_tuning"):
        assert rows[row_id]["state"] == "unknown", row_id
    facts = {"gpu": {"available": None}, "ram": {"total_mb": None}, "disk": {}}
    rows = {row["id"]: row for row in setup_advice.advise(facts, {"router": False, "values": {}})}
    assert [rows[i]["state"] for i in ("hardware", "keep_alive", "disk", "ollama")] == ["unknown"] * 4


def test_skip_folds_the_card_without_reading_facts_and_reset_shows_it_again(machine):
    services, ollama, _ = machine("fresh")
    skipped = asyncio.run(setup_check.skip(services, None, True))
    assert skipped["skipped"] is True and skipped["rows"] == [] and ollama.calls == []
    assert asyncio.run(setup_check.card(services, None))["skipped"] is True
    shown = asyncio.run(setup_check.reset(services, None))
    assert shown["skipped"] is False and shown["rows"]


def test_the_state_file_is_read_leniently_and_keeps_unknown_keys(isolated_settings):
    data = isolated_settings.paths.data_dir
    (data / setup_check.FILE_NAME).write_text('{"version": 3, "future": 1, "applied": {"x.y": 5, "a.b": {"value": 1}}}')
    state = setup_check.load_state(data)
    assert state["version"] == 3 and state["applied"] == {"a.b": {"value": 1}} and state["skipped_at"] is None
    setup_check.save_state(data, state)
    assert setup_check.load_state(data)["future"] == 1
    (data / setup_check.FILE_NAME).write_text("not json")
    assert setup_check.load_state(data)["applied"] == {}


@pytest.mark.parametrize("value, expected", [("30m", 1800), ("1h", 3600), ("90s", 90), (300, 300), ("-1", float("inf")),
                                             (-1, float("inf")), ("forever", None), (True, None)])
def test_keep_alive_durations(value, expected):
    assert setup_advice.seconds(value) == expected
