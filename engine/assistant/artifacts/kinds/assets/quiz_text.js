// quiz.md as the quiz's editor writes it (assets/quiz_edit.js): the same text as kinds/quiz_text.py to_markdown, so
// what the editor saves reads back the same (a test compares the two writers and parses what this one writes).
//   CarlEgidQuizText.markdown(data)   the data ({title, summary, items, shuffle, time, each}) as quiz.md
//   CarlEgidQuizText.safe(data)       whether every text reads back the same from quiz.md (else quiz.json is saved)
//   CarlEgidQuizText.duration(s)      seconds as quiz.md writes them (10m, 1h, 90s)
(function (root) {
  "use strict";
  var LIST = /^\s*(?:[-*+]|\d+[.)])\s*\[/;
  var SETTING = /^\s*(?:time|shuffle):/i;
  var PAIR = /\s::\s/;
  var ARROW = /\s(?:->|→)\s/;

  function duration(value) {
    if (value % 3600 === 0) return value / 3600 + "h";
    return value % 60 === 0 ? value / 60 + "m" : value + "s";
  }
  function heading(text) { return /#\s*$/.test(text); }
  function safe(data) {
    var summary = data.summary || "";
    if (heading(data.title || "") || /^#/.test(summary) || PAIR.test(summary) || LIST.test(summary) ||
        /^[>=]/.test(summary) || SETTING.test(summary)) return false;
    return data.items.every(function (item) {
      if (item.type === "card") return !heading(item.front) && !LIST.test(item.back) && !/^\s*(#|>|=\s)/.test(item.back) && !PAIR.test(item.back);
      if (heading(item.text)) return false;
      if (item.type === "match") {
        return item.pairs.every(function (pair) {
          return !ARROW.test(" " + pair[0] + " ") && !/^\[/.test(pair[0]) && !PAIR.test("- " + pair[0] + " -> " + pair[1] + " ");
        });
      }
      if (item.type === "order") return item.order.every(function (text) { return !/^\[/.test(text) && !PAIR.test("1. " + text + " "); });
      return true;
    });
  }
  function markdown(data) {
    var lines = data.title ? ["# " + data.title] : [];
    if (data.summary) lines.push("", data.summary);
    var head = [];
    if (data.shuffle) head.push("shuffle: " + data.shuffle);
    if (data.time) head.push("time: " + duration(data.time));
    if (data.each) head.push("time: " + duration(data.each) + " each");
    if (head.length) lines = lines.concat([""], head);
    data.items.forEach(function (item) {
      lines.push("");
      if (item.type === "card") { lines.push("## " + item.front, item.back); return; }
      lines.push("## " + item.text);
      if (item.type === "short") item.accept.forEach(function (a) { lines.push("= " + a); });
      else if (item.type === "match") item.pairs.forEach(function (p) { lines.push("- " + p[0] + " -> " + p[1]); });
      else if (item.type === "order") item.order.forEach(function (text, i) { lines.push((i + 1) + ". " + text); });
      else item.choices.forEach(function (c, i) { lines.push("- [" + (item.answer.indexOf(i) >= 0 ? "x" : " ") + "] " + c); });
      if (item.time) lines.push("time: " + duration(item.time));
      if (item.explain) lines.push("> " + item.explain);
    });
    return lines.join("\n").trim() + "\n";
  }

  root.CarlEgidQuizText = { markdown: markdown, safe: safe, duration: duration };
})(typeof window !== "undefined" ? window : this);
