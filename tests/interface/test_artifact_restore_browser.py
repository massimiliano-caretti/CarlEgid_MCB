"""
A reload of the page brings back the artifact open beside the same chat (docs/ARTIFACTS.md §7 "Reload"; live check
2026-12-13), in headless Chromium on the real modules with a fake engine client (skipped without a browser): in its
view (Code, the version picked), from this tab's storage only (no key, no frame address in it, nothing in the address
bar); one gone or no longer open to this account is dropped without a word, and so is the entry when the tab shows
another chat first; closing the panel forgets it.
"""

from __future__ import annotations

import json

import pytest

from tests.interface.test_artifact_access_browser import _serve
from tests.interface.test_composer_plus import _browser

playwright = pytest.importorskip("playwright.sync_api")

SHELL = '<!DOCTYPE html><html><head></head><body></body></html>'

# the shell of the chat, the panel and an engine with one artifact a1 (a2 is gone: 404)
RESTORE_SHELL = r"""
async () => {
  for (const name of ["tokens", "layout", "artifacts", "artifacts_access"]) {
    const link = document.createElement("link");
    link.rel = "stylesheet"; link.href = `/css/${name}.css`;
    await new Promise((resolve) => { link.onload = resolve; link.onerror = resolve; document.head.append(link); });
  }
  document.body.innerHTML = '<div style="display:flex;height:100vh"><main style="flex:1">chat</main>'
    + '<aside id="artifact-panel" class="artifact-panel" hidden></aside></div><div id="dialog-layer"></div><div id="toast-layer"></div>';
  const { appState } = await import("/js/state/app_state.js");
  appState.set({ config: {} });
  const row = (version) => ({ version, created_at: "2026-11-15T09:00:00Z", author: "assistant", label: "" });
  const record = { artifact: { id: "a1", title: "Budget 2026", kind: "page", current_version: 3, is_owner: true,
    url: "/a/a1/", frame_url: "/a/a1/@SECRETKEY123/", view_url: "/a/a1/@SECRETKEY123/" }, versions: [row(3), row(2), row(1)] };
  window.client = { url: (p) => `/none${p}`, authHeaders: () => ({}), withToken: (u) => u,
    async request(path) {
      if (path.includes("/source")) return { path: "index.html", content: "<h1>Budget</h1>" };
      if (path.startsWith("/api/artifacts/a1")) return JSON.parse(JSON.stringify(record));
      throw Object.assign(new Error("Not found"), { status: 404 });
    } };
  window.appState = appState;
  window.restore = await import("/js/components/artifact_restore.js");
  window.viewerModule = await import("/js/components/artifact_viewer.js");
  return true;
}
"""

RESTORE_PROBE = r"""
() => {
  const panel = document.getElementById("artifact-panel");
  return { hidden: panel.hidden, label: panel.querySelector(".artifact-version-label")?.textContent || "",
    code: panel.querySelector('.artifact-segment[aria-checked="true"]')?.textContent || "",
    error: Boolean(panel.querySelector(".error-box")), stored: sessionStorage.getItem("carlegid.artifactOpen"),
    address: location.href };
}
"""


def test_a_reload_brings_back_the_open_artifact_of_the_same_chat():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            page.set_content(SHELL)
            assert page.evaluate(RESTORE_SHELL)
            address = page.evaluate("() => location.href")
            page.evaluate("""async () => { appState.set({ currentConversationId: "c1" });
              const viewer = await viewerModule.openArtifactViewer(client, "a1");
              viewer.setMode("code"); viewer.showVersion(2); }""")
            page.wait_for_timeout(100)
            before = page.evaluate(RESTORE_PROBE)
            assert json.loads(before["stored"]) == {"chat": "c1", "id": "a1", "mode": "code", "version": 2, "fullscreen": False}
            assert "SECRETKEY" not in before["stored"] and "/a/" not in before["stored"]       # no key, no frame address
            assert before["address"] == address                                                 # nothing in the address bar

            page.reload(wait_until="domcontentloaded")                 # the page again: the same tab's storage
            page.set_content(SHELL)
            assert page.evaluate(RESTORE_SHELL)
            page.evaluate("""() => { restore.startRestore((entry) => viewerModule.reopenArtifact(client, entry));
              appState.set({ currentConversationId: "c1" }); }""")
            page.wait_for_timeout(200)
            after = page.evaluate(RESTORE_PROBE)
            assert after["hidden"] is False and after["label"] == "v2 of 3" and after["code"] == "Code", after
            assert after["address"] == address and "SECRETKEY" not in after["address"]

            # closed by the user: forgotten
            page.evaluate("() => document.querySelector('.artifact-tool[aria-label=\"Close\"]').click()")
            assert page.evaluate(RESTORE_PROBE)["stored"] is None

            # gone (or no longer open to this account): nothing shown, nothing said, the entry dropped
            page.evaluate("""() => sessionStorage.setItem("carlegid.artifactOpen", JSON.stringify({ chat: "c1", id: "a2",
              mode: "preview", version: null, fullscreen: false }))""")
            page.reload(wait_until="domcontentloaded")
            page.set_content(SHELL)
            assert page.evaluate(RESTORE_SHELL)
            page.evaluate("""() => { restore.startRestore((entry) => viewerModule.reopenArtifact(client, entry));
              appState.set({ currentConversationId: "c1" }); }""")
            page.wait_for_timeout(200)
            gone = page.evaluate(RESTORE_PROBE)
            assert gone["hidden"] is True and gone["error"] is False and gone["stored"] is None
            assert page.evaluate("() => document.querySelectorAll('#toast-layer .toast').length") == 0

            # the tab shows another chat first: the entry goes, nothing opens
            page.evaluate("""() => sessionStorage.setItem("carlegid.artifactOpen", JSON.stringify({ chat: "c1", id: "a1",
              mode: "preview", version: null, fullscreen: false }))""")
            page.reload(wait_until="domcontentloaded")
            page.set_content(SHELL)
            assert page.evaluate(RESTORE_SHELL)
            page.evaluate("""() => { restore.startRestore((entry) => viewerModule.reopenArtifact(client, entry));
              appState.set({ currentConversationId: "c2" }); appState.set({ currentConversationId: "c1" }); }""")
            page.wait_for_timeout(200)
            other = page.evaluate(RESTORE_PROBE)
            assert other["hidden"] is True and other["stored"] is None
            browser.close()
    finally:
        server.shutdown()
