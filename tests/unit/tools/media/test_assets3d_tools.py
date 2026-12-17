"""
find_3d_asset and fetch_3d_asset as tools (engine/tools/media/assets3d.py) and create_3d_scene's side of them
(engine/tools/media/scene3d_assets.py), on the real engine services with Blender faked:
  - registered only while scene3d and assets3d are on; the search runs without asking (read-only), the download
    always asks;
  - keyword-only: offered by a request to find or download 3D models, skies or textures, only while registered,
    never by other requests, never a default or semantic extra;
  - "a realistic horse" drawn as the low-poly Quaternius horse is a gap in the result: structured, with the search
    words, a line that the model may OFFER a search, and find_3d_asset enabled; never searched by itself;
  - a realistic CC BY horse in the person's library is used instead: no gap, and its credit in the answer;
  - through `carlegid mcp-serve`: find_3d_asset when named, fetch_3d_asset only when allow_modifying names it too.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.framework.base import ToolContext
from engine.tools.media.assets3d import FETCH, FIND, FetchAssetTool, FindAssetTool, register_asset_tools
from engine.tools.media.scene3d import Create3DSceneTool, register_scene3d_tool
from tests.unit.formats.scene3d.test_composer_quaternius import _install
from tests.unit.formats.scene3d.test_scene3d_user_library import _entry, _library
from tests.unit.tools.media.test_scene3d_tool import KITS, needs_ffmpeg, on  # noqa: F401  (the `on` fixture)

ASK_WORDS = ["cerca online un modello 3d di cavallo realistico", "download a 3D model of a horse",
             "find an HDRI for the scene", "scarica una texture pbr di legno", "search Sketchfab for a horse",
             "cherche un modèle 3D de cheval", "usa find_3d_asset"]
OTHER_WORDS = ["fammi un video 3d di un cavallo", "crea un modello 3d da stampare", "scarica il file pdf",
               "cerca su internet il meteo di domani", "explain the horse model in chapter 3"]


def _selector(registered: bool):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    tools = {FIND: FindAssetTool(), FETCH: FetchAssetTool()} if registered else {}
    return ToolSelector(SimpleNamespace(get=tools.get), None, "e")


def test_registered_only_while_scene3d_and_assets3d_are_on(services):
    assert services.settings.scene3d.enabled is False and register_asset_tools(services) is False
    assert services.tools.get(FIND) is None
    services.settings.scene3d.enabled = True
    services.settings.assets3d.enabled = False
    assert register_asset_tools(services) is False and services.tools.get(FIND) is None
    services.settings.assets3d.enabled = True
    assert register_asset_tools(services) and register_asset_tools(services)
    assert isinstance(services.tools.get(FIND), FindAssetTool) and isinstance(services.tools.get(FETCH), FetchAssetTool)
    assert services.permissions.policy_for(FIND) == "auto" and services.permissions.policy_for(FETCH) == "ask"
    assert FindAssetTool.read_only and not FetchAssetTool.read_only
    assert FetchAssetTool().permission_plan({"id": "x"}, None).confirms_itself


@pytest.mark.parametrize("request_text", ASK_WORDS)
def test_offered_by_a_request_for_assets_only_while_registered(request_text):
    lowered = request_text.lower()
    assert _selector(True).optional_keyword_tools(lowered) == [FIND, FETCH]
    assert _selector(False).optional_keyword_tools(lowered) == []


@pytest.mark.parametrize("request_text", OTHER_WORDS)
def test_other_requests_never_see_them(request_text):
    assert not {FIND, FETCH} & set(_selector(True).optional_keyword_tools(request_text.lower()))


def test_never_in_the_default_tools_or_a_semantic_extra():
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, CORE_TOOLS, KEYWORD_ONLY_TOOLS
    from engine.tools.framework.catalogue import TOOLS
    from engine.tools.framework.registry import default_tools

    for name in (FIND, FETCH):
        assert name in KEYWORD_ONLY_TOOLS and name not in CORE_TOOLS and name not in CODING_TOOLS
        assert not [spec for _, spec in TOOLS if name in spec]
        assert name not in {tool.name for tool in default_tools()}


def _scene(services, request: str):
    async def emit(event):
        return None

    context = ToolContext(conversation_id="assets3d-scene", model_name="m", services=services, emit=emit)
    context.delegation = SimpleNamespace(request_text=request)
    arguments = {"seconds": 1, "setting": "meadow", "objects": [{"what": "cavallo", "motion": "walk"}]}
    return asyncio.run(Create3DSceneTool().run(arguments, context))


@pytest.fixture
def meadow(services, on, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits",
                        lambda folder=None: set(KITS) | {"setting", "lighting", "objects", "shot", "environment"})
    services.settings.scene3d.assets_dir = _install(tmp_path)
    services.settings.assets3d.library_dir = str(tmp_path / "no_library")
    register_scene3d_tool(services)
    register_asset_tools(services)
    return tmp_path


@needs_ffmpeg
def test_a_realistic_horse_from_the_low_poly_pack_is_a_gap_to_offer(services, meadow):
    result = _scene(services, "fammi un video 3d di un cavallo realistico che cammina in un prato")
    assert result.ok, result.output
    [gap] = result.structured["gaps"]
    assert gap["reason"] == "stylized" and gap["query"] == "horse" and gap["animated"]
    assert "Quaternius" in gap["made_from"]
    assert "Not as asked: " in result.output and "You may OFFER" in result.output
    assert "Do not search or download without their yes" in result.output
    assert result.enable_tools and FIND in result.enable_tools and FETCH not in result.enable_tools
    assert "credits" not in result.structured             # only what is there


@needs_ffmpeg
def test_no_realism_asked_no_gap(services, meadow):
    result = _scene(services, "fammi un video 3d di un cavallo che cammina in un prato")
    assert result.ok and "gaps" not in result.structured and FIND not in (result.enable_tools or [])


@needs_ffmpeg
def test_the_libraries_realistic_horse_is_used_and_credited(services, meadow):
    services.settings.assets3d.library_dir = _library(meadow, {"sketchfab_abc": _entry()})
    result = _scene(services, "fammi un video 3d di un cavallo realistico che cammina in un prato")
    assert result.ok, result.output
    assert "gaps" not in result.structured
    [credit] = result.structured["credits"]
    assert credit["attribution"] and credit["author"] == "Author B"
    assert "Credit (required, also in the video's metadata" in result.output
    assert "\"Realistic Horse\" by Author B" in result.output and "CC BY 4.0" in result.output


def test_through_mcp_serve_fetch_needs_allow_modifying(services):
    from engine.integrations.mcp_server import exposed_tools

    services.settings.scene3d.enabled = True
    register_asset_tools(services)
    serve = services.settings.integrations.setdefault("mcp_serve", {})
    serve["tools"] = [FIND, FETCH]
    assert set(exposed_tools(services)) == {FIND}
    serve["allow_modifying"] = [FETCH]
    assert set(exposed_tools(services)) == {FIND, FETCH}
    assert set(exposed_tools(services, read_only=True)) == {FIND}
