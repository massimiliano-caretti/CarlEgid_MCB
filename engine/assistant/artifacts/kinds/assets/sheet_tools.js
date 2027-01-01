// The spreadsheet kind, the tools a page loads on their first use (a part of sheet.js, see CarlEgidSheetParts): the
// conditional formatting editor (sheet_cf.js) and the chart panel (sheet_chart_panel.js), with their labels
// (window.CarlEgidDemandTexts) and style sheet, are the file main.sheet's data-tools names
// (a shared file of the version, carlegid-spreadsheet-tools.<sha>.js, edit_kit.on_demand), so a sheet that is only read never downloads
// them; inline in a page exported alone. Pointing at (or focusing) their toolbar buttons starts the download, so the
// panel usually opens at once. Each tool registers on CarlEgidSheetLate: function (ctx, t) {...}.
//   ctx.tools()   a promise, resolved once the tools are in (refused, and asked again next time, when they do not load)
(function (root) {
  "use strict";
  var TOOLS = ["cf", "chart"];
  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var main = document.querySelector("main.sheet"), loading = null, ready = false;
    var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
    function t(label, params) { var own = (root.CarlEgidDemandTexts || {})[lang] || {}; return ctx.t(own[label] || label, params); }
    function arrived() {
      var late = root.CarlEgidSheetLate || [];
      if (!late.length) return false;
      while (late.length) late.shift()(ctx, t);
      ready = true;
      return true;
    }
    ctx.tools = function () {
      if (ready || arrived()) return Promise.resolve();
      if (loading) return loading;
      var src = main.getAttribute("data-tools");
      loading = new Promise(function (done, fail) {
        var script = document.createElement("script");
        function failed() { loading = null; script.remove(); ctx.say(ctx.t("The editing tools did not load: try again")); fail(new Error("tools")); }
        script.onload = function () { if (arrived()) done(); else failed(); };
        script.onerror = failed;
        script.src = src || "";
        if (src) document.head.appendChild(script); else failed();
      });
      return loading;
    };
    TOOLS.forEach(function (name) {
      var stub = ctx.actions[name] = function () {           // replaced by the tool once it is in
        ctx.tools().then(function () { if (ctx.actions[name] !== stub) ctx.actions[name](); }, function () {});
      };
      var button = document.querySelector('[data-act="' + name + '"]');
      if (button) ["pointerenter", "focus"].forEach(function (type) {
        button.addEventListener(type, function () { ctx.tools().catch(function () {}); }, { once: true });
      });
    });
  });
})(window);
