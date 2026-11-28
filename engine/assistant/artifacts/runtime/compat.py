"""
The names a chat assistant's artifacts use, mapped onto window.carlegid, so such a page works unchanged:

  window.claude.complete(prompt)          -> carlegid.ask(prompt)   (the answer's text), only when `ask` is declared
  window.fs.readFile(name, {encoding})    -> carlegid.files.read(name): a Uint8Array, or a string with an encoding,
                                             only when `chat_files` is declared

inject(html, capabilities) puts the script at the start of <head> (the bridge, injected after it, goes before it);
the aliases call window.carlegid only when they are used, so the order does not matter. Nothing is added to a page
that declared neither capability.
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts.runtime import ASK, CHAT_FILES
from engine.assistant.artifacts.runtime.bridge import DOCTYPE, HEAD, HTML

CLAUDE = """if (!window.claude) {
  Object.defineProperty(window, "claude", { value: Object.freeze({
    complete: function (prompt) { return window.carlegid.ask(String(prompt == null ? "" : prompt)); }
  }) });
}
"""
FS = """if (!window.fs) {
  var decode = function (text) {
    var raw = atob(text || ""), bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
    return bytes;
  };
  Object.defineProperty(window, "fs", { value: Object.freeze({
    readFile: function (name, options) {
      var encoding = typeof options === "string" ? options : options && options.encoding;
      return window.carlegid.files.read(name).then(function (file) {
        var bytes = decode(file && file.base64);
        if (!encoding) return bytes;
        var label = String(encoding).toLowerCase() === "utf8" ? "utf-8" : String(encoding);
        return new TextDecoder(label).decode(bytes);
      });
    }
  }) });
}
"""


def declared(capabilities: Any) -> set[str]:
    names = capabilities.keys() if isinstance(capabilities, dict) else capabilities if isinstance(
        capabilities, (list, tuple, set, frozenset)) else ()
    return {str(name) for name in names}


def script(capabilities: Any) -> str:
    names = declared(capabilities)
    code = (CLAUDE if ASK in names else "") + (FS if CHAT_FILES in names else "")
    return f'<script data-carlegid-compat="1">\n(function () {{\n"use strict";\n{code}}})();\n</script>' if code else ""


def inject(html: str, capabilities: Any) -> str:
    tag = script(capabilities)
    if not tag:
        return html
    for pattern in (HEAD, HTML, DOCTYPE):
        found = pattern.search(html)
        if found:
            return html[:found.end()] + tag + html[found.end():]
    return tag + html
