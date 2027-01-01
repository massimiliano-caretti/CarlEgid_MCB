// The notebook kind (CodiCEBook), the browser kernel's page side (interface.notebook_browser_kernel, off by default):
// the notebook's Python cells run in the viewer's own browser, on CarlEgid's local Pyodide in the Run panel's
// sandboxed worker (no network, nothing runs on this computer), through carlegid.kernel.browser (the interface's
// artifact_browser_kernel.js; the engine only says whether it is on: runtime/browser_kernel.py).
//
//   CodiCEBookBrowser   the same calls as carlegid.kernel for notebook_kernel.js (open, run, interrupt, close, ack),
//                       which uses it when the browser is the kernel in force; its events come with backend "browser"
//   the switch          "This computer" | "In the browser (Pyodide)" beside the header's kernel, only when both may run
//                       here; switched only while no kernel runs (notebook_kernel.js use())
//   a missing copy      the browser kernel on but Pyodide not on this computer: said under the header, with the command
// Nothing runs on open, ever: a cell runs only from a click or a key, as on the machine.
(function (root) {
  "use strict";
  var g = root.carlegid && root.carlegid.kernel && typeof root.carlegid.kernel.browser === "function" ? root.carlegid : null;
  var nb = root.CodiCEBook;
  if (!g || !nb) return;                              // the exported page, or no bridge: it runs nothing
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender;
  var box = null;

  function call(op, params) { return g.kernel.browser(op, params || {}); }
  root.CodiCEBookBrowser = {
    open: function (options) { return call("open", { language: String((options && options.language) || "python") }); },
    run: function (cellId, code) { return call("exec", { cell_id: String(cellId), code: String(code) }); },
    interrupt: function () { return call("interrupt"); },
    close: function () { return call("close"); },
    ack: function () { return Promise.resolve({ acknowledged: 0 }); }     // nothing kept elsewhere to forget
  };

  function build() {
    var pill = document.querySelector(".nb-kernel");
    box = R.el("div", "nb-where");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", t("Where the cells run"));
    [["machine", t("This computer")], ["browser", t("In the browser (Pyodide)")]].forEach(function (item) {
      var node = R.el("button", "", item[1]);
      node.type = "button";
      node.setAttribute("data-where", item[0]);
      node.setAttribute("data-label", item[1]);
      box.appendChild(node);
    });
    box.addEventListener("click", function (event) {
      var node = event.target.closest("[data-where]");
      if (!node || node.disabled || node.getAttribute("aria-pressed") === "true") return;
      if (root.CodiCEBookKernel) root.CodiCEBookKernel.use(node.getAttribute("data-where"));
    });
    if (pill) pill.parentNode.insertBefore(box, pill.nextSibling);
  }

  function draw(now) {
    if (!now || !now.control || !(now.machine && now.browser)) { if (box) box.hidden = true; return; }
    if (!box) build();
    box.hidden = false;
    var live = now.phase === "idle" || now.phase === "busy" || now.phase === "starting";
    Array.prototype.forEach.call(box.querySelectorAll("button"), function (node) {
      var chosen = node.getAttribute("data-where") === now.where;
      node.setAttribute("aria-pressed", chosen ? "true" : "false");
      node.disabled = live && !chosen;
      node.title = live && !chosen ? t("Shut down the kernel first") : node.getAttribute("data-label");
    });
  }

  nb.on("kernel", draw);
  nb.on("state", function (state) {                   // what a missing piece says, and what to do
    var browser = state && state.browser, page = document.querySelector(".nb");
    if (!browser || !browser.on || browser.ready || !browser.reason || !page || page.querySelector(".nb-missing")) return;
    var note = R.el("div", "nb-bar nb-missing");
    note.setAttribute("role", "note");
    note.appendChild(R.el("span", "", String(browser.reason)));
    page.insertBefore(note, page.querySelector(".nb-layout"));
  });
})(window);
