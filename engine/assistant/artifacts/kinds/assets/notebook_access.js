// The notebook kind (CodiCEBook), what the OWNER opened to this notebook's kernel, always in the header: the network
// (closed by default) and one folder it reads, read-only. Opening either is decided in the interface's own dialogs
// (carlegid.kernel.network / folder: the page only asks for the dialog, never decides nor names a path; the engine
// checks it again, runtime/kernel_access.py); closing is one click here, a second one when it shuts down the kernel
// that uses it. The run bar's disclaimer says what is open. Drawn from notebook_kernel.js's "kernel" event, only
// for the owner with the switch on.
(function (root) {
  "use strict";
  var g = root.carlegid && root.carlegid.kernel ? root.carlegid : null;
  var nb = root.CodiCEBook;
  if (!g || !nb || typeof g.kernel.network !== "function") return;
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender;
  var CLOSED = "Runs on this machine only when you click Run: a sandbox with no network and no secrets, its own folder only. A computed value is not a measurement.";
  var OPEN = "Runs on this machine only when you click Run: a sandbox with no secrets, writing only in its own folder. The network is OPEN to this notebook: its code can send data out. A computed value is not a measurement.";
  var READS = "It reads {folder} and never changes it: hidden files and secret-looking names in it cannot be read.";
  var ARMED_MS = 3000;
  var box = null, net = null, folder = null, drop = null, note = null, last = null;

  function button(cls, act) {
    var node = R.el("button", cls);
    node.type = "button";
    node.setAttribute("data-access", act);
    return node;
  }
  function label(node, text, title) {
    node.textContent = text;
    node.setAttribute("aria-label", title);
    node.title = title;
  }
  function report(error) {
    var text = error && error.message ? error.message : String(error || "");
    if (text) nb.toast(text);
  }
  function baseName(path) {
    var parts = String(path).replace(/\/+$/, "").split("/");
    return parts[parts.length - 1] || path;
  }
  function live(now) { return !!(now.kernel && (now.phase === "idle" || now.phase === "busy")); }

  function build() {
    var row = document.querySelector(".nb-top .nb-row");
    box = R.el("div", "nb-access");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", t("What this CodiCEBook may reach"));
    net = box.appendChild(button("nb-net", "network"));
    folder = box.appendChild(button("nb-ro", "folder"));
    drop = box.appendChild(button("nb-ro-drop", "drop"));
    drop.textContent = "×";
    note = box.appendChild(R.el("span", "nb-access-note"));
    note.setAttribute("role", "status");
    var tools = row && row.querySelector(".nb-run");
    if (row) row.insertBefore(box, tools ? tools.nextSibling : null);
    box.addEventListener("click", function (event) {
      var node = event.target.closest("[data-access]");
      if (!node || !last) return;
      var act = node.getAttribute("data-access"), state = last.state || {};
      if (act === "network") {
        if (state.network !== "allowed") { g.kernel.network(true, nb.model.language).then(reload, report); return; }
        confirmIf(node, live(last) && last.kernel.network === "on", function () { g.kernel.network(false).then(reload, report); });
      } else if (act === "folder") {
        confirmIf(node, live(last) && !!last.kernel.ro_folder, function () { g.kernel.folder(true).then(reload, report); });
      } else if (act === "drop") {
        confirmIf(node, live(last) && !!last.kernel.ro_folder, function () { g.kernel.folder(false).then(reload, report); });
      }
    });
  }

  // a change that shuts down the running kernel asks for a second click
  function confirmIf(node, needed, act) {
    if (!needed || node.classList.contains("is-armed")) { node.classList.remove("is-armed"); act(); return; }
    var before = node.textContent;
    node.classList.add("is-armed");
    node.textContent = t("Click again: the kernel shuts down");
    setTimeout(function () { if (node.classList.contains("is-armed")) { node.classList.remove("is-armed"); node.textContent = before; } }, ARMED_MS);
  }
  function reload() { return root.CodiCEBookKernel && root.CodiCEBookKernel.reload ? root.CodiCEBookKernel.reload() : null; }

  function draw(now) {
    last = now;
    if (!now || !now.control) return;
    if (now.where === "browser") { if (box) box.hidden = true; return; }     // the browser kernel reaches none of it
    if (!box) build();
    box.hidden = false;
    var state = now.state || {}, allowed = state.network === "allowed", chosen = String(state.ro_folder || "");
    var running = live(now), open = running ? now.kernel.network === "on" : allowed;
    if (!net.classList.contains("is-armed")) {
      label(net, open ? t("Network on") : t("Network off"),
            allowed ? t("Close the network of this CodiCEBook") : t("Open the network to this CodiCEBook"));
    }
    net.classList.toggle("is-open", open);
    if (!folder.classList.contains("is-armed")) {
      label(folder, chosen ? t("Reads {name}", { name: baseName(chosen) }) : t("No folder to read"),
            chosen ? t("Read-only: {path}. Click to choose another folder", { path: chosen }) : t("Choose a folder this CodiCEBook may read, read-only"));
    }
    drop.hidden = !chosen;
    drop.setAttribute("aria-label", t("Remove the folder"));
    drop.title = t("Remove the folder");
    var pending = running && ((now.kernel.network === "on") !== allowed || String(now.kernel.ro_folder || "") !== chosen);
    note.textContent = pending ? t("Applies when the kernel restarts") : "";
    var say = document.querySelector(".nb-run-say");
    if (say && now.armed) say.textContent = t(open ? OPEN : CLOSED) + (chosen ? " " + t(READS, { folder: chosen }) : "");
  }

  nb.on("kernel", draw);
})(window);
