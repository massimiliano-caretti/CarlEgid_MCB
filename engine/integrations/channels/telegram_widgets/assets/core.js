// The part every widget runtime shares (telegram_widgets/compiler.py puts it before the kind's own file). D is the
// AppliCE's data, written by the compiler in a script before this one; D.L its labels in the reader's language.
// Only text is ever set (textContent), never HTML; no network, no eval, no Function. A widget has no keyboard and
// no form controls: everything is a tap on a <button> or on a row. The compiler drops these comment lines and the
// indentation (the widget's bytes are counted).
//   h(tag, class, text)  an element      ad(parent, ...)  appends      bt(text, tap, class)  a button
//   ld() / sv(state)     the widget's own state in this message's localStorage, saved only up to 1024 bytes
//   nav(page, pages, go) the "‹ 2 / 5 ›" row (nothing scrolls in a widget: long lists go page by page)
//   fm(template, values) "{n} of {total}" filled in
var W = window.TelegramWidget, R = document.querySelector("#r"), L = D.L || {};
function h(t, c, x) {
  var e = document.createElement(t);
  if (c) e.className = c;
  if (x != null) e.textContent = String(x);
  return e;
}
function ad(p) {
  for (var i = 1; i < arguments.length; i++) if (arguments[i]) p.appendChild(arguments[i]);
  return p;
}
function bt(x, f, c) {
  var b = h("button", c, x);
  b.addEventListener("click", f);
  return b;
}
function ld() {
  try { return JSON.parse(localStorage.getItem("s")) || {}; } catch (e) { return {}; }
}
function sv(s) {
  try {
    var j = JSON.stringify(s);
    if (new TextEncoder().encode(j).length <= 1024) localStorage.setItem("s", j);
  } catch (e) {}
}
function fm(s, o) {
  return String(s || "").replace(/\{(\w+)\}/g, function (m, k) { return o.hasOwnProperty(k) ? o[k] : m; });
}
function nav(p, n, go) {
  if (n < 2) return null;
  var a = bt("‹", function () { go(p - 1); }), b = bt("›", function () { go(p + 1); });
  a.disabled = p < 1;
  b.disabled = p >= n - 1;
  return ad(h("div", "w"), a, h("span", "m", (p + 1) + " / " + n), b);
}
function pages(n, size) { return Math.max(1, Math.ceil(n / size)); }
function clr() { R.innerHTML = ""; }
function done() { if (W && typeof W.ready === "function") W.ready(); }
