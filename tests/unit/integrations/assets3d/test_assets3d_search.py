"""
find_3d_asset's search (engine/integrations/assets3d/catalogues.py, client.py) on the catalogues' recorded answers,
no network:
  - Poly Haven and ambientCG are CC0, with their pages, previews and sizes; Sketchfab gives only downloadable CC0 and
    CC BY models (a Standard-licence or non-downloadable model never appears), with author, licence URL, size, faces,
    animation and an estimated fidelity;
  - ranking: what holds the query's words first, CC0 before CC BY, then the better match, animated when asked,
    realistic when asked; cc0_only drops CC BY; a download over the size cap is dropped;
  - Sketchfab is searched only when the owner turned it on; a catalogue that fails is a note, the others answer;
  - the same search within the cache time asks nobody; a candidate shown is remembered for fetch_3d_asset.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from engine.core.settings import Assets3DSettings
from engine.integrations.assets3d import catalogues, client
from tests.unit.integrations.assets3d.fakes import SKETCHFAB_UID, Catalogues, fixture, sketchfab_answer


@pytest.fixture
def network(monkeypatch, public_dns):
    fake = Catalogues()
    monkeypatch.setattr(client, "TRANSPORT", httpx.MockTransport(fake))
    client.reset()
    yield fake
    client.reset()


def _context():
    return SimpleNamespace(restricted=False, interactive=True, conversation_id="c", workspace=None, services=None)


def test_polyhaven_and_ambientcg_are_cc0_with_their_pages():
    models = catalogues.polyhaven(fixture("polyhaven_models.json"), "model")
    chair = next(c for c in models if c["id"] == "polyhaven:ArmChair_01")
    assert chair["licence"] == catalogues.CC0 and chair["page"] == "https://polyhaven.com/a/ArmChair_01"
    assert chair["fidelity"] == "realistic" and chair["polycount"] == 5626 and chair["preview"].startswith("https://")
    assert chair["author"] == "Author P0" and chair["format"] == "gltf" and chair["size_bytes"] is None
    textures = catalogues.ambientcg(fixture("ambientcg_wood_floor.json"), "texture")
    assert textures and all(t["licence"]["attribution"] is False and t["format"] == "zip" for t in textures)
    first = textures[0]
    assert first["id"] == "ambientcg:WoodFloor051" and first["size_bytes"] == 5104319
    assert first["download"] == "https://ambientcg.com/get?file=WoodFloor051_1K-JPG.zip"
    assert catalogues.ambientcg(fixture("ambientcg_wood_floor.json"), "hdri") == []


def test_sketchfab_only_downloadable_cc0_and_cc_by():
    found = catalogues.sketchfab(sketchfab_answer())
    names = {c["name"]: c for c in found}
    assert "Armored horse" not in names                                    # Standard licence, not downloadable
    assert names["Armor for Man and Horse"]["licence"] == catalogues.CC0
    horse = names["Realistic Horse (walk, gallop)"]
    assert horse["licence"] == catalogues.CC_BY and horse["licence"]["url"].endswith("/licenses/by/4.0/")
    assert horse["animated"] and horse["fidelity"] == "realistic" and horse["format"] == "glb"
    assert horse["author"] == "Author B" and horse["author_url"] == "https://sketchfab.com/authorb"
    restricted = sketchfab_answer()
    for model in restricted["results"]:
        model["license"] = {"uid": "bbfe3f7dbcdd4122b966b85b9786a989", "label": "CC Attribution-NonCommercial"}
    assert catalogues.sketchfab(restricted) == []                         # NonCommercial: never offered


def test_ranking_cc0_first_then_match_then_animation_and_realism():
    found = catalogues.sketchfab(sketchfab_answer())
    ranked = catalogues.rank(found, "horse", animated=True, realistic=True)
    assert [c["licence"]["attribution"] for c in ranked] == sorted(c["licence"]["attribution"] for c in ranked)
    assert ranked[0]["name"] == "Armor for Man and Horse"                  # CC0 and every word of the query
    by = [c["name"] for c in ranked if c["licence"]["attribution"]]
    assert by[0] == "Realistic Horse (walk, gallop)"                       # animated and realistic first among CC BY
    assert all(not c["licence"]["attribution"] for c in catalogues.rank(found, "horse", cc0_only=True))
    small = catalogues.rank(found, "horse", max_bytes=20_000_000)
    assert all(c["size_bytes"] <= 20_000_000 for c in small)
    assert catalogues.rank(found, "spaceship") == []                       # no word of the query: nothing


def test_search_without_sketchfab_asks_only_the_cc0_catalogues(network):
    settings = Assets3DSettings()
    found, notes = asyncio.run(client.search(_context(), settings, "chair", "model"))
    assert found and all(c["source"] == "polyhaven" for c in found)
    assert not any("sketchfab" in url for url in network.urls())
    assert any("Sketchfab" in note and "off" in note for note in notes)
    assert all(c["query"] == "chair" for c in found) and client.candidate(found[0]["id"]) is not None
    assert all(r.headers["user-agent"] == "carlegid-asset-search" for r in network.requests)


def test_search_with_sketchfab_and_the_cache(network):
    settings = Assets3DSettings(sketchfab=True)
    found, notes = asyncio.run(client.search(_context(), settings, "horse", "model", animated=True, realistic=True))
    assert notes == [] and {c["source"] for c in found} == {"sketchfab"}   # Poly Haven has no horse
    assert found[0]["name"] == "Armor for Man and Horse" and f"sketchfab:{SKETCHFAB_UID}" in {c["id"] for c in found}
    search_request = next(r for r in network.requests if r.url.path == "/v3/search")
    assert dict(search_request.url.params) == {"type": "models", "q": "horse", "downloadable": "true", "count": "24"}
    before = len(network.requests)
    asyncio.run(client.search(_context(), settings, "horse", "model"))
    assert len(network.requests) == before                                 # the same search: from the cache


def test_a_failing_catalogue_is_a_note(network):
    network.fail.add("api.sketchfab.com")
    found, notes = asyncio.run(client.search(_context(), Assets3DSettings(sketchfab=True), "chair", "model"))
    assert found and notes == ["Sketchfab: sketchfab answered HTTP 504"]


def test_textures_come_from_both_cc0_catalogues(network):
    found, _ = asyncio.run(client.search(_context(), Assets3DSettings(), "wood floor", "texture"))
    assert {c["source"] for c in found} == {"ambientcg"}                   # the recorded Poly Haven list has models only
    assert any(r.url.host == "ambientcg.com" and r.url.params.get("type") == "Material" for r in network.requests)
