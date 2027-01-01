// The board kind's state, with no page in it (kinds/kanban.py inlines it before kanban_drag.js and kanban.js; the
// node tests load it alone). The state is the one kinds/kanban_text.py documents:
//   {columns: [{id, title, renamed, wip, cards: [{id, text, tags: [...], due: "YYYY-MM-DD" or text, and when set desc
//    (Markdown), checklist [{text, done}], comments [{text, at}], archived}]}], sig, gone: [ids],
//    goneCols: [column ids deleted on the page], arranged: true once columns were added, moved or deleted on the page}
// CarlEgidBoard.merge(stored, source)  the state to show: the stored one when it was made from this source (same
//                                      sig) or has no sig (written by artifact_data); else the stored one with the
//                                      source's changes brought in by card id ("s..." cards gone from the source
//                                      removed, new ones added to their column; "u..." cards, added on the page, kept)
//                                      and by column id (a column renamed, deleted or moved on the page stays so;
//                                      the source's new columns are added)
// CarlEgidBoard.card(text)             {text, tags, due} of what a viewer typed ('Call the bank #home @2027-01-15')
// CarlEgidBoard.newId()                a new id for a card added on the page ("u" + random)
// CarlEgidBoard.find(state, id)        {column, index, card} or null
// CarlEgidBoard.move(state, id, columnIndex, index)   the card moved (index in the column it lands in, the card
//                                      itself not counted); true when it moved
// CarlEgidBoard.due(value, today)      "late" | "soon" (in 3 days) | "" for a due date and today (YYYY-MM-DD)
// CarlEgidBoard.clean(state)           a state read from the db made safe to draw: lists, strings, sizes capped
(function (root) {
  "use strict";
  var MAX_COLUMNS = 12, MAX_CARDS = 300, MAX_TEXT = 280, MAX_DESC = 5000, MAX_ITEMS = 50, MAX_ITEM = 200;
  var MAX_COMMENTS = 100, MAX_COMMENT = 2000, MAX_WIP = 99;

  function copy(value) { return JSON.parse(JSON.stringify(value)); }

  function str(value, limit) { return typeof value === "string" ? value.slice(0, limit) : value == null ? "" : String(value).slice(0, limit); }

  // a card's optional parts, cleaned, only those that are set (kanban_text.extras)
  function extras(card, out) {
    var desc = str(card.desc, MAX_DESC).trim();
    if (desc) out.desc = desc;
    var list = (Array.isArray(card.checklist) ? card.checklist.slice(0, MAX_ITEMS) : []).filter(function (e) {
      return e && typeof e === "object" && str(e.text, MAX_ITEM).trim();
    }).map(function (e) { return { text: str(e.text, MAX_ITEM).trim(), done: e.done === true }; });
    if (list.length) out.checklist = list;
    var notes = (Array.isArray(card.comments) ? card.comments.slice(-MAX_COMMENTS) : []).filter(function (e) {
      return e && typeof e === "object" && str(e.text, MAX_COMMENT).trim();
    }).map(function (e) { return { text: str(e.text, MAX_COMMENT).trim(), at: str(e.at, 40) }; });
    if (notes.length) out.comments = notes;
    if (card.archived === true) out.archived = true;
    return out;
  }

  function clean(state) {
    var ids = function (list, n) { return Array.isArray(list) ? list.filter(function (id) { return typeof id === "string"; }).slice(0, n) : []; };
    var out = { columns: [], sig: state && typeof state.sig === "string" ? state.sig : undefined,
                gone: ids(state && state.gone, MAX_CARDS), goneCols: ids(state && state.goneCols, 50) };
    if (state && state.arranged === true) out.arranged = true;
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
        cards.push(extras(card, { id: cid, text: text, tags: (Array.isArray(card.tags) ? card.tags : []).slice(0, 8).map(function (tag) {
          return str(tag, 32).replace(/^#/, "");
        }).filter(Boolean), due: str(card.due, 30) }));
      });
      var made = { id: id, title: str(column.title || column.name, 60) || "…", cards: cards };
      if (column.renamed === true) made.renamed = true;
      if (typeof column.wip === "number" && column.wip % 1 === 0 && column.wip > 0 && column.wip <= MAX_WIP) made.wip = column.wip;
      out.columns.push(made);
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
    // columns: the source's in its order with the stored cards, then the stored ones the source does not have; once
    // arranged on the page, the stored order with the source's new columns put at their place. A column deleted on
    // the page does not come back, a renamed one keeps its name.
    var byId = {}, fromSource = {}, goneCols = kept.goneCols;
    kept.columns.forEach(function (column) { byId[column.id] = column; });
    source.columns.forEach(function (column) { fromSource[column.id] = column; });
    function joined(column, old) {
      var made = { id: column.id, title: old && old.renamed ? old.title : column.title, cards: old ? old.cards : [] };
      if (old && old.renamed) made.renamed = true;
      if (old && old.wip) made.wip = old.wip;
      return made;
    }
    var columns;
    if (kept.arranged) {
      columns = kept.columns.map(function (old) { return fromSource[old.id] ? joined(fromSource[old.id], old) : old; });
      source.columns.forEach(function (column, i) {
        if (!byId[column.id] && goneCols.indexOf(column.id) < 0) columns.splice(Math.min(i, columns.length), 0, joined(column, null));
      });
    } else {
      columns = source.columns.filter(function (column) { return goneCols.indexOf(column.id) < 0; }).map(function (column) {
        var old = byId[column.id];
        delete byId[column.id];
        return joined(column, old);
      });
      Object.keys(byId).forEach(function (id) { columns.push(byId[id]); });
    }
    var gone = kept.gone.filter(function (id) { return inSource[id]; });           // deleted on the page: not back
    var out = { columns: columns, sig: source.sig, gone: gone, goneCols: goneCols.filter(function (id) { return fromSource[id]; }) }, present = {};
    if (kept.arranged) out.arranged = true;
    out.columns.forEach(function (column) {
      column.cards = column.cards.filter(function (card) {
        if (card.id.charAt(0) === "s" && !inSource[card.id]) return false;          // gone from the source
        present[card.id] = true;                                                    // as the viewers left it
        return true;
      });
    });
    Object.keys(inSource).forEach(function (id) {
      if (present[id] || gone.indexOf(id) >= 0) return;
      var at = inSource[id], home = source.columns[at.column].id, target = null;
      out.columns.forEach(function (column) { if (column.id === home) target = column; });
      if (!target) return;                                                          // its column was deleted
      target.cards.splice(Math.min(at.index, target.cards.length), 0, copy(at.card));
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
