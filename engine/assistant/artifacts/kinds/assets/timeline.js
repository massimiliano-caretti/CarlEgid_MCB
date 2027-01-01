// The timeline's page (kinds/timeline.py). The kind drew every event as a vertical list (the page on a phone and
// without this script); on a wide window this script draws the axis instead (assets/timeline_axis.js): moments as
// cards in rows that never overlap above the line, periods as bars under it, long empty stretches folded (a break
// mark), round dates as ticks. The first view and Fit show the whole span (crowded cards slide beside their stems
// before the axis widens). Scroll or drag along it; zoom with the buttons, Ctrl + wheel, a pinch or + / -, 0 fits;
// the arrows go from event to event in time order, showing each one's whole text under the axis (Escape hides it). The chips filter by category and
// tag, in both views. An event's picture (the list's own <img>, not repeated in the data) and link show in its detail.
// Story steps through the shown events one at a time, large, with picture, text and link: the buttons, the arrows,
// Home / End, a swipe on touch; the timeline follows (the axis selects and scrolls to it, the list scrolls to it), and
// Escape or the close button returns to it. On a wide window the story sits under the axis; on a narrow one it covers
// the page (a modal dialog, the focus kept inside). Text goes in with textContent only. CarlEgidTimeline.start() draws
// it again from a new .tl and #tl-data (the editor's live view, assets/timeline_edit.js).
(function () {
  "use strict";
  window.CarlEgidTimeline = { start: start };
  window.CarlEgidAssets.watch(document.body);
  start();
  function start() {
    var kit = window.CarlEgidKit, axisLib = window.CarlEgidTimeAxis;
    var shell = document.querySelector(".tl"), island = document.getElementById("tl-data");
    if (!kit || !axisLib || !shell || !island) return;
    var data;
    try { data = JSON.parse(island.textContent || "{}"); } catch (error) { return; }
    var events = data.events || [];
    if (!events.length) return;
    var WIDE = 720, PAD = 36, CARD_W = 210, CARD_H = 84, ROW_GAP = 10, BAR_H = 28, TOP = 14, TICK_MIN = 96, MAX_ROWS = 3;
    var list = shell.querySelector(".tl-list"), box = shell.querySelector(".tl-axis");
    var detail = shell.querySelector(".tl-detail"), count = shell.querySelector(".tl-count");
    var tools = shell.querySelector(".tl-tools"), filters = shell.querySelector(".tl-filters");
    var keys = shell.querySelector(".tl-keys"), opener = shell.querySelector(".tl-story-open");
    var times = [];
    events.forEach(function (event) { times.push(event.t0); if (event.t1 !== null) times.push(event.t1); });
    var sc = axisLib.scale(times);
    var zoom = 1, wide = null, selected = null, px = 1;
    var chosen = { cat: {}, tag: {} };
    var buttons = {};
    shell.classList.add("tl-js");
    if (filters) filters.hidden = false;

    function visible(event) {
      var cats = Object.keys(chosen.cat), tags = Object.keys(chosen.tag);
      return (!cats.length || chosen.cat[event.cat]) && (!tags.length || event.tags.some(function (tag) { return chosen.tag[tag]; }));
    }
    function shown() { return events.filter(visible); }

    // ----- the vertical list ----------------------------------------------------------------------------------------
    function filterList() {
      var filtering = Object.keys(chosen.cat).length + Object.keys(chosen.tag).length > 0;
      list.querySelectorAll(".tl-ev").forEach(function (item) { item.hidden = !visible(events[Number(item.dataset.i)]); });
      list.querySelectorAll(".tl-gap").forEach(function (item) { item.hidden = filtering; });
    }

    // ----- the axis -------------------------------------------------------------------------------------------------
    function yearLabel(t, step) {
      var year = Math.floor(t + 1e-9);
      if (step < 1) {
        var month = Math.round((t - year) * 12);
        if (year > 0) {
          try { return new Intl.DateTimeFormat(kit.lang(), { month: "short", year: "numeric" }).format(new Date(year, month, 1)); }
          catch (error) { /* an old browser: the plain form below */ }
        }
        return (month + 1) + "/" + year;
      }
      return year < 0 ? kit.t("{year} BCE", { year: -year }) : String(year);
    }
    // A moment with its month (and day) in the viewer's language ("Mar 16, 1926", "16 mar 1926"); years, decades,
    // centuries and BCE dates as written. The data keep the ISO form (the datetime attribute).
    var formats = {};
    function iso(p) { return String(p[0]).padStart(4, "0") + (p[1] ? "-" + String(p[1]).padStart(2, "0") + (p[2] ? "-" + String(p[2]).padStart(2, "0") : "") : ""); }
    function dateText(event) {
      var a = event.p0, b = event.p1;
      if (!a || a[0] < 100 || !a[1] || (b && (b[0] < 100 || !b[1]))) return event.when;
      var key = a[2] && (!b || b[2]) ? "d" : "m";
      try {
        var format = formats[key] = formats[key] || new Intl.DateTimeFormat(kit.lang(), key === "d"
          ? { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" } : { month: "short", year: "numeric", timeZone: "UTC" });
        var day = function (p) { return new Date(Date.UTC(p[0], p[1] - 1, p[2] || 1)); };
        var text = b ? (format.formatRange ? format.formatRange(day(a), day(b)) : format.format(day(a)) + " – " + format.format(day(b)))
          : format.format(day(a));
        return (/^≈/.test(event.when) ? "≈ " : "") + text;
      } catch (error) { return event.when; }
    }
    function timeNode(event) {
      var node = document.createElement("time");
      node.textContent = dateText(event);
      if (event.p0 && event.p0[0] >= 0) node.setAttribute("datetime", iso(event.p0));
      return node;
    }
    list.querySelectorAll(".tl-ev").forEach(function (item) {
      var event = events[Number(item.dataset.i)], old = item.querySelector("time");
      if (event && old) old.replaceWith(timeNode(event));
    });

    function div(name, parent) { var node = document.createElement("div"); node.className = name; parent.appendChild(node); return node; }
    function x(t) { return PAD + sc.at(t) * px; }

    // The rows of cards the window has room for above the line (3 to 8), the periods' bars and the ticks under it
    function rowsRoom(periods) {
      var top = box.getBoundingClientRect().top + (window.scrollY || 0);
      var under = 70 + Math.min(periods.length, 3) * (BAR_H + 8);
      return Math.max(3, Math.min(8, Math.floor((window.innerHeight - top - under - TOP) / (CARD_H + ROW_GAP))));
    }

    // The cards of the moments in rows at `scale` px a unit: each to the right of its stem when `limit` rows are
    // enough, else (a crowded stretch) slid left of it as far as the row allows (axisLib.stack)
    function place(points, scale, room, single, limit) {
      var items = points.map(function (event) { return { event: event, x: single ? room / 2 : PAD + sc.at(event.t0) * scale }; })
        .sort(function (a, b) { return a.x - b.x; });
      items.forEach(function (item) { item.left = item.x - 14; item.right = item.left + CARD_W; });
      var rows = axisLib.lanes(items, 12);
      if (rows.count > limit && !single) {
        var dense = axisLib.stack(items.map(function (item) { return item.x; }), CARD_W, 12, 28);
        if (dense.count < rows.count) {
          items.forEach(function (item, index) { item.left = dense.left[index]; item.right = item.left + CARD_W; });
          rows = dense;
        }
      }
      return { items: items, lane: rows.lane, count: rows.count };
    }

    // The scale at zoom 1 (the first view, Fit): the whole span in the window, widened (the axis then scrolls) only
    // when the cards would need more rows than the window has room for
    function base(points, room, limit) {
      var fit = sc.total > 0 ? Math.max(0, (room - 2 * PAD - CARD_W) / sc.total) : 0;
      var scale = fit;
      for (var tries = 0; fit > 0 && tries < 60 && place(points, scale, room, false, limit).count > limit; tries++) scale *= 1.15;
      return scale;
    }

    function draw() {
      var room = Math.max(320, box.clientWidth || shell.clientWidth);
      var focusIndex = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.i : null;
      var items = shown();
      var points = items.filter(function (event) { return event.t1 === null; });
      var periods = items.filter(function (event) { return event.t1 !== null; });
      var single = sc.total === 0, limit = rowsRoom(periods);
      px = base(points, room, limit) * zoom;
      var rows = place(points, px, room, single, limit), pointBoxes = rows.items;
      var barBoxes = periods.map(function (event) {
        var x0 = x(event.t0), x1 = Math.max(x(event.t1), x0 + 10);
        var label = Math.min(CARD_W, 24 + 7.4 * Array.from(event.title).length);
        return { event: event, left: x0, right: Math.max(x1, x0 + label), x1: x1 };
      }).sort(function (a, b) { return a.left - b.left; });
      var bars = axisLib.lanes(barBoxes, 10);
      var lineY = TOP + rows.count * (CARD_H + ROW_GAP) + 18;
      var barsTop = lineY + 40;
      var width = Math.max(room, PAD * 2 + sc.total * px + CARD_W);
      var height = barsTop + bars.count * (BAR_H + 8) + 12;
      var scroller = box.scrollLeft;
      box.textContent = "";
      buttons = {};
      var track = div("tl-track", box);
      track.style.width = width + "px";
      track.style.height = height + "px";
      div("tl-line", track).style.top = lineY + "px";
      axisLib.ticks(sc, px, TICK_MIN).forEach(function (tick) {
        var mark = div("tl-tick", track);
        mark.style.left = (PAD + tick.u * px) + "px";
        mark.style.top = lineY + "px";
        mark.textContent = yearLabel(tick.t, tick.step);
      });
      sc.breaks.forEach(function (fold) {
        var mark = div("tl-break", track);
        mark.style.left = (PAD + (fold.u0 + fold.u1) / 2 * px) + "px";
        mark.style.top = lineY + "px";
        mark.setAttribute("aria-hidden", "true");
      });
      var made = [];
      pointBoxes.forEach(function (item, index) {
        var row = rows.lane[index], top = TOP + (rows.count - 1 - row) * (CARD_H + ROW_GAP);
        var stem = div("tl-stem tl-c" + item.event.c, track);
        stem.style.left = item.x + "px";
        stem.style.top = (top + CARD_H) + "px";
        stem.style.height = (lineY - top - CARD_H) + "px";
        var button = card(item.event, "tl-pt");
        button.style.left = item.left + "px";
        button.style.top = top + "px";
        made.push(button);
      });
      barBoxes.forEach(function (item, index) {
        var button = card(item.event, "tl-bar");
        button.style.left = item.left + "px";
        button.style.top = (barsTop + bars.lane[index] * (BAR_H + 8)) + "px";
        button.style.setProperty("--w", (item.x1 - item.left) + "px");
        made.push(button);
      });
      made.sort(function (a, b) { return Number(a.dataset.i) - Number(b.dataset.i); })
        .forEach(function (button) { track.appendChild(button); });
      box.scrollLeft = scroller;
      if (focusIndex !== null && buttons[focusIndex]) buttons[focusIndex].focus({ preventScroll: true });
    }

    function card(event, kind) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = kind + " tl-c" + event.c + (selected === event.i ? " tl-on" : "");
      button.dataset.i = String(event.i);
      button.setAttribute("aria-pressed", String(selected === event.i));
      var when = timeNode(event), title = document.createElement("span");
      title.className = "tl-name";
      title.textContent = event.title;
      if (kind === "tl-bar") { button.appendChild(title); button.appendChild(when); }
      else { button.appendChild(when); button.appendChild(title); }
      buttons[event.i] = button;
      return button;
    }

    // An event's picture is the list's own <img> (the data do not carry it twice: a data: picture can be large)
    function pictureOf(event) {
      var img = event.pic ? list.querySelector('.tl-ev[data-i="' + event.i + '"] img') : null;
      return img ? img.getAttribute("src") : "";
    }
    function fill(host, event, big) {               // the date, title, picture, text, category / tags and link
      var when = timeNode(event), title = document.createElement("h2"), src = pictureOf(event);
      title.textContent = event.title;
      host.appendChild(when);
      host.appendChild(title);
      if (src) {
        var figure = document.createElement("figure"), img = document.createElement("img");
        figure.className = big ? "tl-story-pic" : "tl-pic";
        img.src = src;
        img.alt = event.alt || event.title;
        figure.appendChild(img);
        host.appendChild(figure);
      }
      if (event.text) { var text = document.createElement("p"); text.className = "tl-text"; text.textContent = event.text; host.appendChild(text); }
      var meta = [event.cat].concat(event.tags.map(function (tag) { return "#" + tag; })).filter(Boolean);
      if (meta.length) { var line = document.createElement("p"); line.className = "tl-meta"; line.textContent = meta.join(" · "); host.appendChild(line); }
      if (event.link) {
        var para = document.createElement("p"), link = document.createElement("a");
        para.className = "tl-link";
        link.href = event.link;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = (event.host || event.link) + " ↗";
        link.title = kit.t("opens in a new tab");
        para.appendChild(link);
        host.appendChild(para);
      }
    }
    function select(index, keep) {
      var event = events[index];
      selected = selected === index && !keep ? null : index;
      Object.keys(buttons).forEach(function (key) {
        var on = Number(key) === selected;
        buttons[key].classList.toggle("tl-on", on);
        buttons[key].setAttribute("aria-pressed", String(on));
      });
      detail.textContent = "";
      detail.hidden = selected === null || !!story;
      if (selected === null) return;
      detail.className = "tl-detail tl-c" + event.c;
      fill(detail, event, false);
    }

    // ----- the story: one event at a time, large ----------------------------------------------------------------
    var story = null, storyAt = 0;
    function storyButton(cls, label, text, run) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = cls;
      button.textContent = text;
      button.setAttribute("aria-label", label);
      button.title = label;
      button.addEventListener("click", run);
      return button;
    }
    function openStory() {
      var items = shown();
      if (!items.length) return;
      if (!story) {
        story = document.createElement("section");
        story.setAttribute("role", "dialog");
        story.setAttribute("aria-label", kit.t("Story"));
        story.tabIndex = -1;
        var bar = document.createElement("div"), counter = document.createElement("span");
        bar.className = "tl-story-bar";
        counter.className = "tl-story-count";
        bar.appendChild(counter);
        bar.appendChild(storyButton("tl-story-close", kit.t("Close the story"), "✕", closeStory));
        var stage = document.createElement("div");
        stage.className = "tl-story-stage";
        stage.setAttribute("aria-live", "polite");
        var nav = document.createElement("div");
        nav.className = "tl-story-nav";
        nav.appendChild(storyButton("tl-story-prev", kit.t("Previous event"), "←", function () { storyGo(storyAt - 1); }));
        nav.appendChild(storyButton("tl-story-next", kit.t("Next event"), "→", function () { storyGo(storyAt + 1); }));
        story.appendChild(bar);
        story.appendChild(stage);
        story.appendChild(nav);
        story.addEventListener("keydown", storyKeys);
        var touch = null;
        stage.addEventListener("pointerdown", function (event) {
          if (event.pointerType === "touch") touch = { x: event.clientX, y: event.clientY };
        });
        stage.addEventListener("pointerup", function (event) {
          if (!touch) return;
          var dx = event.clientX - touch.x, dy = event.clientY - touch.y;
          touch = null;
          if (Math.abs(dx) > 50 && Math.abs(dx) > 1.5 * Math.abs(dy)) storyGo(storyAt + (dx < 0 ? 1 : -1));
        });
        stage.addEventListener("pointercancel", function () { touch = null; });
        shell.insertBefore(story, detail);
      }
      shell.classList.add("tl-storying");
      story.setAttribute("aria-modal", String(!wide));
      detail.hidden = true;
      var at = selected === null ? -1 : items.map(function (event) { return event.i; }).indexOf(selected);
      storyGo(at < 0 ? 0 : at);
      story.focus({ preventScroll: true });
      if (wide) story.scrollIntoView({ block: "nearest", behavior: kit.reduced() ? "auto" : "smooth" });
    }
    function storyGo(at) {
      var items = shown();
      if (!story || !items.length) return;
      storyAt = Math.max(0, Math.min(items.length - 1, at));
      var event = items[storyAt], stage = story.querySelector(".tl-story-stage");
      story.className = "tl-story tl-c" + event.c;
      stage.textContent = "";
      var text = document.createElement("div");
      text.className = "tl-story-text";
      fill(text, event, true);
      var figure = text.querySelector(".tl-story-pic");
      if (figure) stage.appendChild(figure);                  // the picture beside the text on a wide window
      stage.appendChild(text);
      if (!kit.reduced()) { stage.classList.remove("tl-story-in"); void stage.offsetWidth; stage.classList.add("tl-story-in"); }
      story.querySelector(".tl-story-count").textContent = (storyAt + 1) + " / " + items.length;
      story.querySelector(".tl-story-prev").disabled = storyAt === 0;
      story.querySelector(".tl-story-next").disabled = storyAt === items.length - 1;
      var behaviour = kit.reduced() ? "auto" : "smooth";
      if (wide && buttons[event.i]) {                          // the timeline follows
        select(event.i, true);
        buttons[event.i].scrollIntoView({ inline: "center", block: "nearest", behavior: behaviour });
      } else {
        selected = event.i;
        var item = list.querySelector('.tl-ev[data-i="' + event.i + '"]');
        if (item) item.scrollIntoView({ block: "center", behavior: "auto" });
      }
      var focused = document.activeElement;
      if (focused && focused.disabled) story.focus({ preventScroll: true });
    }
    function closeStory() {
      if (!story) return;
      var at = selected;
      story.remove();
      story = null;
      shell.classList.remove("tl-storying");
      if (wide && at !== null && buttons[at]) {
        select(at, true);
        buttons[at].focus({ preventScroll: true });
        buttons[at].scrollIntoView({ inline: "center", block: "nearest", behavior: "auto" });
      } else if (opener) opener.focus({ preventScroll: true });
    }
    function storyKeys(event) {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.key === "ArrowRight" || event.key === "ArrowDown" || event.key === "PageDown") storyGo(storyAt + 1);
      else if (event.key === "ArrowLeft" || event.key === "ArrowUp" || event.key === "PageUp") storyGo(storyAt - 1);
      else if (event.key === "Home") storyGo(0);
      else if (event.key === "End") storyGo(shown().length - 1);
      else if (event.key === "Escape") closeStory();
      else if (event.key === "Tab" && !wide) {                  // the dialog keeps the focus on a narrow window
        var stops = Array.prototype.filter.call(story.querySelectorAll("button, a[href]"), function (node) { return !node.disabled; });
        if (!stops.length) return;
        var first = stops[0], last = stops[stops.length - 1];
        if (event.shiftKey && (document.activeElement === first || document.activeElement === story)) last.focus();
        else if (!event.shiftKey && document.activeElement === last) first.focus();
        else return;
      } else return;
      event.preventDefault();
      event.stopPropagation();
    }
    if (opener) {
      opener.hidden = false;
      opener.addEventListener("click", function () { if (story) closeStory(); else openStory(); });
    }

    function zoomTo(value, anchorX) {
      var old = px, room = box.clientWidth;
      anchorX = anchorX === undefined ? room / 2 : anchorX;
      var unit = (box.scrollLeft + anchorX - PAD) / (old || 1);
      zoom = Math.max(1, Math.min(400, value));
      draw();
      box.scrollLeft = Math.max(0, PAD + unit * px - anchorX);
    }

    function step(from, by) {
      var order = Object.keys(buttons).map(Number).sort(function (a, b) { return a - b; });
      if (!order.length) return;
      var at = order.indexOf(from);
      var next = by === Infinity ? order[order.length - 1] : by === -Infinity ? order[0]
        : order[Math.max(0, Math.min(order.length - 1, (at < 0 ? 0 : at) + by))];
      buttons[next].focus({ preventScroll: true });
      buttons[next].scrollIntoView({ inline: "center", block: "nearest", behavior: kit.reduced() ? "auto" : "smooth" });
      select(next, true);                                                     // the panel follows the focus
    }

    box.addEventListener("click", function (event) {
      var button = event.target.closest && event.target.closest("button[data-i]");
      if (button && !dragged) select(Number(button.dataset.i), event.detail === 0);   // Enter / Space keep it shown
    });
    box.addEventListener("keydown", function (event) {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      var at = event.target.dataset && event.target.dataset.i !== undefined ? Number(event.target.dataset.i) : -1;
      if (event.key === "ArrowRight" || event.key === "ArrowDown") step(at, 1);
      else if (event.key === "ArrowLeft" || event.key === "ArrowUp") step(at, -1);
      else if (event.key === "Home") step(at, -Infinity);
      else if (event.key === "End") step(at, Infinity);
      else if (event.key === "Escape" && selected !== null) select(selected);
      else return;
      event.preventDefault();
    });
    shell.addEventListener("keydown", function (event) {
      if (!wide || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.key === "+" || event.key === "=") zoomTo(zoom * 1.5);
      else if (event.key === "-" || event.key === "_") zoomTo(zoom / 1.5);
      else if (event.key === "0") zoomTo(1);
      else return;
      event.preventDefault();
    });
    box.addEventListener("wheel", function (event) {
      var rect = box.getBoundingClientRect();
      if (event.ctrlKey) { event.preventDefault(); zoomTo(zoom * Math.exp(-event.deltaY * 0.004), event.clientX - rect.left); return; }
      var room = box.scrollWidth - box.clientWidth;
      var forward = Math.abs(event.deltaY) > Math.abs(event.deltaX) ? event.deltaY : 0;
      if (forward && room > 0 && (forward > 0 ? box.scrollLeft < room : box.scrollLeft > 0)) {
        event.preventDefault();
        box.scrollLeft += forward;
      }
    }, { passive: false });

    var pointers = {}, dragFrom = null, pinch = null, dragged = false;
    box.addEventListener("pointerdown", function (event) {
      pointers[event.pointerId] = event.clientX;
      dragged = false;
      var ids = Object.keys(pointers);
      if (ids.length === 2) pinch = { d: Math.abs(pointers[ids[0]] - pointers[ids[1]]) || 1, zoom: zoom };
      else if (event.pointerType === "mouse" && !(event.target.closest && event.target.closest("button"))) {
        dragFrom = { x: event.clientX, left: box.scrollLeft };
      }
    });
    box.addEventListener("pointermove", function (event) {
      if (!(event.pointerId in pointers)) return;
      pointers[event.pointerId] = event.clientX;
      var ids = Object.keys(pointers);
      if (ids.length === 2 && pinch) {
        var rect = box.getBoundingClientRect();
        zoomTo(pinch.zoom * Math.abs(pointers[ids[0]] - pointers[ids[1]]) / pinch.d, (pointers[ids[0]] + pointers[ids[1]]) / 2 - rect.left);
      } else if (dragFrom) {
        if (Math.abs(event.clientX - dragFrom.x) > 3) dragged = true;
        box.scrollLeft = dragFrom.left - (event.clientX - dragFrom.x);
      }
    });
    function release(event) { delete pointers[event.pointerId]; pinch = null; if (!Object.keys(pointers).length) dragFrom = null; }
    box.addEventListener("pointerup", release);
    box.addEventListener("pointercancel", release);
    tools.addEventListener("click", function (event) {
      var button = event.target.closest && event.target.closest("button");
      if (!button) return;
      if (button.classList.contains("tl-zoom-in")) zoomTo(zoom * 1.5);
      else if (button.classList.contains("tl-zoom-out")) zoomTo(zoom / 1.5);
      else if (button.classList.contains("tl-fit")) zoomTo(1);
    });

    // ----- the filters and the two views ----------------------------------------------------------------------------
    function refresh() {
      var total = events.length, now = shown().length;
      count.textContent = now === total ? "" : kit.t("{shown} of {total} events", { shown: now, total: total });
      filterList();
      if (wide) draw();
      if (selected !== null && !visible(events[selected])) select(selected);
      if (story) storyGo(storyAt);
    }
    if (filters) {
      filters.addEventListener("click", function (event) {
        var chip = event.target.closest && event.target.closest(".tl-chip");
        if (!chip) return;
        if (chip.classList.contains("tl-all")) chosen = { cat: {}, tag: {} };
        else {
          var group = chip.dataset.cat !== undefined ? chosen.cat : chosen.tag;
          var name = chip.dataset.cat !== undefined ? chip.dataset.cat : chip.dataset.tag;
          if (group[name]) delete group[name]; else group[name] = true;
        }
        filters.querySelectorAll(".tl-chip").forEach(function (button) {
          var on = button.classList.contains("tl-all") ? !Object.keys(chosen.cat).length && !Object.keys(chosen.tag).length
            : button.dataset.cat !== undefined ? !!chosen.cat[button.dataset.cat] : !!chosen.tag[button.dataset.tag];
          button.setAttribute("aria-pressed", String(on));
        });
        refresh();
      });
    }
    function layoutFor(width) {
      var now = width >= WIDE;
      if (now === wide) { if (wide) draw(); return; }
      wide = now;
      shell.classList.toggle("tl-wide", wide);
      box.hidden = !wide;
      list.hidden = wide;
      tools.hidden = !wide;
      if (keys) keys.hidden = !wide;
      detail.hidden = !wide || selected === null || !!story;
      if (story) story.setAttribute("aria-modal", String(!wide));
      if (wide) draw();
    }
    box.setAttribute("tabindex", "-1");
    box.setAttribute("role", "region");
    box.setAttribute("aria-label", data.title || kit.t("Timeline"));
    if (typeof ResizeObserver === "function") {
      var watcher = new ResizeObserver(function (entries) {
        if (!shell.isConnected) { watcher.disconnect(); return; }        // a view the editor replaced
        layoutFor(entries[0].contentRect.width);
      });
      watcher.observe(shell);
    }
    layoutFor(shell.clientWidth);
    refresh();
  }
})();
