// The quiz kind's editor (kinds/quiz.py, loaded for the owner or an editor by assets/edit_boot.js, on
// assets/edit_core.js): the title, the summary and the steps — questions with one or several right answers, true or
// false, a short answer typed by the player, flashcards — added, written, reordered (the arrows, Alt+Up / Alt+Down),
// duplicated and deleted, with the explanation shown after the answer and a live preview of the step being written,
// drawn with the player's own look (assets/quiz.css). Saved as quiz.md (quiz_text.py reads it back the same); when a
// text would not read back from Markdown (a card's back that looks like a choice...) as quiz.json.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, t = E.t, el = E.el, given = E.data || {};
  var view = document.querySelector(".qz");
  if (!view) return;
  var MAX_CHOICES = 9, MAX_ACCEPT = 20, MAX_TEXT = 2000;
  var TRUE = t("True"), FALSE = t("False");
  var MODES = [["single", "One right answer"], ["multi", "Several right answers"], ["tf", "True or false"],
               ["short", "Short answer"], ["card", "Flashcard"]];
  var current = 0, trial = { chosen: [], typed: "", checked: false, flipped: false };

  function clean(text) { return String(text || "").split(/\s+/).join(" ").trim().slice(0, MAX_TEXT); }
  function isTF(choices) {
    var low = choices.map(function (c) { return clean(c).toLowerCase(); });
    return low.length === 2 && ((low[0] === TRUE.toLowerCase() && low[1] === FALSE.toLowerCase()) ||
                                (low[0] === "true" && low[1] === "false"));
  }
  function modeOf(item) {
    if (item.type === "card") return "card";
    if (item.type === "short") return "short";
    if (isTF(item.choices)) return "tf";
    return item.answer.length > 1 ? "multi" : "single";
  }
  var start = JSON.parse(JSON.stringify(given.quiz || { title: "", summary: "", items: [] }));
  start.title = start.title || "";
  start.summary = start.summary || "";
  start.items.forEach(function (item) { item.mode = modeOf(item); });

  // ----- the source ------------------------------------------------------------------------------------------------
  function complete(item) {
    if (item.mode === "card") return clean(item.front) && clean(item.back) ? "" : "Write both sides of the card";
    if (!clean(item.text)) return "Write the question";
    if (item.mode === "short") return item.accept.some(function (a) { return clean(a); }) ? "" : "Add at least one accepted answer";
    var kept = item.choices.filter(function (c) { return clean(c); });
    if (kept.length < 2) return "Add at least two choices";
    return item.answer.some(function (i) { return clean(item.choices[i]); }) ? "" : "Mark the right answer";
  }
  function cleaned(model) {
    var items = [];
    model.items.forEach(function (item) {
      if (complete(item)) return;
      if (item.mode === "card") { items.push({ type: "card", front: clean(item.front), back: clean(item.back) }); return; }
      if (item.mode === "short") {
        items.push({ type: "short", text: clean(item.text), explain: clean(item.explain),
                     accept: item.accept.map(clean).filter(Boolean).slice(0, MAX_ACCEPT) });
        return;
      }
      var choices = [], answer = [];
      item.choices.forEach(function (choice, i) {
        if (!clean(choice) || choices.length >= MAX_CHOICES) return;
        if (item.answer.indexOf(i) >= 0) answer.push(choices.length);
        choices.push(clean(choice));
      });
      if (item.mode !== "multi") answer = answer.slice(0, 1);
      items.push({ type: "question", text: clean(item.text), choices: choices, answer: answer, explain: clean(item.explain) });
    });
    return { title: clean(model.title).slice(0, 200), summary: clean(model.summary), items: items };
  }
  var LIST = /^\s*(?:[-*+]|\d+[.)])\s*\[/;
  function heading(text) { return /#\s*$/.test(text); }
  function safe(data) {                                 // every text reads back the same from quiz.md
    if (heading(data.title) || /^#|\s::\s/.test(data.summary) || LIST.test(data.summary) || /^[>=]/.test(data.summary)) return false;
    return data.items.every(function (item) {
      if (item.type === "card") return !heading(item.front) && !LIST.test(item.back) && !/^\s*(#|>|=\s)/.test(item.back) && !/\s::\s/.test(item.back);
      return !heading(item.text);
    });
  }
  function markdown(data) {
    var lines = data.title ? ["# " + data.title] : [];
    if (data.summary) lines.push("", data.summary);
    data.items.forEach(function (item) {
      lines.push("");
      if (item.type === "card") { lines.push("## " + item.front, item.back); return; }
      lines.push("## " + item.text);
      if (item.type === "short") item.accept.forEach(function (a) { lines.push("= " + a); });
      else item.choices.forEach(function (c, i) { lines.push("- [" + (item.answer.indexOf(i) >= 0 ? "x" : " ") + "] " + c); });
      if (item.explain) lines.push("> " + item.explain);
    });
    return lines.join("\n").trim() + "\n";
  }
  var present = (given.files || []).slice();
  function files(model) {
    var data = cleaned(model), out = {};
    if (safe(data)) {
      out["quiz.md"] = markdown(data);
      if (present.indexOf("quiz.json") >= 0) out["quiz.json"] = null;
    } else {
      out["quiz.json"] = JSON.stringify(data, null, 1) + "\n";
      if (present.indexOf("quiz.md") >= 0) out["quiz.md"] = null;
    }
    return out;
  }

  // ----- changes ---------------------------------------------------------------------------------------------------
  function blank(mode) {
    if (mode === "card") return { type: "card", mode: "card", front: "", back: "" };
    if (mode === "short") return { type: "short", mode: "short", text: "", accept: [""], explain: "" };
    if (mode === "tf") return { type: "question", mode: "tf", text: "", choices: [TRUE, FALSE], answer: [0], explain: "" };
    return { type: "question", mode: mode, text: "", choices: ["", "", ""], answer: [], explain: "" };
  }
  function convert(item, mode) {
    var text = item.mode === "card" ? item.front : item.text;
    var answers = item.mode === "card" ? [item.back] : item.mode === "short" ? item.accept.slice()
      : item.answer.map(function (i) { return item.choices[i]; });
    var next = blank(mode);
    if (mode === "card") { next.front = text; next.back = clean(answers.filter(Boolean)[0]); return next; }
    next.text = text;
    if (item.explain) next.explain = item.explain;
    if (mode === "short") { next.accept = answers.filter(function (a) { return clean(a); }); if (!next.accept.length) next.accept = [""]; }
    else if (mode === "single" || mode === "multi") {
      if (item.choices && item.mode !== "tf") { next.choices = item.choices.slice(); next.answer = mode === "single" ? item.answer.slice(0, 1) : item.answer.slice(); }
      else { next.choices = answers.filter(function (a) { return clean(a); }).concat(["", ""]).slice(0, Math.max(3, answers.length + 1)); next.answer = answers.some(Boolean) ? [0] : []; }
    }
    return next;
  }

  // ----- the panel -------------------------------------------------------------------------------------------------
  function draw(host, model, ed) {
    var pane = el("div", "ce-pane"), main = el("div", "qe-main"), side = el("aside", "ce-side qe-side");
    side.setAttribute("aria-label", t("Preview"));
    main.appendChild(ed.field({ label: t("Title"), value: model.title, key: "title", max: 200,
                                onInput: function (v) { model.title = v; ed.changed("title"); } }));
    main.appendChild(ed.area({ label: t("Summary"), value: model.summary, key: "summary", max: MAX_TEXT, rows: 1,
                               onInput: function (v) { model.summary = v; ed.changed("summary"); } }));
    if (!model.items.length) {
      var empty = el("div", "ce-empty");
      empty.appendChild(el("p", "", t("This quiz has no questions yet.")));
      empty.appendChild(adders(ed, model, true));
      main.appendChild(empty);
    }
    var list = el("ol", "qe-list");
    model.items.forEach(function (item, index) { list.appendChild(card(ed, model, item, index)); });
    main.appendChild(list);
    if (model.items.length) main.appendChild(adders(ed, model, false));
    pane.appendChild(main);
    pane.appendChild(side);
    host.appendChild(pane);
    preview(side, model);
  }
  function adders(ed, model, first) {
    var box = el("div", "ce-add");
    var add = ed.button("+ " + t("Add a question"), first ? "ce-primary" : "", function () { insert(ed, model, "single"); });
    if (first) add.setAttribute("data-first", "");
    box.appendChild(add);
    box.appendChild(ed.button("+ " + t("Add a flashcard"), "", function () { insert(ed, model, "card"); }));
    return box;
  }
  function insert(ed, model, mode) {
    model.items.push(blank(mode));
    current = model.items.length - 1;
    ed.changed();
    ed.redraw("i" + current + (mode === "card" ? "-front" : "-text"));
  }
  function move(ed, model, index, delta) {
    var to = index + delta;
    if (to < 0 || to >= model.items.length) return;
    var item = model.items.splice(index, 1)[0];
    model.items.splice(to, 0, item);
    current = to;
    ed.changed();
    ed.redraw("i" + to + "-type");
  }
  function card(ed, model, item, index) {
    var node = el("li", "ce-card qe-card" + (index === current ? " ce-current" : ""));
    node.setAttribute("data-ce-move", "");
    node.ceMove = function (delta) { move(ed, model, index, delta); };
    node.addEventListener("focusin", function () {
      if (current === index) return;
      current = index;
      trial = { chosen: [], typed: "", checked: false, flipped: false };
      Array.prototype.forEach.call(node.parentNode.children, function (other) { other.classList.toggle("ce-current", other === node); });
      preview(document.querySelector(".qe-side"), model);
    });
    var head = el("div", "ce-card-head");
    head.appendChild(el("span", "ce-num", String(index + 1)));
    var select = el("select", "qe-type");
    select.setAttribute("aria-label", t("Question type"));
    select.setAttribute("data-k", "i" + index + "-type");
    MODES.forEach(function (mode) {
      var option = el("option", "", t(mode[1]));
      option.value = mode[0];
      option.selected = item.mode === mode[0];
      select.appendChild(option);
    });
    select.addEventListener("change", function () {
      model.items[index] = convert(item, select.value);
      ed.changed();
      ed.redraw("i" + index + "-type");
    });
    head.appendChild(select);
    head.appendChild(el("span", "ce-grow"));
    var name = clean(item.mode === "card" ? item.front : item.text) || String(index + 1);
    head.appendChild(ed.tools({
      first: index === 0, last: index === model.items.length - 1,
      up: function () { move(ed, model, index, -1); }, down: function () { move(ed, model, index, 1); },
      copy: function () { model.items.splice(index + 1, 0, JSON.parse(JSON.stringify(item))); current = index + 1; ed.changed(); ed.redraw("i" + (index + 1) + "-type"); },
      remove: function () {
        model.items.splice(index, 1);
        current = Math.max(0, Math.min(current, model.items.length - 1));
        ed.changed();
        ed.say(t("Deleted: {name}", { name: name.slice(0, 60) }));
        ed.redraw(model.items.length ? "i" + Math.min(index, model.items.length - 1) + "-type" : "title");
      }
    }));
    node.appendChild(head);
    var key = "i" + index;
    function text(label, field, k, rows) {
      return ed.area({ label: label, value: item[field], key: key + "-" + k, max: MAX_TEXT, rows: rows || 1,
                       onInput: function (v) { item[field] = v; ed.changed(key + field); check(); refresh(); } });
    }
    if (item.mode === "card") {
      node.appendChild(text(t("Front of the card"), "front", "front"));
      node.appendChild(text(t("Back of the card"), "back", "back", 2));
    } else {
      node.appendChild(text(t("Question text"), "text", "text"));
      if (item.mode === "short") node.appendChild(accepts(ed, item, key));
      else node.appendChild(choices(ed, item, key));
      node.appendChild(text(t("Explanation (shown after the answer)"), "explain", "explain"));
    }
    var warn = el("p", "ce-warn");
    warn.setAttribute("aria-live", "polite");
    node.appendChild(warn);
    function check() {
      var problem = complete(item);
      warn.textContent = problem ? t(problem) + " · " + t("Not saved until it is complete") : "";
      warn.hidden = !problem;
    }
    function refresh() { if (current === index) preview(document.querySelector(".qe-side"), model); }
    check();
    return node;
  }
  function choices(ed, item, key) {
    var box = el("div", "qe-choices"), tf = item.mode === "tf", many = item.mode === "multi";
    box.setAttribute("role", "group");
    item.choices.forEach(function (choice, i) {
      var row = el("div", "ce-row qe-choice");
      var mark = el("input");
      mark.type = many ? "checkbox" : "radio";
      mark.name = key + "-right";
      mark.checked = item.answer.indexOf(i) >= 0;
      mark.setAttribute("aria-label", t("Right answer") + ": " + (clean(choice) || t("Choice {n}", { n: i + 1 })));
      mark.setAttribute("data-k", key + "-r" + i);
      mark.addEventListener("change", function () {
        if (many) item.answer = item.choices.map(function (_, j) { return j; }).filter(function (j) {
          return j === i ? mark.checked : item.answer.indexOf(j) >= 0; });
        else item.answer = [i];
        ed.changed();
        ed.redraw(key + "-r" + i);
      });
      row.appendChild(mark);
      if (tf) row.appendChild(el("span", "qe-tf", choice));
      else {
        row.appendChild(ed.field({ value: choice, key: key + "-c" + i, max: MAX_TEXT, placeholder: t("Choice {n}", { n: i + 1 }),
                                   onInput: function (v) { item.choices[i] = v; ed.changed(key + "c" + i); refreshPreview(); } }));
        var input = row.querySelector("input:not([type=radio]):not([type=checkbox])");
        input.setAttribute("aria-label", t("Choice {n}", { n: i + 1 }));
        input.addEventListener("keydown", function (event) {          // Enter: the next choice (a new one at the end)
          if (event.key !== "Enter" || event.shiftKey) return;
          event.preventDefault();
          if (i === item.choices.length - 1) {
            if (item.choices.length >= MAX_CHOICES) return;
            item.choices.push("");
            ed.changed();
          }
          ed.redraw(key + "-c" + (i + 1));
        });
        var drop = ed.button("✕", "ce-icon ce-danger", function () {
          item.choices.splice(i, 1);
          item.answer = item.answer.filter(function (j) { return j !== i; }).map(function (j) { return j > i ? j - 1 : j; });
          ed.changed();
          ed.redraw(key + "-c" + Math.max(0, i - 1));
        }, t("Remove the choice"));
        drop.disabled = item.choices.length <= 2;
        row.appendChild(drop);
      }
      box.appendChild(row);
    });
    if (!tf) {
      var more = ed.button("+ " + t("Add a choice"), "qe-more", function () {
        item.choices.push("");
        ed.changed();
        ed.redraw(key + "-c" + (item.choices.length - 1));
      });
      more.disabled = item.choices.length >= MAX_CHOICES;
      box.appendChild(more);
    }
    return box;
  }
  function accepts(ed, item, key) {
    var box = el("div", "qe-choices");
    item.accept.forEach(function (answer, i) {
      var row = el("div", "ce-row qe-choice");
      row.appendChild(ed.field({ value: answer, key: key + "-a" + i, max: MAX_TEXT, placeholder: t("Accepted answer"),
                                 onInput: function (v) { item.accept[i] = v; ed.changed(key + "a" + i); refreshPreview(); } }));
      var input = row.querySelector("input");
      input.setAttribute("aria-label", t("Accepted answer"));
      input.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" || event.shiftKey) return;
        event.preventDefault();
        if (i === item.accept.length - 1) {
          if (item.accept.length >= MAX_ACCEPT) return;
          item.accept.push("");
          ed.changed();
        }
        ed.redraw(key + "-a" + (i + 1));
      });
      var drop = ed.button("✕", "ce-icon ce-danger", function () { item.accept.splice(i, 1); ed.changed(); ed.redraw(key + "-a" + Math.max(0, i - 1)); }, t("Delete"));
      drop.disabled = item.accept.length <= 1;
      row.appendChild(drop);
      box.appendChild(row);
    });
    var more = ed.button("+ " + t("Add an accepted answer"), "qe-more", function () { item.accept.push(""); ed.changed(); ed.redraw(key + "-a" + (item.accept.length - 1)); });
    more.disabled = item.accept.length >= MAX_ACCEPT;
    box.appendChild(more);
    box.appendChild(el("p", "ce-hint", t("Case, accents and extra spaces do not count.")));
    return box;
  }
  function refreshPreview() { if (editor) preview(document.querySelector(".qe-side"), editor.model); }

  // ----- the live preview: the step being written, with the player's look ---------------------------------------
  function preview(side, model) {
    if (!side) return;
    side.textContent = "";
    side.appendChild(el("p", "ce-label", t("Preview")));
    var item = model.items[current];
    if (!item) { side.appendChild(el("p", "qz-empty", t("This quiz has no questions yet."))); return; }
    var total = model.items.length, step = el("div", "qz-step qz-on qe-step");
    if (item.mode === "card") {
      step.appendChild(el("p", "qz-kicker", t("Card {n} of {total}", { n: current + 1, total: total })));
      var face = el("div", "qz-face" + (trial.flipped ? " qz-flipped" : ""));
      face.tabIndex = 0;
      face.setAttribute("role", "button");
      face.setAttribute("aria-pressed", String(trial.flipped));
      face.appendChild(el("h2", "qz-front", clean(item.front) || "…"));
      face.appendChild(el("p", "qz-back", clean(item.back) || "…"));
      function flip() { trial.flipped = !trial.flipped; preview(side, model); side.querySelector(".qz-face").focus(); }
      face.addEventListener("click", flip);
      face.addEventListener("keydown", function (e) { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } });
      step.appendChild(face);
      side.appendChild(step);
      side.appendChild(el("p", "ce-hint", t("Click the card to flip it")));
      return;
    }
    var data = cleaned({ title: "", summary: "", items: [item] }).items[0];
    step.appendChild(el("p", "qz-kicker", t("Question {n} of {total}", { n: current + 1, total: total })));
    step.appendChild(el("h2", "", clean(item.text) || "…"));
    var right = [];
    if (item.mode === "short") {
      step.appendChild(el("p", "qz-how", t("Type your answer")));
      var box = el("input", "qz-input");
      box.type = "text";
      box.placeholder = t("Your answer");
      box.setAttribute("aria-label", t("Your answer"));
      box.value = trial.typed;
      box.disabled = trial.checked;
      box.addEventListener("input", function () { trial.typed = box.value; go.disabled = !box.value.trim(); });
      box.addEventListener("keydown", function (e) { if (e.key === "Enter" && box.value.trim()) { e.preventDefault(); go.click(); } });
      step.appendChild(box);
      right = data ? data.accept : [];
    } else {
      var shown = item.choices.map(function (c, i) { return { text: clean(c), i: i }; }).filter(function (c) { return c.text; });
      var many = item.mode === "multi" && item.answer.length > 1;
      step.appendChild(el("p", "qz-how", t(many ? "Choose all that apply" : "Choose one answer")));
      var list = el("ol", "qz-choices");
      shown.forEach(function (choice, n) {
        var li = el("li"), b = el("button", "qz-choice");
        b.type = "button";
        var picked = trial.chosen.indexOf(choice.i) >= 0, ok = item.answer.indexOf(choice.i) >= 0;
        b.setAttribute("aria-pressed", String(picked));
        b.disabled = trial.checked;
        if (trial.checked) { b.classList.toggle("qz-right", ok); b.classList.toggle("qz-wrong", picked && !ok); }
        var k = el("kbd", "", String(n + 1));
        k.setAttribute("aria-hidden", "true");
        b.appendChild(k);
        b.appendChild(el("span", "", choice.text));
        b.addEventListener("click", function () {
          if (many) trial.chosen = picked ? trial.chosen.filter(function (x) { return x !== choice.i; }) : trial.chosen.concat([choice.i]);
          else trial.chosen = [choice.i];
          preview(side, model);
        });
        li.appendChild(b);
        list.appendChild(li);
        if (ok) right.push(choice.text);
      });
      step.appendChild(list);
    }
    var result = el("div", "qz-result");
    result.setAttribute("aria-live", "polite");
    if (trial.checked) {
      var good = item.mode === "short"
        ? right.map(same).indexOf(same(trial.typed)) >= 0
        : trial.chosen.length === item.answer.length && trial.chosen.every(function (i) { return item.answer.indexOf(i) >= 0; });
      result.textContent = good ? "✓ " + t("That's right") : "✗ " + t("Not quite");
      result.className = "qz-result " + (good ? "qz-good" : "qz-bad");
      step.appendChild(result);
      var explain = el("div", "qz-explain");
      var p = el("p", "qz-right", t("The answer") + ": ");
      p.appendChild(el("strong", "", right.join("; ")));
      explain.appendChild(p);
      if (clean(item.explain)) explain.appendChild(el("p", "qz-why", clean(item.explain)));
      step.appendChild(explain);
    } else step.appendChild(result);
    var go = el("button", "qz-go", trial.checked ? "↺" : t("Check"));
    go.type = "button";
    go.disabled = !trial.checked && (item.mode === "short" ? !trial.typed.trim() : !trial.chosen.length);
    go.addEventListener("click", function () {
      trial = trial.checked ? { chosen: [], typed: "", checked: false, flipped: false } : { chosen: trial.chosen, typed: trial.typed, checked: true };
      preview(side, model);
      var again = side.querySelector(".qz-go");
      if (again) again.focus();
    });
    var nav = el("div", "qz-nav");
    nav.appendChild(go);
    step.appendChild(nav);
    side.appendChild(step);
    side.appendChild(el("p", "ce-hint", t("Try it: choose an answer")));
  }
  function same(text) {
    return String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()
      .replace(/[.!?;:,'"`´’]+/g, " ").replace(/\s+/g, " ").trim();
  }

  var editor = E.mount({
    name: "quiz", model: start, view: [view], empty: !start.items.length, files: files, draw: draw,
    check: function (model) {
      for (var i = 0; i < model.items.length; i++) {
        var problem = complete(model.items[i]);
        if (problem) return { key: "i" + i + (model.items[i].mode === "card" ? "-front" : "-text"), message: t(problem) + " · " + t("Not saved until it is complete") };
      }
      return null;
    }
  });
})(window);
