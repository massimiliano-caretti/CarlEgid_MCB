// The board kind's state, with no page in it (kinds/kanban.py inlines it before kanban_drag.js and kanban.js; the
// node tests load it alone). The state is the one kinds/kanban_text.py documents:
//   {columns: [{id, title, cards: [{id, text, tags: [...], due: "YYYY-MM-DD" or text}]}], sig, gone: [ids]}
// CarlEgidBoard.merge(stored, source)  the state to show: the stored one when it was made from this source (same
//                                      sig) or has no sig (written by artifact_data); else the stored one with the
//                                      source's changes brought in by card id ("s..." cards gone from the source
//                                      removed, new ones added to their column; "u..." cards, added on the page, kept)
// CarlEgidBoard.card(text)             {text, tags, due} of what a viewer typed ('Call the bank #home @2027-01-15')
// CarlEgidBoard.newId()                a new id for a card added on the page ("u" + random)
// CarlEgidBoard.find(state, id)        {column, index, card} or null
// CarlEgidBoard.move(state, id, columnIndex, index)   the card moved (index in the column it lands in, the card
//                                      itself not counted); true when it moved
// CarlEgidBoard.due(value, today)      "late" | "soon" (in 3 days) | "" for a due date and today (YYYY-MM-DD)
// CarlEgidBoard.clean(state)           a state read from the db made safe to draw: lists, strings, sizes capped
(function (root) {
  "use strict";
  var MAX_COLUMNS = 12, MAX_CARDS = 300, MAX_TEXT = 280;

  function copy(value) { return JSON.parse(JSON.stringify(value)); }

  function str(value, limit) { return typeof value === "string" ? value.slice(0, limit) : value == null ? "" : String(value).slice(0, limit); }

  function clean(state) {
    var out = { columns: [], sig: state && typeof state.sig === "string" ? state.sig : undefined,
                gone: state && Array.isArray(state.gone) ? state.gone.filter(function (id) { return typeof id === "string"; }).slice(0, MAX_CARDS) : [] };
    var seen = {}, left = MAX_CARDS;
    var columns = state && Array.isArray(state.columns) ? state.columns.slice(0, MAX_COLUMNS) : [];
    columns.forEach(function (column, n) {
      if (!column || typeof column !== "object") return;
      var id = str(column.id || "c" + (n + 1), 40), cards = [];
      while (seen["col:" + id]) id += "-2";
      seen["col:" + id] = true;
      (Array.isArray(column.cards) ? column.cards : []).forEach(function (card) {
        if (!card || left <= 0) return;
        if (typeof card === "string") card = { text: card };
        var text = str(card.text || card.title, MAX_TEXT).trim();
        if (!text) return;
        var cid = str(card.id, 40) || newId();
        while (seen[cid]) cid = newId();
        seen[cid] = true;
        left--;
        cards.push({ id: cid, text: text, tags: (Array.isArray(card.tags) ? card.tags : []).slice(0, 8).map(function (tag) {
          return str(tag, 32).replace(/^#/, "");
        }).filter(Boolean), due: str(card.due, 30) });
      });
      out.columns.push({ id: id, title: str(column.title || column.name, 60) || "…", cards: cards });
    });
    return out;
  }

  function newId() {
    var part = "";
    try {
      var bytes = new Uint8Array(6);
      root.crypto.getRandomValues(bytes);
      bytes.forEach(function (b) { part += (b % 36).toString(36); });
    } catch (error) { part = Math.random().toString(36).slice(2, 8); }
    return "u" + Date.now().toString(36) + part;
  }

  function find(state, id) {
    for (var c = 0; c < state.columns.length; c++) {
      var cards = state.columns[c].cards;
      for (var i = 0; i < cards.length; i++) if (cards[i].id === id) return { column: c, index: i, card: cards[i] };
    }
    return null;
  }

  function move(state, id, columnIndex, index) {
    var at = find(state, id);
    if (!at || columnIndex < 0 || columnIndex >= state.columns.length) return false;
    var target = state.columns[columnIndex].cards;
    var room = target.length - (at.column === columnIndex ? 1 : 0);
    index = Math.max(0, Math.min(index, room));
    if (at.column === columnIndex && at.index === index) return false;
    state.columns[at.column].cards.splice(at.index, 1);
    target.splice(index, 0, at.card);
    return true;
  }

  function merge(stored, source) {
    if (!stored || !Array.isArray(stored.columns)) return copy(source);
    var kept = clean(stored);
    if (kept.sig === undefined || kept.sig === source.sig) return kept;
    var inSource = {};
    source.columns.forEach(function (column, c) {
      column.cards.forEach(function (card, i) { inSource[card.id] = { column: c, index: i, card: card }; });
    });
    // columns: the source's, in its order, with the stored cards; then the stored ones the source does not have
    var byId = {};
    kept.columns.forEach(function (column) { byId[column.id] = column; });
    var columns = source.columns.map(function (column) {
      var old = byId[column.id];
      delete byId[column.id];
      return { id: column.id, title: column.title, cards: old ? old.cards : [] };
    });
    Object.keys(byId).forEach(function (id) { columns.push(byId[id]); });
    var gone = kept.gone.filter(function (id) { return inSource[id]; });           // deleted on the page: not back
    var out = { columns: columns, sig: source.sig, gone: gone }, present = {};
    out.columns.forEach(function (column) {
      column.cards = column.cards.filter(function (card) {
        if (card.id.charAt(0) === "s" && !inSource[card.id]) return false;          // gone from the source
        present[card.id] = true;                                                    // as the viewers left it
        return true;
      });
    });
    Object.keys(inSource).forEach(function (id) {
      if (present[id] || gone.indexOf(id) >= 0) return;
      var at = inSource[id];
      var cards = out.columns[at.column].cards;
      cards.splice(Math.min(at.index, cards.length), 0, copy(at.card));
    });
    return out;
  }

  function pad(n) { return (n < 10 ? "0" : "") + n; }

  function isoDay(text) {
    var m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(text);
    if (m) return m[1] + "-" + pad(+m[2]) + "-" + pad(+m[3]);
    m = /^(\d{1,2})[\/.](\d{1,2})(?:[\/.](\d{2}|\d{4}))?$/.exec(text);
    if (!m) return "";
    var year = m[3] ? (m[3].length === 2 ? 2000 + +m[3] : +m[3]) : new Date().getFullYear();
    if (+m[2] < 1 || +m[2] > 12 || +m[1] < 1 || +m[1] > 31) return "";
    return year + "-" + pad(+m[2]) + "-" + pad(+m[1]);
  }

  function card(text) {
    var tags = [], due = "";
    var rest = String(text).replace(/(^|\s)@(\S+)/, function (whole, space, value) {
      due = isoDay(value.replace(/[.,;]$/, "")) || value; return space;
    });
    rest = rest.replace(/(^|\s)#([^\s#\d][^\s#]{0,30})/gu, function (whole, space, tag) {
      tag = tag.toLowerCase();
      if (tags.indexOf(tag) < 0) tags.push(tag);
      return space;
    });
    return { text: rest.replace(/\s+/g, " ").trim().slice(0, MAX_TEXT), tags: tags.slice(0, 8), due: due.slice(0, 30) };
  }

  function due(value, today) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return "";
    if (value < today) return "late";
    var a = Date.UTC(+today.slice(0, 4), +today.slice(5, 7) - 1, +today.slice(8, 10));
    var b = Date.UTC(+value.slice(0, 4), +value.slice(5, 7) - 1, +value.slice(8, 10));
    return (b - a) / 86400000 <= 3 ? "soon" : "";
  }

  root.CarlEgidBoard = { merge: merge, card: card, newId: newId, find: find, move: move, due: due, clean: clean,
                         copy: copy };
})(typeof window !== "undefined" ? window : globalThis);
