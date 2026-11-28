"""
Review round 10, engine/integrations/science_databases: a DTD hidden after a long prolog is refused, a JSON answer of the wrong shape is a
readable ScienceDbError, a malformed Content-Length does not crash the transfer, and the raw answer is saved even
when the chat's downloads folder does not exist yet.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from engine.integrations.science_databases import client
from engine.integrations.science_databases.client import Fetched, ScienceDbError
from engine.integrations.science_databases.sources import parse_atom


def test_dtd_after_a_long_prolog_is_refused():
    data = b'<?xml version="1.0"?>' + b"<!--" + b"x" * 10000 + b"-->" + b'<!DOCTYPE f [<!ENTITY a "b">]><feed/>'
    with pytest.raises(ScienceDbError, match="DTD"):
        parse_atom(data)


@pytest.mark.parametrize("body", [b"[1, 2]", b'"text"', b"42"])
def test_json_of_the_wrong_shape_is_a_science_db_error(body):
    with pytest.raises(ScienceDbError, match="where an object was expected"):
        Fetched("https://example.org", 200, "application/json", body).json_object()


def test_deeply_nested_json_is_a_science_db_error():
    with pytest.raises(ScienceDbError):
        Fetched("https://example.org", 200, "application/json", b"[" * 100000 + b"]" * 100000).json()


def test_malformed_content_length_and_missing_downloads_folder(tmp_path, monkeypatch, public_dns):
    def answer(request: httpx.Request) -> httpx.Response:
        response = httpx.Response(200, content=b'{"ok": true}', headers={"content-type": "application/json"})
        response.headers["content-length"] = "twelve"
        return response

    monkeypatch.setattr(client, "TRANSPORT", httpx.MockTransport(answer))
    client.LIMITER.reset()
    settings = SimpleNamespace(max_download_mb=1, max_confirmed_download_mb=2, timeout_s=5, rate_limits={})
    context = SimpleNamespace(workspace=tmp_path / "chat", restricted=False, interactive=False, conversation_id="c",
                              services=SimpleNamespace(guard=None, permissions=None))
    session = client.Session(context, "science_db", settings)
    try:
        fetched = asyncio.run(session.get("uniprot", "https://rest.uniprot.org/uniprotkb/P01308.json", save="P01308"))
    finally:
        client.LIMITER.reset()
    assert fetched.json_object() == {"ok": True}
    assert fetched.saved is not None and fetched.saved.parent == tmp_path / "chat" / "downloads"
    assert fetched.saved.with_name(fetched.saved.name + ".source.json").is_file()


@pytest.mark.parametrize("table, column", [("gaiadr3.gaia_source", " radial_velocity,"),
                                           ("gaiaedr3.gaia_source", "dr2_radial_velocity AS radial_velocity"),
                                           ("gaiadr2.gaia_source", " radial_velocity,")])
def test_gaia_selects_the_radial_velocity_column_each_table_has(table, column):
    """gaiaedr3.gaia_source has only dr2_radial_velocity: the query failed on it (review 2026-10-29)."""
    from engine.integrations.science_databases.sources import Request, gaia

    queries = []

    class Session:
        settings = SimpleNamespace(max_radius_arcmin=10)

        async def post(self, source, url, save="", extension="", data=None):
            queries.append(data["QUERY"])
            return Fetched(url, 200, "text/csv", b"source_id\n1\n")

    request = Request("search", "", table, "", 10.0, 20.0, 1.0, 5)
    asyncio.run(gaia(Session(), request))
    assert column in queries[0] and (table == "gaiaedr3.gaia_source") == ("dr2_" in queries[0])
