"""A notice never covers the buttons of an open dialog (dialogs.css): in a low window the notices, at the bottom of the
page, sat on the second row of a permission dialog's buttons. With no dialog they stay at the bottom."""

from __future__ import annotations

import pytest

from tests.interface.test_appearance_browser import _open, site  # noqa: F401 - the page's fixture

pytest.importorskip("playwright.sync_api")

SHOW = """async () => {
  const { openDialog } = await import("/js/components/dialog.js");
  const { showToast } = await import("/js/components/toast.js");
  const box = (node) => { const r = node.getBoundingClientRect(); return { top: r.top, bottom: r.bottom }; };
  document.getElementById("dialog-layer").replaceChildren();
  showToast("The connection to a program was lost, trying again", { error: true });
  const toast = document.querySelector(".toast-layer .toast");
  const alone = box(toast);
  openDialog({ title: "Permission" });
  const dialog = document.querySelector("#dialog-layer .dialog") || document.getElementById("dialog-layer").firstElementChild;
  const body = document.createElement("div"); body.style.height = "900px"; dialog.append(body);
  const row = document.createElement("div"); row.style.cssText = "position:sticky;bottom:0;display:flex;justify-content:center";
  const button = document.createElement("button"); button.id = "probe"; button.textContent = "Allow for this chat";
  row.append(button); dialog.append(row);
  await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  const r = button.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return { height: innerHeight, alone, open: box(toast), hit: hit && hit.id };
}"""


def test_the_notices_leave_the_bottom_while_a_dialog_is_open(site):  # noqa: F811
    context, page = _open(site, {"theme": "dark"}, width=900)
    try:
        page.set_viewport_size({"width": 900, "height": 500})
        seen = page.evaluate(SHOW)
        assert seen["alone"]["top"] > seen["height"] / 2, seen
        assert seen["open"]["bottom"] < seen["height"] / 2, seen
        assert seen["hit"] == "probe", seen
    finally:
        context.close()
