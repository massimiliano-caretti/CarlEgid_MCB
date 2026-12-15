// The notebook kind (CodiCEBook), its "Run cells" switch in the header: the OWNER turns execution on and off for THIS
// notebook (runtime/kernel_switch.py keeps it, off by default for every notebook). Off, nothing runs and nothing is
// loaded: no kernel (Python, Julia, R), no browser worker, no widget comms; notebook_kernel.js disables Run and its
// keys with a hint pointing here. On is his consent for this notebook (his click: no second dialog); off is never
// asked, and a running kernel is shut down at once (notebook_kernel.js switched(): the variables are lost, said so).
// The global settings stay the master switches: with no way to run here (interface.notebook_kernel off and no browser
// kernel, the language's switch off, its kernel missing) the switch is drawn disabled with the engine's reason, which
// names the setting. Drawn only for the owner; nothing is asked of the engine until he clicks it.
(function (root) {
  "use strict";
  var g = root.carlegid && root.carlegid.kernel && typeof root.carlegid.kernel.switch === "function" ? root.carlegid : null;
  var nb = root.CodiCEBook;
  if (!g || !nb) return;                              // the exported page, or no bridge: nothing to switch
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender;
  var TURN_ON = "Turn on to run this CodiCEBook's cells: nothing loads until the first Run";
  var TURN_OFF = "Turn off: nothing runs, and a running kernel is shut down (its variables are lost)";
  var node = null, label = null, said = null, moving = false;

  function report(error) {
    var text = error && error.message ? error.message : String(error || "");
    if (text) nb.toast(text);
  }

  function build() {
    var pill = document.querySelector(".nb-kernel");
    if (!pill) return false;
    node = R.el("button", "nb-switch");
    node.type = "button";
    node.setAttribute("role", "switch");
    node.setAttribute("data-switch", "run");
    var track = node.appendChild(R.el("span", "nb-switch-track"));
    track.setAttribute("aria-hidden", "true");
    track.appendChild(R.el("span", "nb-switch-knob"));
    label = node.appendChild(R.el("span", "nb-switch-label", t("Run cells")));
    said = node.appendChild(R.el("span", "nb-switch-state"));
    said.setAttribute("aria-hidden", "true");
    pill.parentNode.insertBefore(node, pill);
    node.addEventListener("click", flip);
    return true;
  }

  function draw() {
    var kernel = root.CodiCEBookKernel, now = kernel ? kernel.state() : null;
    if (!now || !now.state || !now.state.is_owner) { if (node) node.hidden = true; return; }
    if (!node && !build()) return;
    var on = !!now.armed, can = !!now.control;
    node.hidden = false;
    node.setAttribute("aria-checked", on ? "true" : "false");
    node.classList.toggle("is-on", on);
    node.disabled = moving || (!can && !on);           // on with no way to run: still turned off from here
    node.classList.toggle("is-blocked", !can);
    said.textContent = on ? t("On") : t("Off");
    var title = !can && !on ? (now.why || t("Off")) : on ? t(TURN_OFF) : t(TURN_ON);
    node.title = title;
    node.setAttribute("aria-label", t("Run cells") + ": " + (on ? t("On") : t("Off")) + ". " + title);
    label.textContent = t("Run cells");
  }

  function flip() {
    var kernel = root.CodiCEBookKernel;
    if (moving || !kernel) return;
    var next = !kernel.state().armed;
    moving = true;
    node.setAttribute("aria-busy", "true");
    draw();
    g.kernel.switch(next, nb.model.language).then(function (answer) {
      kernel.switched(!!(answer && answer.on));
    }, report).then(function () {
      moving = false;
      node.removeAttribute("aria-busy");
      draw();
    });
  }

  nb.on("state", draw);
  nb.on("kernel", draw);
})(window);
