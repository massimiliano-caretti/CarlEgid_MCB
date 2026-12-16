// The code kind: Copy puts the file as written (JSON island carlegid-source: {path, code}) on the clipboard; when the
// clipboard is not allowed (a sandboxed frame), the code is selected so Ctrl+C / Cmd+C copies it. The button's words
// are in the page's language (applice_kit.js, the #carlegid-texts island). A click on a line's number links to it:
// #L10 (or #L10-L14) in the address marks the lines and scrolls to them.
// Run and Preview (kinds/code.py): nothing runs before a press; without the local Pyodide, Run stays off and says why.
(function () {
  "use strict";
  var Kit = window.CarlEgidKit;
  var t = Kit ? Kit.t : function (text) { return text; };
  var island = document.getElementById("carlegid-source");
  var source = JSON.parse((island && island.textContent) || "{}");
  var button = document.querySelector("[data-action=copy]");
  var code = document.querySelector("pre.lines code");
  if (Kit) Kit.translate(document);

  function said(text) {
    button.textContent = t(text);
    setTimeout(function () { button.textContent = t("Copy"); }, 1500);
  }

  function select() {
    var range = document.createRange();
    range.selectNodeContents(code);
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    said("Selected");
  }

  // Run / Preview: assets/code_run.js loads at the first press (main.code[data-run]); Run off when the bridge says so
  var main = document.querySelector("main.code"), g = window.carlegid, loading = null;
  function runKit() {
    return window.CarlEgidCodeRun ? Promise.resolve(window.CarlEgidCodeRun) : loading || (loading = new Promise(function (ok, no) {
      var script = document.createElement("script"), src = main.getAttribute("data-run");
      if (!src) { no(); return; }
      script.src = src;
      script.onload = function () { if (window.CarlEgidCodeRun) ok(window.CarlEgidCodeRun); else no(); };
      script.onerror = function () { loading = null; no(); };
      document.head.appendChild(script);
    }));
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-action=run],[data-action=preview]"), function (tool) {
    tool.addEventListener("click", function () { runKit().then(function (R) { R.press(tool, main, source); }, function () {}); });
  });
  var runTool = document.querySelector("[data-action=run]");
  if (runTool && g && g.run && g.run.state) {
    g.run.state().then(function (state) {
      state = state || {};
      if (state.on === false) runTool.hidden = true;
      else if (state.python === false && runTool.getAttribute("data-runner") === "python") {
        runTool.setAttribute("aria-disabled", "true");
        runTool.title = t("Python is not installed here yet");
      }
    }, function () {});
  }

  if (!button || !code) return;
  function lines() { return code.querySelectorAll(".line"); }
  function mark() {
    var found = /^#L(\d+)(?:-L?(\d+))?$/.exec(window.location.hash || ""), all = lines();
    Array.prototype.forEach.call(all, function (line) { line.classList.remove("hl"); });
    if (!found) return;
    var first = Number(found[1]), last = Number(found[2] || found[1]);
    for (var n = Math.min(first, last); n <= Math.max(first, last) && n <= all.length; n++) all[n - 1].classList.add("hl");
    if (all[first - 1]) all[first - 1].scrollIntoView({ block: "center" });
  }
  code.addEventListener("click", function (event) {
    var line = event.target.closest && event.target.closest(".line");
    if (!line || event.clientX - line.getBoundingClientRect().left > parseFloat(getComputedStyle(line, "::before").width) + 8) return;
    var n = Array.prototype.indexOf.call(lines(), line) + 1;
    var anchor = /^#L(\d+)/.exec(window.location.hash || "");
    var hash = event.shiftKey && anchor ? "#L" + anchor[1] + "-L" + n : "#L" + n;
    try { history.replaceState(null, "", hash); } catch (error) { window.location.hash = hash; }
    mark();
  });
  window.addEventListener("hashchange", mark);
  mark();
  button.addEventListener("click", function () {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(source.code || "").then(function () { said("Copied"); }, select);
    } else {
      select();
    }
  });
})();
