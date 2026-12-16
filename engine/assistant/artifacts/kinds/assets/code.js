// The code kind: Copy puts the file as written (JSON island carlegid-source: {path, code}) on the clipboard; when the
// clipboard is not allowed (a sandboxed frame), the code is selected so Ctrl+C / Cmd+C copies it. The button's words
// are in the page's language (applice_kit.js, the #carlegid-texts island).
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

  if (!button || !code) return;
  button.addEventListener("click", function () {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(source.code || "").then(function () { said("Copied"); }, select);
    } else {
      select();
    }
  });
})();
