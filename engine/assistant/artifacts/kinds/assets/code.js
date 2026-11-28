// The code kind: Copy puts the file as written (JSON island carlegid-source: {path, code}) on the clipboard; when the
// clipboard is not allowed (a sandboxed frame), the code is selected so Ctrl+C / Cmd+C copies it.
(function () {
  "use strict";
  var island = document.getElementById("carlegid-source");
  var source = JSON.parse((island && island.textContent) || "{}");
  var button = document.querySelector("[data-action=copy]");
  var code = document.querySelector("pre.lines code");

  function said(text) {
    button.textContent = text;
    setTimeout(function () { button.textContent = "Copy"; }, 1500);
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
