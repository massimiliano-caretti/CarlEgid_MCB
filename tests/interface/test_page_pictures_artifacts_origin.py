"""
A picture added in a page is drawn on the artifacts origin (docs/ARTIFACTS.md §2), where only the address with the key
opens a file: the whiteboard, the design, the timeline, the deck, the document and a CodiCEBook's large figure, each
opened in Chrome from the real page route. The sources keep the plain address: a key never goes into a version.
"""

from __future__ import annotations

import base64
import json
import re

import pytest

from tests.interface.test_app_shell import _browser
from tests.unit.api.test_artifacts_origin import ORIGIN, _get, _origin_client
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

playwright = pytest.importorskip("playwright.sync_api")

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def _notebook(src: str) -> str:
    output = {"output_type": "display_data", "data": {"text/plain": "<Figure>"},
              "metadata": {"codicebook": {"assets": {"image/png": {"id": "x", "url": src, "bytes": 2_000_000}}}}}
    return json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": [
        {"id": "c1", "cell_type": "code", "source": "plot()", "metadata": {}, "execution_count": 1, "outputs": [output]}]})


# kind -> (its source file, the source naming a picture by its address)
SOURCES = {
    "whiteboard": ("board.json", lambda src: json.dumps({"items": [
        {"id": "p1", "type": "image", "x": 10, "y": 10, "w": 80, "h": 80, "src": src}]})),
    "design": ("design.json", lambda src: json.dumps({"width": 400, "height": 300, "background": "#ffffff", "shapes": [
        {"id": "p1", "type": "image", "x": 10, "y": 10, "w": 80, "h": 80, "src": src}]})),
    "timeline": ("timeline.md", lambda src: "# T\n\n1969-07-20 | Moon | A landing\n"
                 + (f"![the Moon]({src})\n" if src else "") + "1972 | Last | The last one\n"),
    "slides": ("slides.json", lambda src: json.dumps({"slides": [
        {"layout": "image-text", "title": "A", "image": src}]})),
    "document": ("index.md", lambda src: f"# Notes\n\n![A picture]({src})\n"),
    "notebook": ("notebook.ipynb", _notebook),
}


def _made(owner, kind: str) -> tuple[dict, str]:
    """(the AppliCE with one picture of its asset store in its source, the picture's plain address)."""
    path, source = SOURCES[kind]
    made = _ok(owner.post("/api/artifacts", json={"title": kind, "kind": kind,
                                                  "files": [{"path": path, "content": source("")}]}))
    asset = _ok(owner.post(f"/api/artifacts/{made['id']}/assets", files={"file": ("p.png", PNG, "image/png")}))
    updated = _ok(owner.put(f"/api/artifacts/{made['id']}",
                            json={"files": [{"path": path, "content": source(asset["url"])}]}))
    return updated, asset["url"]


def _open(chrome, pages, address: str):
    """(the page, {address of an asset: status}) with every request answered by the engine's artifacts origin."""
    asked: dict[str, int] = {}

    def answer(route):
        url = route.request.url
        served = _get(pages, url.removeprefix(ORIGIN))
        if "/_assets/" in url:
            asked[url.removeprefix(ORIGIN)] = served.status_code
        headers = {name: value for name, value in served.headers.items()
                   if name not in ("content-encoding", "content-length")}
        route.fulfill(status=served.status_code, headers=headers, body=served.content)

    page = chrome.new_page(viewport={"width": 1280, "height": 900})
    page.route("**/*", answer)
    page.goto(ORIGIN + address, wait_until="load")
    return page, asked


DRAWN = """(address) => [...document.querySelectorAll("img, image")]
    .some((node) => (node.getAttribute("src") || node.getAttribute("href")) === address)"""
# a deck's page has the picture helper and the Markdown writer: what the page adds later, and what it saves
LATER = """async (plain) => {
    const add = (src) => { const img = document.createElement("img"); img.src = src; document.body.append(img); return img; };
    const own = add(plain), other = add("/a/another/_assets/x1"), box = document.createElement("div");
    await new Promise((done) => setTimeout(done, 50));
    box.append(own.cloneNode());
    return { own: own.getAttribute("src"), other: other.getAttribute("src"),
             saved: window.CarlEgidMarkdown.fromNode(box).trim() };
}"""


def _check(owner, chrome, pages, kind: str) -> str:
    """"" when the page of `kind` draws its picture and its source keeps the plain address, else what went wrong."""
    made, plain = _made(owner, kind)
    keyed = plain.replace("/_assets/", re.search(r"/@[^/]+/", made["view_url"]).group(0) + "_assets/", 1)
    page, asked = _open(chrome, pages, made["view_url"])
    try:
        for _ in range(50):
            if asked.get(keyed) == 200:
                break
            page.wait_for_timeout(100)
        if asked.get(keyed) != 200 or not page.evaluate(DRAWN, keyed):
            return f"not drawn: {asked}"
        source = _ok(owner.get(f"/api/artifacts/{made['id']}/source"))["content"]
        if plain not in source or "/@" in source:
            return "the source lost the plain address"
        if kind == "slides":
            assert page.evaluate(LATER, plain) == {"own": keyed, "other": "/a/another/_assets/x1", "saved": f"![]({plain})"}
        return ""
    finally:
        page.close()


def test_a_picture_of_the_page_is_drawn_and_its_source_keeps_the_plain_address(isolated_settings):
    with _client() as owner, playwright.sync_playwright() as p:
        chrome, pages = _browser(p), _origin_client(owner.app)
        try:
            assert {kind: problem for kind in SOURCES if (problem := _check(owner, chrome, pages, kind))} == {}
        finally:
            chrome.close()
