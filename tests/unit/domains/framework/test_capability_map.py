"""
Operations -> optional backends of the domain agents (engine/domains/framework/capability_map.py, audit 2026-10-14
item 16): the static map of the tools that check a dependency, the found / missing / unchecked statuses (found is not
a proof the backend works), required dependencies, ONE probe for all the agents, the doctor check, the owner-only
route, the REQUIRED mark in the agent's prompt report and in list_agents. Nothing is installed.
"""

from __future__ import annotations

import textwrap

from engine.domains.framework import capability_map, dependencies
from engine.domains.framework.dependencies import Status
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency, DomainAgent

FFMPEG = Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "cuts and converts videos", "LGPL",
                    {"any": "sudo apt install ffmpeg"})
NUMPY = Dependency("numpy", "NumPy", PYTHON, "numpy", "arrays", "BSD", {"any": "pip install numpy"}, optional=False)
SOX = Dependency("sox", "SoX", PROGRAM, "sox", "audio effects", "GPL", {"any": "sudo apt install sox"})


def test_static_tool_map(tmp_path):
    (tmp_path / "tools.py").write_text(textwrap.dedent('''
        def _require(context, keys):
            return ""

        def _render(context):
            return _require(context, ["ffmpeg"])

        class CutVideo:
            name = "video_cut"
            async def run(self, arguments, context):
                return _render(context)

        class Effects:
            name = "audio_fx"
            async def run(self, arguments, context):
                problem = _require(context, ("sox", "unknown_key"))
                return problem

        class Plain:
            name = "plain"
            async def run(self, arguments, context):
                return _need(arguments, "ffmpeg_not_a_key")
    '''), encoding="utf-8")
    (tmp_path / "broken.py").write_text("def (:\n", encoding="utf-8")       # skipped, never an error
    found = capability_map._tool_map(str(tmp_path), frozenset({"ffmpeg", "sox", "numpy"}))
    assert found == {"ffmpeg": ("video_cut",), "sox": ("audio_fx",)}


def test_agent_capabilities_statuses():
    agent = DomainAgent(name="fake", label="Fake", description="d", dependencies=(FFMPEG, NUMPY, SOX))
    statuses = [Status(FFMPEG, True, "/usr/bin/ffmpeg"), Status(NUMPY, False)]          # SoX never probed
    view = capability_map.agent_capabilities(agent, statuses, "linux")
    rows = {row["key"]: row for row in view["requirements"]}
    assert rows["ffmpeg"]["status"] == "available" and rows["ffmpeg"]["found"] == "/usr/bin/ffmpeg"
    assert rows["numpy"]["status"] == "missing" and rows["numpy"]["required"] is True
    assert rows["sox"]["status"] == "unchecked" and rows["sox"]["install"] == "sudo apt install sox"
    assert (view["available"], view["missing"], view["unchecked"]) == (1, 1, 1)
    assert view["required_missing"] == ["NumPy"] and view["limited_operations"] == ["arrays (NumPy)"]
    text = capability_map.summary_text([view])
    assert "1 domain agents: 0 with every optional backend" in text and "fake: NumPy" in text
    assert "Not checked: fake" in text


def test_report_probes_once_and_survives_a_broken_probe(monkeypatch):
    calls = []

    def check(deps, settings=None, os_name=None, cached_only=False):
        calls.append(sorted(dep.key for dep in deps))
        return [Status(dep, dep.key == "ffmpeg") for dep in deps]

    monkeypatch.setattr(dependencies, "check", check)
    one = DomainAgent(name="one", label="One", description="d", dependencies=(FFMPEG, SOX))
    two = DomainAgent(name="two", label="Two", description="d", dependencies=(FFMPEG, NUMPY))
    report = capability_map.capability_report(None, [two, one])
    assert calls == [["ffmpeg", "numpy", "sox"]] and [row["agent"] for row in report] == ["one", "two"]
    assert report[0]["missing"] == 1 and report[1]["required_missing"] == ["NumPy"]

    def broken(*args, **kwargs):
        raise RuntimeError("probe")

    monkeypatch.setattr(dependencies, "check", broken)
    assert capability_map.capability_report(None, [one])[0]["unchecked"] == 2


def test_builtin_agents_are_mapped_without_probes(monkeypatch):
    monkeypatch.setattr(dependencies, "check", lambda deps, *a, **k: [])
    report = capability_map.capability_report(None, cached_only=True)
    assert len(report) >= 40 and all(row["missing"] == 0 for row in report)
    mapped = {row["agent"]: row for row in report}
    tools = {r["key"]: r["tools"] for r in mapped["academic"]["requirements"]}
    assert "academic_build" in tools["tex"]                      # a real tool that checks the TeX distribution


def test_required_marks_in_the_prompt_report_and_list_agents():
    line = dependencies.missing_line(NUMPY, "linux")
    assert line.startswith("NumPy (REQUIRED, the agent cannot work without it: arrays)")
    assert dependencies.missing_line(FFMPEG, "linux").startswith("FFmpeg (cuts and converts videos)")


def test_doctor_check_and_route(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from engine.maintenance import doctor_capabilities

    report = [{"agent": "fake", "label": "Fake", "requirements": [], "available": 0, "missing": 1, "unchecked": 0,
               "required_missing": ["NumPy"], "limited_operations": ["arrays (NumPy)"]}]
    monkeypatch.setattr(capability_map, "capability_report", lambda settings, *a, **k: report)
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(domain_agents=True)))
    row = asyncio.run(doctor_capabilities.agent_backends_check(services))
    assert row["id"] == "agent_backends" and row["status"] == "warn" and "fake: NumPy" in row["detail"]
    report[0]["required_missing"] = []
    assert asyncio.run(doctor_capabilities.agent_backends_check(services))["status"] == "info"
