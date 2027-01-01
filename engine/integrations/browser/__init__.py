"""
Browser agent: a real browser driven by the `browser` tool (engine/tools/web/browser.py).

  safety.py    what needs the user's explicit confirmation (submit / send / buy / pay / book / delete / log in /
               account changes, multilingual), sensitive fields (passwords, payment cards, IBAN, one-time codes),
               the per-domain allow/deny list, the private-network block and the WEB button for the browser
  backend.py   page model (Element, PageSnapshot), the abstract BrowserPage, the Playwright implementation
  detection.py Playwright and the browser build it expects, else the installed Chrome (with the note saying why)
  sessions.py  one browser session per chat, closed when idle, when the chat is deleted and at engine shutdown
  pane_feed.py, pane_actions.py, pane_page.py   the browser pane beside the chat (UNS-26): the steps and pictures of a
               chat's browser, the user's own address bar / take over / input, the DevTools pictures and input;
               loaded on the first browser step or the first open of the pane
"""
