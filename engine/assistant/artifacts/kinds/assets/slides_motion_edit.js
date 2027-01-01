// The slides kind, the editor's motion (loaded only for the owner or an editor, kinds/edit_kit.py, after
// assets/slides_objects_edit.js; through window.CarlEgidSlideEditor): the toolbar's "Transitions and animations"
// popover, as Google Slides' Motion panel:
//   transition   none, fade, slide, zoom for this slide; "Apply to all slides"
//   animation    of the text box, chart or shape last clicked (or reached with Tab): none, appear, fade in, fly in;
//                a text box with paragraphs may come in one paragraph at a time
//   order        the slide's animations as they play (the text boxes, then the charts and shapes), a text box moved
//                up or down, any taken away; Preview plays the slide in the presentation
// Each change is one step of the editor's undo (E.edit); kinds/slides_motion.py says how it is written and played.
(function (root) {
  "use strict";
  var E = root.CarlEgidSlideEditor, Model = root.CarlEgidSlideModel, Office = root.CarlEgidOffice;
  if (!E || !Model || !Office) return;
  var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
  var own = (root.CarlEgidEditTexts || {})[lang] || {};
  function t(text, params) {
    var out = own[text] || Office.t(text);
    return out.replace(/\{(\w+)\}/g, function (all, name) { return params && name in params ? String(params[name]) : all; });
  }
  var TRANSITIONS = [["", "No transition"], ["fade", "Fade"], ["slide", "Slide in"], ["zoom", "Zoom"]];
  var EFFECTS = [["", "No animation"], ["appear", "Appear"], ["fade", "Fade in"], ["fly", "Fly in"]];
  var REGIONS = { title: "Title", subtitle: "Subtitle", body: "Text", left: "Left column", right: "Right column",
                  quote: "Quote", attribution: "Who said it", number: "Big number", caption: "Caption" };
  var CHARTS = { column: "Column chart", bar: "Bar chart", line: "Line chart", pie: "Pie chart", donut: "Doughnut chart" };
  var SHAPES = { rect: "Rectangle", rounded: "Rounded rectangle", ellipse: "Ellipse", line: "Line", arrow: "Arrow" };
  var ICON = "M4 12h5M4 7h8M4 17h8M14 5l6 7-6 7";
  var target = null, button = document.createElement("button");

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function effectName(effect) { return t((EFFECTS.filter(function (pair) { return pair[0] === effect; })[0] || EFFECTS[0])[1]); }
  function objectName(item) { return t(item.chart ? CHARTS[item.chart] || "Chart" : SHAPES[item.shape] || "Shape"); }

  // what was clicked last on the slide: a text box (its region) or a chart or shape (its index)
  E.canvas.addEventListener("focusin", function (event) {
    var hit = event.target.closest && event.target.closest(".sl-hit[data-i]");
    var box = event.target.closest && event.target.closest("[data-region]");
    if (hit) target = { object: +hit.getAttribute("data-i"), at: E.at() };
    else if (box && box.getAttribute("data-region") !== "image") target = { region: box.getAttribute("data-region"), at: E.at() };
  });
  function chosen() {
    var slide = E.current();
    if (!target || target.at !== E.at()) return null;
    if (target.region !== undefined) return (Model.LAYOUTS()[slide.layout] || []).indexOf(target.region) >= 0 ? target : null;
    return (slide.objects || [])[target.object] ? target : null;
  }
  function effectOf(slide, pick) {
    if (!pick) return "";
    if (pick.region !== undefined) {
      var found = (slide.builds || []).filter(function (item) { return item.region === pick.region; })[0];
      return found ? found.effect : "";
    }
    return slide.objects[pick.object].build || "";
  }

  // ----- changes, one undo step each --------------------------------------------------------------------------------
  function setTransition(kind, all) {
    E.edit(function () { (all ? E.deck().slides : [E.current()]).forEach(function (slide) { slide.transition = kind; }); });
    E.say(all ? t("Every slide: {name}", { name: t(TRANSITIONS.filter(function (p) { return p[0] === kind; })[0][1]) }) : "");
  }
  function setEffect(pick, effect) {
    E.edit(function () {
      var slide = E.current(), builds = slide.builds = slide.builds || [];
      if (pick.region === undefined) {
        var item = slide.objects[pick.object];
        if (effect) item.build = effect; else delete item.build;      // the page's element() marks it data-build
        return;
      }
      var at = builds.map(function (b) { return b.region; }).indexOf(pick.region);
      if (!effect) { if (at >= 0) builds.splice(at, 1); return; }
      if (at >= 0) builds[at].effect = effect; else builds.push({ region: pick.region, effect: effect });
    });
  }
  function setEach(region, on) {
    E.edit(function () {
      (E.current().builds || []).forEach(function (item) { if (item.region === region) { if (on) item.each = true; else delete item.each; } });
    });
  }
  function moveBuild(at, by) {
    E.edit(function () { var list = E.current().builds; list.splice(at + by, 0, list.splice(at, 1)[0]); });
  }

  // ----- the popover ------------------------------------------------------------------------------------------------
  function choice(label, pressed, key, onClick, disabled) {
    var made = el("button", "sl-mo-choice", label);
    made.type = "button";
    made.setAttribute("data-k", key);
    made.setAttribute("aria-pressed", pressed ? "true" : "false");
    made.disabled = !!disabled;
    made.addEventListener("click", onClick);
    return made;
  }
  function paint(focusKey) {
    var slide = E.current(), pick = chosen(), effect = effectOf(slide, pick);
    E.popover(button, function (box) {
      box.classList.add("sl-motion-pop");
      box.setAttribute("aria-label", t("Transitions and animations"));
      box.appendChild(el("p", "sl-pop-head", t("Slide transition")));
      var row = el("div", "sl-pop-row");
      TRANSITIONS.forEach(function (pair) {
        row.appendChild(choice(t(pair[1]), (slide.transition || "") === pair[0], "tr-" + (pair[0] || "none"), function () {
          setTransition(pair[0], false); paint("tr-" + (pair[0] || "none"));
        }));
      });
      box.appendChild(row);
      var all = choice(t("Apply to all slides"), false, "tr-all", function () { setTransition(slide.transition || "", true); paint("tr-all"); });
      all.removeAttribute("aria-pressed");
      all.className = "sl-mo-all";
      box.appendChild(all);

      var name = !pick ? "" : pick.region !== undefined ? t(REGIONS[pick.region] || "Text") : objectName(slide.objects[pick.object]);
      box.appendChild(el("p", "sl-pop-head", pick ? t("Animation: {name}", { name: name }) : t("Animation")));
      if (!pick) box.appendChild(el("p", "sl-pop-note", t("Click a text box, a chart or a shape first")));
      var effects = el("div", "sl-pop-row");
      EFFECTS.forEach(function (pair) {
        effects.appendChild(choice(t(pair[1]), effect === pair[0], "fx-" + (pair[0] || "none"), function () {
          setEffect(pick, pair[0]); paint("fx-" + (pair[0] || "none"));
        }, !pick));
      });
      box.appendChild(effects);
      if (pick && pick.region !== undefined && effect && !Model.INLINE()[pick.region]) {
        var label = el("label", "sl-check"), check = el("input");
        check.type = "checkbox";
        check.setAttribute("data-k", "each");
        check.checked = (slide.builds || []).some(function (item) { return item.region === pick.region && item.each; });
        check.addEventListener("change", function () { setEach(pick.region, check.checked); paint("each"); });
        label.append(check, document.createTextNode(" " + t("One paragraph at a time")));
        box.appendChild(label);
      }
      order(box, slide);
      var actions = el("div", "sl-pop-actions");
      var preview = choice(t("Preview"), false, "preview", function () { E.closePop(); E.present(false); });
      preview.removeAttribute("aria-pressed");
      preview.className = "primary";
      actions.appendChild(preview);
      box.appendChild(actions);
    });
    var focus = focusKey && document.querySelector('.sl-motion-pop [data-k="' + focusKey + '"]:not([disabled])');
    if (focus) focus.focus();
  }
  function order(box, slide) {
    var builds = slide.builds || [], objects = (slide.objects || []).filter(function (item) { return item.build; });
    if (!builds.length && !objects.length) return;
    box.appendChild(el("p", "sl-pop-head", t("Order on this slide")));
    var list = el("ol", "sl-mo-order");
    builds.forEach(function (item, at) {
      var row = el("li");
      row.appendChild(el("span", "sl-mo-name", t(REGIONS[item.region] || "Text") + " · " + effectName(item.effect)));
      [[-1, "Move up", "↑"], [1, "Move down", "↓"]].forEach(function (move) {
        var b = el("button", "sl-mo-move", move[2]);
        b.type = "button";
        b.setAttribute("data-k", "mv" + move[0] + "-" + at);
        b.title = t(move[1]);
        b.setAttribute("aria-label", t(move[1]) + ": " + t(REGIONS[item.region] || "Text"));
        b.disabled = at + move[0] < 0 || at + move[0] >= builds.length;
        b.addEventListener("click", function () { moveBuild(at, move[0]); paint("mv" + move[0] + "-" + (at + move[0])); });
        row.appendChild(b);
      });
      list.appendChild(row);
    });
    objects.forEach(function (item) {
      list.appendChild(el("li")).appendChild(el("span", "sl-mo-name", objectName(item) + " · " + effectName(item.build)));
    });
    box.appendChild(list);
  }

  button.type = "button";
  button.setAttribute("data-act", "motion");
  button.setAttribute("aria-haspopup", "dialog");
  button.title = t("Transitions and animations");
  button.setAttribute("aria-label", button.title);
  button.innerHTML = '<svg class="ic" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + ICON + '"/></svg>';
  var after = E.bar.querySelector('[data-act="insert-object"]') || E.bar.querySelector('[data-act="image"]');
  if (after) after.after(button); else E.bar.appendChild(button);
  button.addEventListener("mousedown", function (event) { event.preventDefault(); });     // the chosen box keeps the focus
  button.addEventListener("click", function () { paint(""); });
  E.motion = { paint: paint, chosen: chosen };
})(window);
