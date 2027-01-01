"""
A long chat in headless Chromium (PERF-7: interface/js/components/chat_view.js draws the latest turns at once and the
older ones in short time slices above them; the buttons under an older turn and the colours of its code wait until it
nears the view, components/near_view.js), on the real index.html markup and stylesheets served statically. Checked on
a 1,000-message chat with code, tool calls, an artifact card, edited messages and several days:
  - the latest turns are on screen at once, at the bottom; every turn arrives, once, in order;
  - scroll anchor: what the person reads does not move while the older turns arrive (at the bottom, or scrolled up);
  - the text of every turn is in the page as soon as the chat is drawn: the browser's find (window.find, as Ctrl+F),
    a selection across turns and its copy, the chat search (its marks survive the colours of the code added later);
  - accessibility: the day lines are separators with their label; an older turn's buttons, with their labels, are
    there once it nears the view, or is hovered or focused, and its row keeps its height meanwhile;
  - edit, regenerate and branch actions, the artifact card of an old turn, every code block coloured in the end;
  - streaming at the end stays at the bottom; Stop works; a redraw while the older turns arrive leaves one chat;
  - a short chat is drawn at once, buttons included, as before.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_app_shell import INTERFACE, SETUP, _body_and_links, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

HELPERS = r"""
window.__lc = (() => {
  const frame = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 0))));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const at = (turn) => new Date(Date.UTC(2026, 10, 1 + Math.floor(turn / 12), 9 + (turn % 12), 0)).toISOString();
  const CODE = (turn) => "```python\ndef unique_code_" + turn + "(items):\n    return [item * 2 for item in items]\n```";
  /** `count` messages: questions, answers (prose, code), tool calls, an artifact, an edited question. */
  function chat(count) {
    const messages = [];
    for (let turn = 0; messages.length < count; turn++) {
      const when = at(turn), add = (m) => messages.push({ id: `m${messages.length}`, created_at: when, ...m });
      add({ role: "user", content: `Question TOKEN-${String(turn).padStart(4, "0")}-Q please`,
        branches: turn === 3 ? { current: 1, total: 2 } : undefined });
      if (turn === 5) {
        add({ role: "assistant", content: "", tool_calls: [{ id: "c5", name: "artifact_publish", arguments: { title: "Old" } }] });
        add({ role: "tool", tool_call_id: "c5", tool_ok: true, content: JSON.stringify({ artifact_id: "old5", title: "Old artifact" }) });
      } else if (turn % 4 === 1) {
        add({ role: "assistant", content: "", tool_calls: [{ id: `r${turn}`, name: "run_shell", arguments: { command: "ls" } }] });
        add({ role: "tool", tool_call_id: `r${turn}`, tool_ok: true, content: "a.txt\nb.txt" });
      }
      add({ role: "assistant", content: `Answer TOKEN-${String(turn).padStart(4, "0")}-A. ` + "Some prose. ".repeat(20)
        + (turn % 3 === 2 ? "\n\n" + CODE(turn) : "") });
    }
    while (messages[messages.length - 1].role !== "assistant") messages.pop();
    return messages.slice(0, count);
  }
  return { frame, sleep, chat };
})();
"""

SCENARIO = r"""
async () => {
  const { frame, sleep, chat } = window.__lc;
  const { ChatView, EAGER_MESSAGES } = await import("/js/components/chat_view.js");
  const { ChatSearch } = await import("/js/components/chat_search.js");
  const { appState } = await import("/js/state/app_state.js");
  appState.set({ currentConversation: { id: "c1" } });
  const calls = { stop: 0, branch: [], edit: 0, regenerate: 0 };
  const noop = () => {};
  const context = { client: { withToken: (u) => u, url: (u) => u, fileUrl: () => "", variants: async () => null,
    request: async () => ({}) }, avatarUrl: "assets/carlegid.svg", onOpenCanvas: noop, onOpenPreview: noop,
    onImageClick: noop, onRegenerate: () => calls.regenerate++, onContinue: noop, onRate: noop, onSpeak: noop,
    onDelete: noop, onSelectBranch: (id, n) => calls.branch.push([id, n]), onStop: () => calls.stop++ };
  const view = new ChatView(context, { onSuggestion: noop, onEditMessage: () => calls.edit++ });
  const scroller = view.scroller, column = view.column;
  const fromBottom = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
  const users = () => [...column.querySelectorAll(".turn-user")].map((n) => n.dataset.messageId);
  const turnOf = (token) => [...column.querySelectorAll(".turn")].find((n) => n.textContent.includes(token));
  const labels = (turn) => [...turn.querySelectorAll(".message-actions button")].map((b) => b.getAttribute("aria-label"));
  const out = { eager: EAGER_MESSAGES };
  const messages = chat(1000);
  const expectedUsers = messages.filter((m) => m.role === "user").map((m) => m.id);

  // 1. first view, anchored at the bottom while the older turns arrive
  view.renderMessages(messages);
  out.syncUsers = users().length;
  await frame();
  const last = column.lastElementChild;
  out.firstBottom = fromBottom();
  const lastBottom = last.getBoundingClientRect().bottom;
  await view.drawn;
  await frame();
  out.anchorMoved = Math.abs(last.getBoundingClientRect().bottom - lastBottom);
  out.endBottom = fromBottom();
  out.order = JSON.stringify(users()) === JSON.stringify(expectedUsers);
  out.turns = column.querySelectorAll(".turn").length;

  // 2. the text is in the page: find (Ctrl+F), a selection across turns and its copy
  getSelection().removeAllRanges();
  out.findQuestion = window.find("TOKEN-0007-Q");
  out.findInTurn = Boolean(getSelection().anchorNode && turnOf("TOKEN-0007-Q")?.contains(getSelection().anchorNode));
  getSelection().removeAllRanges();
  out.findCode = window.find("unique_code_2(");
  const range = document.createRange();
  range.setStartBefore(turnOf("TOKEN-0000-Q"));
  range.setEndAfter(turnOf("TOKEN-0002-A"));
  getSelection().removeAllRanges();
  getSelection().addRange(range);
  const selected = String(getSelection());
  out.selection = ["TOKEN-0000-Q", "TOKEN-0000-A", "TOKEN-0001-Q", "TOKEN-0002-A"].every((t) => selected.includes(t));
  let copied = "";
  document.addEventListener("copy", () => { copied = String(getSelection()); }, { once: true });
  document.execCommand("copy");
  out.copy = copied.includes("TOKEN-0000-Q") && copied.includes("TOKEN-0002-A");
  getSelection().removeAllRanges();

  // 3. accessibility: day lines, and the buttons of an older turn (lazy, the row's height kept)
  const dividers = [...column.querySelectorAll(".day-divider")];
  const days = new Set(messages.filter((m) => m.role !== "tool").map((m) => new Date(m.created_at).toDateString()));
  out.dividers = [dividers.length, days.size - 1];
  out.dividerRoles = dividers.every((d) => d.getAttribute("role") === "separator" && d.getAttribute("aria-label") === d.textContent);
  scroller.scrollTop = scroller.scrollHeight;            // at the bottom: the oldest turns are far away
  await frame();
  const old = turnOf("TOKEN-0010-A"), oldRow = old.querySelector(".message-actions");
  out.oldBefore = { empty: oldRow.children.length === 0, later: oldRow.classList.contains("actions-later"), height: oldRow.offsetHeight };
  view.unstick();
  old.scrollIntoView({ block: "center" });
  await frame(); await frame();
  out.oldAfter = { labels: labels(old), height: oldRow.offsetHeight };
  const focused = turnOf("TOKEN-0100-Q");
  focused.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
  out.focusBuilt = labels(focused);
  const branched = turnOf("TOKEN-0003-Q");
  branched.dispatchEvent(new PointerEvent("pointerenter"));
  out.branchLabels = labels(branched);
  branched.querySelector(".variant-switcher button:last-child").click();
  out.branchCalls = calls.branch;
  out.branchId = branched.dataset.messageId;
  out.artifactCard = Boolean(turnOf("TOKEN-0005-A")?.querySelector(".artifact-card[data-artifact-id='old5']")
    || [...column.querySelectorAll(".artifact-card[data-artifact-id='old5']")].length);

  // 4. the latest turns: their buttons at once (edit, regenerate)
  const turns = [...column.querySelectorAll(".turn")];
  const lastAnswer = turns[turns.length - 1], lastQuestion = turns[turns.length - 2];
  out.lastLabels = labels(lastAnswer);
  out.lastQuestionLabels = labels(lastQuestion);
  out.latestLater = column.querySelectorAll(".turn:nth-last-child(-n+6) .actions-later:empty").length;

  // 5. the chat search: the code of an old turn not coloured yet is coloured first, so its marks survive (the
  // colouring slowed down here: the oldest blocks are surely still waiting when the search runs)
  const highlight = window.hljs.highlight;
  window.hljs.highlight = (...args) => {
    const end = performance.now() + 2;
    while (performance.now() < end);
    return highlight.apply(window.hljs, args);
  };
  view.renderMessages(messages);
  await view.drawn;
  const waiting = column.querySelector("code[data-hl-later]");
  out.pendingAtSearch = Boolean(waiting);
  const search = new ChatSearch(column);
  search.search(waiting?.textContent.match(/unique_code_\d+/)?.[0] || "unique_code_2");
  out.searchMarks = search.marks.length;
  const markInCode = search.marks.find((m) => waiting?.contains(m));
  window.hljs.highlight = highlight;
  for (let i = 0; i < 100 && column.querySelector("code[data-hl-later]"); i++) await sleep(50);
  await frame();
  out.markSurvives = Boolean(markInCode?.isConnected) && Boolean(waiting.querySelector("[class^='hljs-']"));
  out.allColoured = column.querySelectorAll("code[data-hl-later]").length === 0
    && [...column.querySelectorAll("pre code")].every((code) => code.querySelector("[class^='hljs-']") || !code.textContent.trim());
  search.close();

  // 6. scrolled up while the older turns arrive: the turn being read does not move
  view.renderMessages(messages);
  await frame();
  view.unstick();
  scroller.scrollTop = Math.max(0, scroller.scrollTop - 300);
  await frame();
  const middle = scroller.getBoundingClientRect().top + scroller.clientHeight / 2;
  const reading = [...column.querySelectorAll(".turn")].find((n) => {
    const box = n.getBoundingClientRect();
    return box.top <= middle && box.bottom >= middle;
  }) || column.lastElementChild;
  out.readingFound = Boolean(reading);
  const readingTop = reading.getBoundingClientRect().top;
  await view.drawn;
  await frame();
  out.readingMoved = Math.abs(reading.getBoundingClientRect().top - readingTop);

  // 7. streaming at the end: at the bottom, Stop
  view.scrollToBottom(true);
  view.appendUserTurn({ content: "live question" });
  const live = view.appendAssistantTurn();
  live.setActivity({ phase: "generating" });
  await frame();
  live.activityLine.root.querySelector(".activity-stop").click();
  out.stops = calls.stop;
  const bottoms = [];
  for (let i = 0; i < 12; i++) {
    live.appendToken("A streamed line with some words in it.\n\n".repeat(4));
    await sleep(80);
    await frame();
    bottoms.push(fromBottom());
  }
  out.streamBottom = Math.max(...bottoms);

  // 8. a redraw while the older turns arrive leaves only the new chat; a short chat is drawn at once
  view.renderMessages(chat(1000));
  const short = chat(30);
  view.renderMessages(short);
  out.shortSync = users().length === short.filter((m) => m.role === "user").length;
  out.shortLater = column.querySelectorAll(".actions-later").length;
  await view.drawn;
  await sleep(300);
  out.afterRedraw = users().length === short.filter((m) => m.role === "user").length;
  return out;
}
"""


@pytest.fixture(scope="module")
def long_chat():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            page.evaluate("() => { try { localStorage.clear(); } catch (_) {} }")
            page.evaluate(SETUP, list(_body_and_links()))
            page.evaluate("""async () => {
              const script = Object.assign(document.createElement("script"), { src: "/vendor/highlight.min.js" });
              document.head.append(script);
              await new Promise((resolve) => { script.onload = resolve; script.onerror = resolve; });
            }""")
            page.evaluate(HELPERS)
            result = page.evaluate(SCENARIO)
            result["errors"] = errors
            browser.close()
    finally:
        server.shutdown()
    return result


def test_the_latest_turns_come_first_at_the_bottom_and_every_turn_arrives_once_in_order(long_chat):
    assert 0 < long_chat["syncUsers"] < 300                # the latest turns only, at once
    assert long_chat["firstBottom"] < 2 and long_chat["endBottom"] < 2
    assert long_chat["order"]
    assert long_chat["errors"] == []


def test_what_is_read_does_not_move_while_the_older_turns_arrive(long_chat):
    assert long_chat["anchorMoved"] <= 1                   # stuck to the bottom
    assert long_chat["readingMoved"] <= 1                  # scrolled up


def test_the_text_of_old_turns_is_in_the_page_for_find_selection_copy_and_search(long_chat):
    assert long_chat["findQuestion"] and long_chat["findInTurn"] and long_chat["findCode"]
    assert long_chat["selection"] and long_chat["copy"]
    assert long_chat["pendingAtSearch"] and long_chat["searchMarks"] >= 1 and long_chat["markSurvives"]


def test_day_lines_are_separators_and_old_buttons_arrive_with_their_labels(long_chat):
    count, expected = long_chat["dividers"]
    assert count == expected > 10 and long_chat["dividerRoles"]
    before, after = long_chat["oldBefore"], long_chat["oldAfter"]
    assert before["empty"] and before["later"] and before["height"] == 30
    assert "Copy the answer" in after["labels"] and "Regenerate the answer" not in after["labels"]
    assert after["height"] == before["height"]             # the row kept its height: nothing moved
    assert "Copy" in long_chat["focusBuilt"]               # the keyboard got there first


def test_edit_regenerate_branch_and_artifact_actions(long_chat):
    assert "Regenerate the answer" in long_chat["lastLabels"] and "Copy the answer" in long_chat["lastLabels"]
    assert "Edit and resend" in long_chat["lastQuestionLabels"]
    assert long_chat["latestLater"] == 0
    assert "Next version" in long_chat["branchLabels"] and long_chat["branchCalls"] == [[long_chat["branchId"], 2]]
    assert long_chat["artifactCard"]


def test_every_code_block_is_coloured_in_the_end(long_chat):
    assert long_chat["allColoured"]


def test_streaming_stays_at_the_bottom_and_stop_works(long_chat):
    assert long_chat["streamBottom"] < 2
    assert long_chat["stops"] == 1


def test_a_redraw_leaves_one_chat_and_a_short_chat_is_drawn_at_once(long_chat):
    assert long_chat["shortSync"] and long_chat["shortLater"] == 0
    assert long_chat["afterRedraw"]


def test_the_message_box_stays_in_view_at_every_width():
    """A chat much taller than the screen scrolls inside its own area, on a phone (where the app is a column) too."""
    links = "".join(f"<style>{(INTERFACE / 'css' / name).read_text(encoding='utf-8')}</style>"
                    for name in ("layout.css", "chat.css", "composer.css", "media.css", "shell.css"))
    page_html = (f'{links}<div class="app"><main class="main"><header class="topbar">t</header>'
                 '<div class="chat-scroll" id="chat-scroll"><div class="chat-column"><div style="height:4000px">x</div></div></div>'
                 '<footer class="composer-area"><div id="composer">box</div></footer></main></div>')
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        try:
            page = browser.new_page()
            page.set_content(page_html)
            for width in (1600, 860, 420):
                page.set_viewport_size({"width": width, "height": 850})
                bottom, scrolls = page.evaluate("() => [document.getElementById('composer').getBoundingClientRect().bottom, "
                                                "document.getElementById('chat-scroll').scrollHeight > 4000]")
                assert bottom <= 850 and scrolls, (width, bottom)
        finally:
            browser.close()


def test_an_open_more_section_never_hides_the_chat_list():
    """On a low window the More section scrolls and the chats keep about four rows (seen live: half a row was left)."""
    body, links = _body_and_links()
    styles = "".join(f"<style>{(INTERFACE / 'css' / name).read_text(encoding='utf-8')}</style>"
                     for name in ("layout.css", "sidebar.css", "shell.css"))
    rows = "".join(f'<div style="height:32px">Chat {i}</div>' for i in range(40))
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        try:
            page = browser.new_page()
            page.route("**/*", lambda route: route.abort())
            page.set_content(f"{styles}{body}")
            page.evaluate("""(rows) => {
              document.getElementById('conversation-list').innerHTML = rows;
              for (const node of document.querySelectorAll('#sidebar-more-list, #sidebar-more-list *')) node.hidden = false;
            }""", rows)
            for height, least in ((950, 200), (850, 200), (680, 150)):
                page.set_viewport_size({"width": 1400, "height": height})
                chats, more, more_all, foot = page.evaluate("""() => {
                  const more = document.getElementById('sidebar-more-list');
                  return [document.querySelector('nav.conversation-list').clientHeight, more.clientHeight, more.scrollHeight,
                          document.querySelector('.sidebar-footer').getBoundingClientRect().bottom];
                }""")
                assert chats >= least and 60 <= more < more_all and foot <= height, (height, chats, more, more_all, foot)
        finally:
            browser.close()
