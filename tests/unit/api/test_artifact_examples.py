"""
The example artifacts CarlEgid ships (engine/assistant/artifacts/examples, the artifacts page's Inspiration tab):
every example renders through its kind, the catalogue covers the kinds, the list route gives their sources, the page
route serves only the files a shipped example's render produced (no path traversal, no other name), with a stored
page's sandbox and policy and without the runtime bridge; a list row carries its framed address.
"""

from __future__ import annotations

from engine.assistant.artifacts import examples, kinds
from tests.unit.api.test_artifact_routes import PAGE, _page
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def test_every_example_renders_through_its_kind_and_the_kinds_are_covered():
    assert 10 <= len(examples.EXAMPLES) <= 16
    assert len(examples.BY_NAME) == len(examples.EXAMPLES)
    covered = {example.kind for example in examples.EXAMPLES}
    assert covered == set(kinds.KINDS) | {"page"}
    for example in examples.EXAMPLES:
        assert example.title and example.description.endswith(".")
        files = examples.source(example.name)
        assert files, example.name
        if example.kind != "page":
            assert kinds.kind(example.kind).validate(files) == [], example.name
        page = examples.rendered(example.name)["index.html"].decode("utf-8")
        assert "<html" in page.lower(), example.name


def test_the_list_route_gives_the_examples_with_their_sources(isolated_settings):
    with _client() as client:
        listed = _ok(client.get("/api/artifacts/examples"))["examples"]
        assert [item["name"] for item in listed] == [example.name for example in examples.EXAMPLES]
        timer = next(item for item in listed if item["name"] == "focus_timer")
        assert timer["kind"] == "react" and timer["frame_url"] == "/a/_example/focus_timer/"
        assert [f["path"] for f in timer["files"]] == ["App.jsx"] and "export default" in timer["files"][0]["content"]
        copy = _ok(client.post("/api/artifacts", json={"title": timer["title"], "kind": timer["kind"],
                                                       "files": timer["files"]}))
        assert copy["kind"] == "react"                      # "Use as a base": a copy among the user's own


def test_the_example_page_is_sandboxed_and_serves_only_shipped_files(isolated_settings):
    with _client() as client:
        served = _page(client, "/a/_example/tic_tac_toe/")
        assert served.status_code == 200 and "Tic-tac-toe" in served.text
        assert "data-carlegid-bridge" not in served.text                # no runtime: an example declares nothing
        policy = served.headers["content-security-policy"]
        assert policy.startswith("sandbox allow-scripts") and "allow-same-origin" not in policy
        assert "connect-src 'none'" in policy and "script-src http://testserver/a/_example/tic_tac_toe/ " in policy
        assert served.headers["x-content-type-options"] == "nosniff"
        vendored = _page(client, "/a/_example/focus_timer/_vendor/react.production.min.js")
        assert vendored.status_code == 200 and vendored.headers["content-type"].startswith("text/javascript")
        moved = _page(client, "/a/_example/word_counter")
        assert moved.status_code == 307 and moved.headers["location"] == "/a/_example/word_counter/"
        for bad in ("/a/_example/", "/a/_example/nope/", "/a/_example/tic_tac_toe/../__init__.py",
                    "/a/_example/tic_tac_toe/%2e%2e/__init__.py", "/a/_example/..%2fexamples/__init__.py",
                    "/a/_example/debounce/__init__.py", "/a/_example/__init__.py", "/a/_example/tic_tac_toe/x"):
            assert _page(client, bad).status_code == 404, bad


def test_a_list_row_carries_its_framed_address(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json=PAGE))
        row = _ok(client.get("/api/artifacts"))["artifacts"][0]
        assert row["id"] == created["id"] and row["frame_url"] == row["view_url"]
        assert row["frame_url"].startswith(f"/a/{created['id']}/@") and "share_token" not in row
        assert _page(client, row["frame_url"]).status_code == 200
