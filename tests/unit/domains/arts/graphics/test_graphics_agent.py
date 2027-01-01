"""
The "graphics" domain agent (engine/domains/arts/graphics/agent.py), everything mocked (no model, no network):

  - declaration valid and built in (alphabetical BUILTIN_MODULES), its tools, the writing agent's copywriting tools
    reused, read-only auto tools; offering on Italian / English triggers, file formats (attached and written),
    "@graphics"; near-miss sentences with common words never offer it; turned off by agent.domain_agents_disabled;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a design turn offers it with
    the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools in, delegation out), the playbook with the advertising rules, a WCAG
    ratio computed by its tool reaching the model;
  - dependencies: install hints for every OS; tools answering "not installed: ask the user" (rembg, the tracers,
    Inkscape); the rembg model never downloaded;
  - main-loop tools keyword-only and owner-only; written files go to the outputs folder, never over a file, the
    sources untouched.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("graphics")


def _only_graphics(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"graphics"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive)
    return context, events


def _candidates(restricted=False, disabled=()):
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=list(disabled)))
    return [c for c in registry.candidates(settings, restricted=restricted) if c.name == "graphics"]


def _logo(path, size=(400, 200)):
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((20, 20, size[0] - 21, size[1] - 21), fill=(200, 16, 46, 255))
    image.save(path)
    return path


def _missing_everything(monkeypatch):
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    monkeypatch.setattr(dependencies, "_path_exists", lambda target: False, raising=False)


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.arts.graphics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and not agent.online
    names = {factory.name for factory in agent.agent_tools}
    assert {"graphics_colour", "graphics_print", "graphics_animate", "graphics_brand_kit", "graphics_qr",
            "writing_headlines", "writing_readability"} <= names
    assert {"create_svg", "convert_graphic", "convert_photo", "generate_image", "edit_image", "upscale_image",
            "list_fonts", "create_document"} <= set(agent.tools)
    assert len(agent.tools) + len(agent.agent_tools) <= registry.MAX_AGENT_TOOLS
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    writers = [factory for factory in agent.agent_tools if not factory().read_only]
    assert writers and not {factory.name for factory in writers} & set(agent.auto_tools)


@pytest.mark.parametrize("message", [
    "crea un logo per la mia pasticceria", "prepara il volantino per la stampa in quadricromia con abbondanza di stampa",
    "scontorna queste foto prodotto", "vettorializza il logo scansionato", "fammi un logo animato",
    "le dimensioni di una storia instagram", "un mockup della maglietta con il mio disegno",
    "design a logo for my bakery", "make the business cards print-ready with crop marks",
    "remove the background from the product photos", "create an animated logo as a Lottie file",
    "check the WCAG contrast of our colour palette", "export this with Inkscape", "build the brand guidelines",
    "screen printing colour separations for the t-shirt", "a branded QR code for the menu",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["graphics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "change the colour of the submit button in the CSS", "print the list of files in this folder",
    "python packaging with setuptools and wheels", "the backdrop-filter CSS property", "sublimation of dry ice",
    "mi insegna la matematica", "the billboard hot 100 chart this week", "rinomina l'icona nella barra",
    "remove the background job from the queue", "add a header to the website", "aggiorna il logo del README",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_disabled_and_owner_only():
    from engine.domains.framework.on_demand import decide

    for message, files in (("look at it", ["poster.psd"]), ("open logo.eps please", []), ("render intro.sifz", []),
                           ("check brand.ase", []), ("use FOGRA39L_coated.icc", []), ("layout.idml", []),
                           ("convert anim.lottie", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["graphics"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@graphics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    assert _candidates(disabled=["graphics"]) == []
    assert _candidates(restricted=True) == []                                           # owner only


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_design_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_graphics(services)
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "graphics" not in _enum(plain)

    for message in ("crea un logo per la mia pasticceria", "make the flyer print-ready with crop marks",
                    "@graphics make it pop"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("graphics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        first = json.dumps(requests[0]["messages"], ensure_ascii=False)
        last = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- graphics: domain agent (Graphic Design & Animation): advertising graphic designer" in first
        assert "- graphics: domain agent (Graphic Design & Animation)" in last

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_graphics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "crea un logo per la mia pasticceria", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- graphics: domain agent" not in json.dumps(request["messages"]) and '"graphics"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("graphics", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("graphics_colour", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("graphics_colour", action="contrast", colours=["#767676", "#FFFFFF"]),
                    {"message": {"content": "4.54:1, AA."}, "done": True}]
    report, _ = asyncio.run(run_specialist("graphics", "is #767676 on white WCAG AA?", context))
    assert report == "4.54:1, AA."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"graphics_colour", "graphics_print", "graphics_animate", "writing_headlines", "create_svg"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Graphic Design & Animation" agent' in system
    assert "## Method (Graphic Design & Animation)" in system and "Codice di Autodisciplina" in system
    assert "Pantone" in system and "Film & Video agent" in system and "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"ratio\\": 4.54' in result and '\\"AA\\": true' in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in agent.dependencies}
    assert "winget install Inkscape.Inkscape" in dependencies.missing_message(by_key["inkscape"], "windows")
    assert "brew install ghostscript" in dependencies.missing_message(by_key["ghostscript"], "macos")
    assert "potrace.sourceforge.net" in dependencies.missing_message(by_key["potrace"], "windows")


def test_background_removal_says_rembg_is_missing(services, tmp_path, monkeypatch):
    from engine.domains.arts.graphics.tools import GraphicsBackgroundTool

    _missing_everything(monkeypatch)
    photo = _logo(tmp_path / "product.png")
    context, _events = _context(services)
    try:
        result = asyncio.run(GraphicsBackgroundTool().run({"action": "remove", "paths": [str(photo)]}, context))
    finally:
        from engine.domains.framework import dependencies

        dependencies.clear_cache()
    assert not result.ok and "rembg is not installed: ask the user" in result.output
    assert not (context.workspace / "outputs").exists() or not list((context.workspace / "outputs").iterdir())


def test_rembg_model_is_never_downloaded(monkeypatch, tmp_path):
    from engine.domains.arts.graphics import DesignError, programs

    monkeypatch.setattr(programs, "REMBG_MODEL_HOME", tmp_path / "no_model")
    ran = []
    monkeypatch.setattr(programs, "_run", lambda *a, **k: ran.append(a))
    with pytest.raises(DesignError, match="ask the user before downloading"):
        programs.rembg_remove("/usr/bin/rembg", Image.new("RGBA", (4, 4)))
    assert ran == []


def test_tracing_without_tracers_and_export_without_inkscape(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.arts.graphics.tools import GraphicsExportTool, GraphicsVectorTool

    _missing_everything(monkeypatch)
    picture = _logo(tmp_path / "scan.png")
    svg = tmp_path / "logo.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"><rect width="2" height="2"/></svg>')
    context, _events = _context(services)
    try:
        traced = asyncio.run(GraphicsVectorTool().run({"action": "trace", "path": str(picture), "mode": "mono"},
                                                      context))
        exported = asyncio.run(GraphicsExportTool().run({"program": "inkscape", "path": str(svg)}, context))
    finally:
        dependencies.clear_cache()
    assert not traced.ok and "VTracer is not installed" in traced.output
    assert not exported.ok and "Inkscape is not installed" in exported.output


# --------------------------------------------------------------------------- #
# Main-loop tools, outputs
# --------------------------------------------------------------------------- #

def test_main_loop_tools_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("graphics_colour")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("graphics_sizes").keyword_only
    assert services.tools.get("graphics_print") is None                         # agent-only tools stay out
    selector = services.tool_selector
    for text in ("qual è il contrasto wcag tra #333 e #fff?", "what are the instagram story dimensions?",
                 "dimensioni di una storia instagram", "colour blind safe palette?"):
        assert {"graphics_colour", "graphics_sizes"} <= set(selector._optional_keyword_tools(text)), text
    for text in ("what is the weather?", "change the colour of the button", "print the report", "resize the window"):
        assert not {"graphics_colour", "graphics_sizes"} & set(selector._optional_keyword_tools(text)), text
    assert services.permissions.policy_for("graphics_colour") == "auto"
    assert services.permissions.policy_for("graphics_print") != "auto"
    context, _events = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"action": "describe", "colours": ["#fff"]}, context))
    assert refusal and "reserved to the owner" in refusal


def test_resize_print_cut_and_qr_write_new_files_only(services, tmp_path):
    from engine.domains.arts.graphics.tools import (GraphicsCheckTool, GraphicsCutfileTool, GraphicsPrintTool,
                                                     GraphicsQrTool, GraphicsResizeTool)

    source = _logo(tmp_path / "logo.png")
    original = source.read_bytes()
    context, _events = _context(services)
    arguments = {"paths": [str(source)], "sizes": ["instagram_story", "300x250"], "format": "png"}
    first = asyncio.run(GraphicsResizeTool().run(dict(arguments), context))
    second = asyncio.run(GraphicsResizeTool().run(dict(arguments), context))
    assert first.ok and second.ok, first.output
    outputs = context.workspace / "outputs"
    assert sorted(p.name for p in outputs.glob("logo_instagram_story*.png")) == ["logo_instagram_story.png",
                                                                                  "logo_instagram_story_2.png"]
    with Image.open(outputs / "logo_instagram_story.png") as story:
        assert story.size == (1080, 1920)
    printed = asyncio.run(GraphicsPrintTool().run({"action": "print_ready", "path": str(source), "width_mm": 85,
                                                   "height_mm": 55, "ppi": 150}, context))
    assert printed.ok, printed.output
    report = json.loads(printed.output)
    assert report["geometry"]["trim_mm"] == [85, 55] and (outputs / report["pdf"]).is_file()
    check = asyncio.run(GraphicsCheckTool().run({"path": str(outputs / report["pdf"])}, context))
    assert json.loads(check.output)["page_boxes"][0]["trim_size_mm"] == [85.0, 55.0]
    cut = asyncio.run(GraphicsCutfileTool().run({"path": str(source), "width_mm": 100, "offset_mm": 2,
                                                 "formats": ["svg", "plt"]}, context))
    assert cut.ok and json.loads(cut.output)["size_mm"][0] == pytest.approx(94.0, abs=0.6)
    code = asyncio.run(GraphicsQrTool().run({"content": "https://example.org", "dark": "#1A237E",
                                             "print_width_mm": 30}, context))
    assert code.ok and json.loads(code.output)["issues"] == []
    assert source.read_bytes() == original


def test_animate_and_brand_kit(services, tmp_path, monkeypatch):
    from engine.formats.graphics import GraphicsError, svg
    from engine.domains.arts.graphics.tools import GraphicsAnimateTool, GraphicsBrandKitTool

    async def no_browser(*args, **kwargs):
        raise GraphicsError("no browser in tests")

    monkeypatch.setattr(svg.render, "render_with_browser", no_browser)
    logo = tmp_path / "logo.svg"
    logo.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><rect width="100" height="50" '
                    'fill="#C8102E"/></svg>', encoding="utf-8")
    context, _events = _context(services)
    animated = asyncio.run(GraphicsAnimateTool().run({"path": str(logo), "preset": "pop", "formats":
                                                      ["gif", "lottie", "css"], "width": 200, "height": 200,
                                                      "duration_s": 1, "fps": 10}, context))
    assert animated.ok, animated.output
    report = json.loads(animated.output)
    assert report["frames"] == 10 and len(report["files"]) == 3
    with Image.open(context.workspace / "outputs" / "logo_pop.gif") as gif:
        assert gif.n_frames >= 2
    text = asyncio.run(GraphicsAnimateTool().run({"text": "Saldi di primavera", "preset": "words", "formats": ["gif"],
                                                  "width": 320, "height": 180, "duration_s": 1, "fps": 8}, context))
    assert text.ok and json.loads(text.output)["frames"] == 8
    kit = asyncio.run(GraphicsBrandKitTool().run({"name": "Forno Rossi", "logo": str(logo), "colours": [
        {"name": "Rosso", "colour": "#C8102E"}, {"name": "Crema", "colour": "#F5E6C8"}]}, context))
    assert kit.ok, kit.output
    summary = json.loads(kit.output)
    assert {"brand_guidelines.pdf", "palette.ase", "palette.gpl", "logo_mono.svg", "logo_reverse.svg"} <= \
        set(summary["files"])
    assert "#C8102E" in logo.read_text(encoding="utf-8")
