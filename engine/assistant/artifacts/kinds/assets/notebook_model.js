// The notebook kind (CodiCEBook), the model: the cells read from the page's #nb-data island (kinds/notebook.py
// payload: each cell's exact text and what lies around them) and written back as notebook.ipynb. An untouched cell
// keeps its exact text, so a save changes only what was edited (a notebook saved untouched is the same bytes).
// No DOM: it runs in a page and in node's tests alike.
//
//   CodiCEBookModel.load(payload)        -> model {cells, kernel, language, digest, minor, ...}
//   model.cells[i]                       {key, raw (null when changed), data (parsed on first use)}
//   model.cell(i) / model.source(i) / model.setSource(i, text) / model.setType(i, type)
//   model.insert(index, type, text) / model.remove(index) -> the removed cell / model.move(from, to)
//   model.serialize()                    the notebook.ipynb text; model.commit() after it was saved
//   model.draft() / model.applyDraft(d)  the unsaved changes as a small object (sources only) and back
//   model.outOfOrder()                   true when the stored execution counts do not rise from top to bottom
//   model.setLanguage(key)               python | julia | r, while no code cell has code (rewrites the metadata)
//   model.setOutputs(i, outputs, count, mark)   a code cell's outputs and execution count after a run on this machine,
//                                        mark (or null) in its metadata.codicebook: {kernel, session}
//   model.getNotebookMeta(name)          one key of the notebook's own metadata (codicebook_untitled: not named yet)
//   model.setNotebookMeta(name, value)   one key of the notebook's own metadata (metadata.codicebook: the kernel used)
//   CodiCEBookModel.lines(text)          the nbformat list form of a source
(function (root) {
  "use strict";
  var KERNELS = {
    python: { spec: { display_name: "Python 3 (ipykernel)", language: "python", name: "python3" },
              info: { file_extension: ".py", mimetype: "text/x-python", name: "python" } },
    julia: { spec: { display_name: "Julia", language: "julia", name: "julia" },
             info: { file_extension: ".jl", mimetype: "application/julia", name: "julia" } },
    r: { spec: { display_name: "R", language: "R", name: "ir" },
         info: { file_extension: ".r", mimetype: "text/x-r-source", name: "R" } }
  };

  function lines(text) {
    var out = String(text).split("\n");
    var result = [];
    for (var i = 0; i < out.length; i++) {
      if (i < out.length - 1) result.push(out[i] + "\n");
      else if (out[i]) result.push(out[i]);
    }
    return result;
  }

  function sourceOf(data) {
    var source = data && data.source;
    return Array.isArray(source) ? source.join("") : String(source || "");
  }

  function unit(indent) {
    if (indent === null || indent === undefined) return null;
    return typeof indent === "string" ? indent : new Array(indent + 1).join(" ");
  }

  function randomId(used) {
    var id;
    do { id = Math.floor(Math.random() * 0xffffffff).toString(16); id = ("00000000" + id).slice(-8); } while (used[id]);
    return id;
  }

  function load(payload) {
    var p = payload || {};
    var counter = 0;
    var model = {
      head: p.head || "", tail: p.tail || "", opening: p.opening || "", closing: p.closing || "",
      separators: (p.separators || []).slice(), indent: p.indent === undefined ? 1 : p.indent,
      newline: p.newline !== false, minor: p.minor || 0, kernel: p.kernel || {}, language: p.language || "python",
      digest: p.digest || "", cells: [], metaChanged: false, structureChanged: false
    };
    function wrap(raw, data) { counter += 1; return { key: "k" + counter, raw: raw, data: data || null, origin: null }; }
    (p.cells || []).forEach(function (raw, index) { var cell = wrap(raw); cell.origin = index; model.cells.push(cell); });

    function parsed(cell) { if (cell && !cell.data) cell.data = JSON.parse(cell.raw); return cell ? cell.data : null; }
    function setSourceOf(cell, text) {
      if (sourceOf(parsed(cell)) === text) return false;
      cell.data.source = lines(text);
      cell.raw = null;
      return true;
    }
    function setTypeOf(cell, type) {
      var data = parsed(cell);
      if (!data || data.cell_type === type) return false;
      var fresh = make(type, sourceOf(data));
      if (data.id) fresh.id = data.id;
      if (data.metadata) fresh.metadata = data.metadata;
      cell.data = fresh;
      cell.raw = null;
      return true;
    }
    model.cell = function (index) { return parsed(model.cells[index]); };
    model.type = function (index) { var data = model.cell(index); return data ? data.cell_type : ""; };
    model.source = function (index) { return sourceOf(model.cell(index)); };
    model.id = function (index) { var data = model.cell(index); return data && data.id ? String(data.id) : ""; };
    model.setSource = function (index, text) { return setSourceOf(model.cells[index], text); };
    model.setType = function (index, type) { return setTypeOf(model.cells[index], type); };
    function usedIds() {
      var used = {};
      for (var i = 0; i < model.cells.length; i++) { var id = model.id(i); if (id) used[id] = true; }
      return used;
    }
    function make(type, text) {
      // Jupyter's own key order (it writes the keys sorted)
      var cell = { cell_type: type };
      if (type === "code") cell.execution_count = null;
      if (model.minor >= 5) cell.id = "";
      cell.metadata = {};
      if (type === "code") cell.outputs = [];
      cell.source = lines(text || "");
      return cell;
    }
    model.insert = function (index, type, text) {
      var data = make(type === "markdown" || type === "raw" ? type : "code", text);
      if (model.minor >= 5) data.id = randomId(usedIds());
      var cell = wrap(null, data);
      model.cells.splice(index, 0, cell);
      model.structureChanged = true;
      return cell;
    };
    model.remove = function (index) {
      model.cell(index);
      model.structureChanged = true;
      return model.cells.splice(index, 1)[0];
    };
    model.restore = function (index, cell) { model.cells.splice(index, 0, cell); model.structureChanged = true; };
    model.move = function (from, to) {
      if (to < 0 || to >= model.cells.length || from === to) return false;
      var cell = model.cells.splice(from, 1)[0];
      model.cells.splice(to, 0, cell);
      model.structureChanged = true;
      return true;
    };

    function cellText(cell, index) {
      if (cell.raw !== null) return cell.raw;
      var pad = unit(model.indent);
      var text = JSON.stringify(model.cell(index), null, pad === null ? undefined : pad);
      if (pad === null) return text;
      var depth = model.opening.replace(/^[^\n]*\n/, "");      // the cells' own indentation in the file
      return text.split("\n").join("\n" + (depth || pad + pad));
    }
    function gaps(count) {
      var fallback = model.separators.length ? model.separators[0] : "," + model.opening, out = [];
      for (var i = 0; i < count - 1; i++) out.push(i < model.separators.length && !model.structureChanged ? model.separators[i] : fallback);
      return out;
    }
    model.serialize = function () {
      var texts = model.cells.map(cellText);
      if (!texts.length) return model.head + model.tail;
      var between = gaps(texts.length), out = model.head + model.opening;
      for (var i = 0; i < texts.length; i++) out += texts[i] + (i < between.length ? between[i] : "");
      return out + model.closing + model.tail;
    };
    // after a save: what was written becomes the cells' exact text (the next save splices from it)
    model.commit = function () {
      var between = gaps(model.cells.length);
      model.cells.forEach(function (cell, index) { cell.raw = cellText(cell, index); cell.origin = index; });
      model.separators = between;
      model.structureChanged = false;
      model.metaChanged = false;
    };
    model.codeless = function () {
      for (var i = 0; i < model.cells.length; i++) if (model.type(i) === "code" && model.source(i).trim()) return false;
      return true;
    };
    // the notebook's metadata changed, its head and tail written again (the cells keep their exact text)
    function rewrite(change) {
      var whole_ = JSON.parse(model.head + model.tail);
      whole_.metadata = whole_.metadata || {};
      change(whole_.metadata);
      var pad = unit(model.indent);
      var text = JSON.stringify(whole_, null, pad === null ? undefined : pad);
      var at = text.indexOf("\"cells\": [") + 10;
      model.head = text.slice(0, at);
      model.tail = text.slice(text.indexOf("]", at)) + (model.newline ? "\n" : "");
      model.metaChanged = true;
    }
    model.getNotebookMeta = function (name) {
      var now = JSON.parse(model.head + model.tail).metadata || {};
      return now[name];
    };
    model.setNotebookMeta = function (name, value) {
      var now = JSON.parse(model.head + model.tail).metadata || {};
      if (JSON.stringify(now[name]) === JSON.stringify(value)) return false;
      rewrite(function (metadata) { if (value === undefined) delete metadata[name]; else metadata[name] = value; });
      return true;
    };
    model.setOutputs = function (index, outputs, count, mark) {
      var data = model.cell(index);
      if (!data || data.cell_type !== "code") return false;
      data.outputs = outputs.map(function (output) {
        var copy = JSON.parse(JSON.stringify(output));
        delete copy.transient;
        if (copy.output_type === "stream" && typeof copy.text === "string") copy.text = lines(copy.text);
        return copy;
      });
      data.execution_count = typeof count === "number" ? count : null;
      data.metadata = data.metadata || {};
      if (mark) data.metadata.codicebook = mark; else delete data.metadata.codicebook;
      model.cells[index].raw = null;
      return true;
    };
    model.setLanguage = function (key) {
      var chosen = KERNELS[key];
      if (!chosen || key === model.language || !model.codeless()) return false;
      rewrite(function (metadata) {
        metadata.kernelspec = JSON.parse(JSON.stringify(chosen.spec));
        metadata.language_info = JSON.parse(JSON.stringify(chosen.info));
      });
      model.language = key;
      model.kernel = { name: chosen.spec.name, display_name: chosen.spec.display_name, language: chosen.spec.language };
      return true;
    };
    model.outOfOrder = function () {
      var last = -Infinity;
      for (var i = 0; i < model.cells.length; i++) {
        if (model.type(i) !== "code") continue;
        var count = model.cell(i).execution_count;
        if (typeof count !== "number") continue;
        if (count < last) return true;
        last = count;
      }
      return false;
    };
    model.dirty = function () {
      if (model.metaChanged || model.structureChanged) return true;
      for (var i = 0; i < model.cells.length; i++) if (model.cells[i].raw === null) return true;
      return false;
    };
    // the unsaved changes, small: each cell as its original index (unchanged) or [type, source]
    model.draft = function () {
      return { digest: model.digest, language: model.metaChanged ? model.language : "",
               cells: model.cells.map(function (cell, index) {
                 return cell.raw !== null && cell.origin !== null ? cell.origin : [model.type(index), model.source(index), cell.origin, model.id(index)];
               }) };
    };
    model.applyDraft = function (draft) {
      if (!draft || draft.digest !== model.digest || !Array.isArray(draft.cells)) return false;
      var original = model.cells.slice();
      if (draft.language) model.setLanguage(draft.language);
      model.cells = draft.cells.map(function (entry) {
        if (typeof entry === "number") return original[entry] || null;
        if (!Array.isArray(entry)) return null;
        var cell = typeof entry[2] === "number" ? original[entry[2]] : null;
        if (!cell) { cell = wrap(null, make(entry[0], "")); if (model.minor >= 5) cell.data.id = String(entry[3] || randomId({})); }
        setTypeOf(cell, entry[0]);
        setSourceOf(cell, String(entry[1] || ""));
        return cell;
      }).filter(Boolean);
      model.structureChanged = true;
      return true;
    };
    return model;
  }

  root.CodiCEBookModel = { load: load, lines: lines, sourceOf: sourceOf, KERNELS: KERNELS };
})(typeof window !== "undefined" ? window : globalThis);
