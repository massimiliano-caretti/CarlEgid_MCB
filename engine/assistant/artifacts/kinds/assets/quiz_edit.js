// The quiz kind's editor (kinds/quiz.py, loaded for the owner or an editor by assets/edit_boot.js, on
// assets/edit_core.js): the title, the summary and the steps — questions with one or several right answers, true or
// false, a short answer typed by the player, a matching (pairs), an ordering (items in the right order), flashcards —
// added, written, reordered (the arrows, Alt+Up / Alt+Down), duplicated and deleted, with the explanation shown after
// the answer, a time limit per question, and a live preview of the step being written, drawn with the player's own
// look (assets/quiz.css); the quiz's shuffle and time limits above the steps. Saved as quiz.md (written by
// assets/quiz_text.js as quiz_text.py writes it, read back the same); when a text would not read back from Markdown (a
// card's back that looks like a choice...) as quiz.json.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, Q = root.CarlEgidQuizText, t = E.t, el = E.el, given = E.data || {};
  var view = document.querySelector(".qz");
  if (!view) return;
  var MAX_CHOICES = 9, MAX_ACCEPT = 20, MAX_TEXT = 2000, MAX_TIME = 24 * 3600;
  var TRUE = t("True"), FALSE = t("False");
  var MODES = [["single", "One right answer"], ["multi", "Several right answers"], ["tf", "True or false"],
               ["short", "Short answer"], ["match", "Matching"], ["order", "Ordering"], ["card", "Flashcard"]];
  var SHUFFLES = [["", "Do not shuffle"], ["questions", "The questions"], ["answers", "The answers"],
                  ["both", "The questions and the answers"]];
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
    if (item.type === "match") return "match";
    if (item.type === "order") return "order";
    if (isTF(item.choices)) return "tf";
    return item.answer.length > 1 ? "multi" : "single";
  }
  var start = JSON.parse(JSON.stringify(given.quiz || { title: "", summary: "", items: [] }));
  start.title = start.title || "";
  start.summary = start.summary || "";
  start.shuffle = start.shuffle || "";
  start.time = start.time || 0;
  start.each = start.each || 0;
  start.items.forEach(function (item) {
    item.mode = modeOf(item);
    if (item.mode === "match") item.pairs = item.pairs.map(function (pair) { return pair.slice(); });
  });

  // ----- the source ------------------------------------------------------------------------------------------------
  function complete(item) {
    if (item.mode === "card") return clean(item.front) && clean(item.back) ? "" : "Write both sides of the card";
    if (!clean(item.text)) return "Write the question";
    if (item.mode === "short") return item.accept.some(function (a) { return clean(a); }) ? "" : "Add at least one accepted answer";
    if (item.mode === "match") return item.pairs.filter(function (p) { return clean(p[0]) && clean(p[1]); }).length >= 2 ? "" : "Add at least two pairs";
    if (item.mode === "order") return item.order.filter(function (o) { return clean(o); }).length >= 2 ? "" : "Add at least two items";
    var kept = item.choices.filter(function (c) { return clean(c); });
    if (kept.length < 2) return "Add at least two choices";
    return item.answer.some(function (i) { return clean(item.choices[i]); }) ? "" : "Mark the right answer";
  }
  function seconds(value) {
    var n = Math.floor(Number(value) || 0);
    return n > 0 && n <= MAX_TIME ? n : 0;
  }
  function timed(out, item) { var s = seconds(item.time); if (s) out.time = s; return out; }
  function cleaned(model) {
    var items = [];
    model.items.forEach(function (item) {
      if (complete(item)) return;
      if (item.mode === "card") { items.push({ type: "card", front: clean(item.front), back: clean(item.back) }); return; }
      if (item.mode === "short") {
        items.push(timed({ type: "short", text: clean(item.text), explain: clean(item.explain),
                           accept: item.accept.map(clean).filter(Boolean).slice(0, MAX_ACCEPT) }, item));
        return;
      }
      if (item.mode === "match") {
        items.push(timed({ type: "match", text: clean(item.text), explain: clean(item.explain),
                           pairs: item.pairs.map(function (p) { return [clean(p[0]), clean(p[1])]; })
                             .filter(function (p) { return p[0] && p[1]; }).slice(0, MAX_CHOICES) }, item));
        return;
      }
      if (item.mode === "order") {
        items.push(timed({ type: "order", text: clean(item.text), explain: clean(item.explain),
                           order: item.order.map(clean).filter(Boolean).slice(0, MAX_CHOICES) }, item));
        return;
      }
      var choices = [], answer = [];
      item.choices.forEach(function (choice, i) {
        if (!clean(choice) || choices.length >= MAX_CHOICES) return;
        if (item.answer.indexOf(i) >= 0) answer.push(choices.length);
        choices.push(clean(choice));
      });
      if (item.mode !== "multi") answer = answer.slice(0, 1);
      items.push(timed({ type: "question", text: clean(item.text), choices: choices, answer: answer, explain: clean(item.explain) }, item));
    });
    var data = { title: clean(model.title).slice(0, 200), summary: clean(model.summary), items: items };
    if (model.shuffle) data.shuffle = model.shuffle;
    if (seconds(model.time)) data.time = seconds(model.time);
    if (seconds(model.each)) data.each = seconds(model.each);
    return data;
  }
  var present = (given.files || []).slice();
  function files(model) {
    var data = cleaned(model), out = {};
    if (Q.safe(data)) {
      out["quiz.md"] = Q.markdown(data);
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
    if (mode === "match") return { type: "match", mode: "match", text: "", pairs: [["", ""], ["", ""], ["", ""]], explain: "" };
    if (mode === "order") return { type: "order", mode: "order", text: "", order: ["", "", ""], explain: "" };
    return { type: "question", mode: mode, text: "", choices: ["", "", ""], answer: [], explain: "" };
  }
  function convert(item, mode) {
    var text = item.mode === "card" ? item.front : item.text;
    var answers = item.mode === "card" ? [item.back] : item.mode === "short" ? item.accept.slice()
      : item.mode === "match" ? item.pairs.map(function (p) { return p[1]; })
      : item.mode === "order" ? item.order.slice()
      : item.answer.map(function (i) { return item.choices[i]; });
    var texts = item.mode === "order" ? item.order.slice() : item.mode === "match" ? item.pairs.map(function (p) { return p[0]; })
      : item.choices && item.mode !== "tf" ? item.choices.slice() : [];
    var next = blank(mode);
    if (mode === "card") { next.front = text; next.back = clean(answers.filter(Boolean)[0]); return next; }
    next.text = text;
    if (item.explain) next.explain = item.explain;
    if (item.time) next.time = item.time;
    if (mode === "short") { next.accept = answers.filter(function (a) { return clean(a); }); if (!next.accept.length) next.accept = [""]; }
    else if (mode === "order") { if (texts.some(clean)) next.order = texts.concat(texts.length < 2 ? [""] : []).slice(0, MAX_CHOICES); }
    else if (mode === "match") { if (texts.some(clean)) next.pairs = texts.map(function (x) { return [x, ""]; }).concat(texts.length < 2 ? [["", ""]] : []).slice(0, MAX_CHOICES); }
    else if (mode === "single" || mode === "multi") {
      if (item.choices && item.mode !== "tf") { next.choices = item.choices.slice(); next.answer = mode === "single" ? item.answer.slice(0, 1) : item.answer.slice(); }
      else if (item.mode === "order" || item.mode === "match") { next.choices = texts.concat(texts.length < 2 ? [""] : []).slice(0, MAX_CHOICES); next.answer = []; }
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
    main.appendChild(settings(ed, model));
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
  // the quiz's shuffle and its time limits (minutes for the whole quiz, seconds for each question)
  function choice(label, key, options, value, onChange) {
    var wrap = el("label", "ce-field"), select = el("select", "qe-select");
    wrap.appendChild(el("span", "ce-label", label));
    select.setAttribute("data-k", key);
    options.forEach(function (option) {
      var node = el("option", "", t(option[1]));
      node.value = option[0];
      node.selected = value === option[0];
      select.appendChild(node);
    });
    select.addEventListener("change", function () { onChange(select.value); });
    wrap.appendChild(select);
    return wrap;
  }
  function number(ed, label, key, value, onInput) {
    var box = ed.field({ label: label, value: value || "", key: key, type: "number", placeholder: t("No limit"),
                         onInput: function (v) { onInput(v); ed.changed(key); } });
    var input = box.querySelector("input");
    input.min = "0";
    input.step = "any";
    input.inputMode = "decimal";
    return box;
  }
  function settings(ed, model) {
    var row = el("div", "ce-cols qe-settings");
    row.appendChild(choice(t("Shuffle"), "shuffle", SHUFFLES, model.shuffle, function (v) { model.shuffle = v; ed.changed(); }));
    row.appendChild(number(ed, t("Time for the whole quiz (minutes)"), "time", model.time ? Math.round(model.time / 6) / 10 : "",
                           function (v) { model.time = Math.round((Number(v) || 0) * 60); }));
    row.appendChild(number(ed, t("Time for each question (seconds)"), "each", model.each,
                           function (v) { model.each = Math.round(Number(v) || 0); }));
    return row;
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
      else if (item.mode === "match") node.appendChild(pairs(ed, item, key));
      else if (item.mode === "order") node.appendChild(orders(ed, item, key));
      else node.appendChild(choices(ed, item, key));
      node.appendChild(text(t("Explanation (shown after the answer)"), "explain", "explain"));
      var limit = number(ed, t("Time limit (seconds)"), key + "-time", item.time,
                         function (v) { item.time = Math.round(Number(v) || 0); refresh(); });
      limit.classList.add("qe-time");
      node.appendChild(limit);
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
    node.addEventListener("input", check);                // a choice, a pair or an item typed: the warning follows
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
  // a matching: its pairs (an item and its match); an ordering: its items in the right order
  function rows(ed, item, key, list, make, add, minimum, addLabel, removeLabel) {
    var box = el("div", "qe-choices");
    list.forEach(function (entry, i) {
      var row = el("div", "ce-row qe-choice");
      make(row, entry, i);
      var drop = ed.button("✕", "ce-icon ce-danger", function () {
        list.splice(i, 1);
        ed.changed();
        ed.redraw(key + "-" + Math.max(0, i - 1));
      }, t(removeLabel));
      drop.disabled = list.length <= minimum;
      row.appendChild(drop);
      box.appendChild(row);
    });
    var more = ed.button("+ " + t(addLabel), "qe-more", function () {
      list.push(add());
      ed.changed();
      ed.redraw(key + "-" + (list.length - 1));
    });
    more.disabled = list.length >= MAX_CHOICES;
    box.appendChild(more);
    return box;
  }
  function enter(ed, list, add, key, i) {          // Enter: the next row (a new one at the end)
    return function (event) {
      if (event.key !== "Enter" || event.shiftKey) return;
      event.preventDefault();
      if (i === list.length - 1) {
        if (list.length >= MAX_CHOICES) return;
        list.push(add());
        ed.changed();
      }
      ed.redraw(key + (i + 1));
    };
  }
  function pairs(ed, item, key) {
    var box = rows(ed, item, key + "-p", item.pairs, function (row, pair, i) {
      [0, 1].forEach(function (side) {
        var name = t(side ? "Its match" : "Item");
        row.appendChild(ed.field({ value: pair[side], key: key + "-p" + i + (side ? "r" : ""), max: MAX_TEXT, placeholder: name,
                                   onInput: function (v) { pair[side] = v; ed.changed(key + "p" + i + side); refreshPreview(); } }));
        var input = row.querySelectorAll("input")[side];
        input.setAttribute("aria-label", name + " " + (i + 1));
        if (side) input.addEventListener("keydown", enter(ed, item.pairs, function () { return ["", ""]; }, key + "-p", i));
      });
      row.insertBefore(el("span", "qe-arrow", "→"), row.lastChild);
    }, function () { return ["", ""]; }, 2, "Add a pair", "Remove the pair");
    box.classList.add("qe-pairs");
    return box;
  }
  function orders(ed, item, key) {
    var box = rows(ed, item, key + "-o", item.order, function (row, entry, i) {
      row.appendChild(el("span", "ce-num", String(i + 1)));
      row.appendChild(ed.field({ value: entry, key: key + "-o" + i, max: MAX_TEXT, placeholder: t("Item"),
                                 onInput: function (v) { item.order[i] = v; ed.changed(key + "o" + i); refreshPreview(); } }));
      var input = row.querySelector("input");
      input.setAttribute("aria-label", t("Item") + " " + (i + 1));
      input.addEventListener("keydown", enter(ed, item.order, function () { return ""; }, key + "-o", i));
      input.addEventListener("keydown", function (event) {            // Alt+Up / Alt+Down: the item moves
        if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
        var to = i + (event.key === "ArrowUp" ? -1 : 1);
        event.preventDefault();
        event.stopPropagation();
        if (to < 0 || to >= item.order.length) return;
        item.order.splice(to, 0, item.order.splice(i, 1)[0]);
        ed.changed();
        ed.redraw(key + "-o" + to);
      });
    }, function () { return ""; }, 2, "Add an item", "Remove the item");
    box.appendChild(el("p", "ce-hint", t("Write the items in the right order: each player gets them shuffled.")));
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
    if (item.mode === "match" || item.mode === "order") {          // the step's look, with its right answer
      step.appendChild(el("p", "qz-how", t(item.mode === "match" ? "Match each item with its pair" : "Put these in order")));
      var shown = el("ol", item.mode === "match" ? "qz-pairs" : "qz-items");
      (item.mode === "match" ? item.pairs : item.order).forEach(function (entry) {
        if (item.mode === "match") {
          if (!clean(entry[0]) && !clean(entry[1])) return;
          var pair = el("li", "qz-pair qz-right");
          pair.appendChild(el("span", "qz-left", clean(entry[0]) || "…"));
          pair.appendChild(el("span", "qz-tile", clean(entry[1]) || "…"));
          shown.appendChild(pair);
        } else if (clean(entry)) {
          var row = el("li", "qz-item qz-right");
          row.appendChild(el("span", "qz-label", clean(entry)));
          shown.appendChild(row);
        }
      });
      step.appendChild(shown);
      if (clean(item.explain)) step.appendChild(el("p", "qz-why", clean(item.explain)));
      side.appendChild(step);
      if (item.mode === "order") side.appendChild(el("p", "ce-hint", t("Write the items in the right order: each player gets them shuffled.")));
      return;
    }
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
