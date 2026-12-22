// The spreadsheet kind, how a value looks: number formats in the page's locale (dates and times through Intl, so
// 15/03/2023 in Italy and 3/15/2023 in the US), what typed text becomes (a date in the locale's order), and the
// conditional formats of a sheet. CarlEgidSheetFormat.*; formula.js and formula_dates.js come first.
//
//   display(value, cell, locale)     the text of a value with the cell's format (fmt, dec, cur: an ISO currency);
//                                    a formula cell without one shows =TODAY() as a date, =NOW() as date and time
//   parseInput(text, cell, locale)   the cell a typed text makes (a formula, number, percent, date, time, TRUE, text;
//                                    "12 €", "$5", "1.234,50" in the locale's separators: a number with its format)
//   rules(sheet, book, index, draft) the conditional formats of a sheet compiled once per draw -> {style(r, c, value)}
//                                    -> null or {color, fill, b, bar: [fraction, colour]}
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, DAY_MS = 86400000;

  function pageLocale() {
    var doc = root.document && root.document.documentElement;
    var tag = (doc && doc.getAttribute("data-lang")) || (root.navigator && root.navigator.language) || "en-US";
    try { return Intl.getCanonicalLocales(tag)[0]; } catch (e) { return "en-US"; }
  }
  // day before month in the locale's short date (it, fr, de, en-GB...) or not (en-US); year-first locales (ja, zh)
  // read typed dates as year first anyway
  function dayFirst(locale) {
    try {
      var parts = new Intl.DateTimeFormat(locale, { timeZone: "UTC" }).formatToParts(new Date(Date.UTC(2023, 2, 15)));
      var order = parts.filter(function (p) { return p.type === "day" || p.type === "month"; }).map(function (p) { return p.type; });
      return order[0] !== "month";
    } catch (e) { return true; }
  }
  var LOCALE = pageLocale();
  F.locale = { tag: LOCALE, dayFirst: dayFirst(LOCALE) };
  var formatters = {};
  function formatter(locale, kind) {
    var k = locale + "|" + kind;
    if (!formatters[k]) {
      var options = kind === "date" ? { year: "numeric", month: "2-digit", day: "2-digit" }
        : kind === "time" ? { hour: "2-digit", minute: "2-digit" }
        : { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" };
      options.timeZone = "UTC";
      try { formatters[k] = new Intl.DateTimeFormat(locale, options); } catch (e) { formatters[k] = new Intl.DateTimeFormat("en-US", options); }
    }
    return formatters[k];
  }
  function decimals(cell, fallback) { return typeof cell.dec === "number" ? cell.dec : fallback; }
  // the format a formula's result takes when the cell has none (as Excel and Sheets give =TODAY() a date format)
  var DATED = { TODAY: "date", DATE: "date", DATEVALUE: "date", EDATE: "date", EOMONTH: "date", WORKDAY: "date",
                "WORKDAY.INTL": "date", NOW: "datetime", TIME: "time", TIMEVALUE: "time" }, implied = {}, impliedCount = 0;
  function impliedFormat(formula) {
    if (typeof formula !== "string") return undefined;
    if (formula in implied) return implied[formula];
    if (++impliedCount > 5000) { implied = {}; impliedCount = 0; }
    var m = /^=\s*([A-Za-z_\u00C0-\u024F][A-Za-z0-9_.\u00C0-\u024F]*)\s*\(/.exec(formula);
    return (implied[formula] = m ? DATED[F.canonical ? F.canonical(m[1].toUpperCase()) : m[1].toUpperCase()] : undefined);
  }
  var money = {};
  function currency(locale, code, d) {
    var k = locale + "|" + code + "|" + d;
    if (!money[k]) {
      try { money[k] = new Intl.NumberFormat(locale, { style: "currency", currency: code, minimumFractionDigits: d, maximumFractionDigits: d }); }
      catch (e) { money[k] = new Intl.NumberFormat("en-US", { style: "currency", currency: "EUR", minimumFractionDigits: d, maximumFractionDigits: d }); }
    }
    return money[k];
  }
  function display(value, cell, locale) {
    cell = cell || {};
    locale = locale || LOCALE;
    if (F.isErr(value)) return value.error;
    if (value === null || value === undefined) return "";
    if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
    if (typeof value !== "number") return String(value);
    var fmt = cell.fmt || (cell.f ? impliedFormat(cell.f) : undefined);
    if (fmt === "currency" && /^[A-Z]{3}$/.test(cell.cur || "")) return currency(locale, cell.cur, decimals(cell, 2)).format(value);
    if (fmt === "number" || fmt === "currency") {
      var d = decimals(cell, 2), text = value.toLocaleString(locale, { minimumFractionDigits: d, maximumFractionDigits: d });
      return fmt === "currency" ? text + " €" : text;
    }
    if (fmt === "percent") {
      var p = decimals(cell, 0);
      return (value * 100).toLocaleString(locale, { minimumFractionDigits: p, maximumFractionDigits: p }) + "%";
    }
    if (fmt === "date" || fmt === "time" || fmt === "datetime") {
      var ms = F.EPOCH + Math.round(value * DAY_MS / 1000) * 1000;
      if (!isFinite(ms) || value < 0 || value > 2958465) return F.formatGeneral(value);
      return formatter(locale, fmt).format(new Date(ms));
    }
    return F.formatGeneral(value);
  }
  // ----- typed numbers in the locale's own way ----------------------------------------------------------------
  var SYMBOLS = { "€": "EUR", "$": "USD", "£": "GBP", "¥": "JPY" }, marks = {};
  function separators(locale) {
    if (!marks[locale]) {
      var group = ",", decimal = ".";
      try {
        new Intl.NumberFormat(locale).formatToParts(12345.6).forEach(function (p) {
          if (p.type === "group") group = p.value; else if (p.type === "decimal") decimal = p.value;
        });
      } catch (e) { /* the defaults */ }
      marks[locale] = { group: group, decimal: decimal };
    }
    return marks[locale];
  }
  function escape(text) { return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
  // "12 €", "€ 12", "-$5", "1.234,50" (it) or "1,234.50" (en) -> {v, fmt, dec, cur}; null when it is not one
  function localNumber(text, locale) {
    var s = text.replace(/[\s\u00a0\u202f]+/g, " ").trim(), cur = null, sign = 1, m;
    if ((m = /^([-+]?)\s?([€$£¥])\s?([-+]?)(.+)$/.exec(s)) || (m = /^([-+]?)(.+?)\s?([€$£¥])$/.exec(s))) {
      var symbol = /[€$£¥]/.exec(m[0])[0];
      cur = SYMBOLS[symbol];
      s = m[2] === symbol ? m[3] + m[4] : m[2];
      if (m[1] === "-") sign = -1;
    }
    if (s.charAt(0) === "-") { sign = -sign; s = s.slice(1); } else if (s.charAt(0) === "+") s = s.slice(1);
    var sep = separators(locale), g = /^[\s\u00a0\u202f]$/.test(sep.group) ? "[ \\u00a0\\u202f]" : escape(sep.group), d = escape(sep.decimal);
    var grouped = new RegExp("^\\d{1,3}(?:" + g + "\\d{3})+(?:" + d + "(\\d+))?$"), plain = new RegExp("^\\d+(?:" + d + "(\\d+))?$");
    var found = grouped.exec(s) || plain.exec(s), dec;
    if (found) {
      dec = found[1] ? found[1].length : null;
      s = s.replace(new RegExp(g, "g"), "").replace(sep.decimal, ".");
    } else if (cur && (found = /^\d+(?:\.(\d+))?$/.exec(s))) dec = found[1] ? found[1].length : null;
    else return null;
    var grouping = found[0] !== s || (dec !== null && sep.decimal !== ".");
    if (!cur && !grouping) return null;                   // a plain number: the caller's own rule
    var out = { v: sign * Number(s) };
    if (cur) { out.fmt = "currency"; out.cur = cur; if (dec !== null && dec !== 2) out.dec = Math.min(dec, 10); }
    else { out.fmt = "number"; out.dec = Math.min(dec || 0, 10); }
    return isFinite(out.v) ? out : null;
  }
  function parseInput(text, cell, locale) {
    var value = String(text);
    var out = cell ? JSON.parse(JSON.stringify(cell)) : {};
    delete out.f; delete out.v; delete out.sp; delete out.sa;
    if (value.trim() === "") return Object.keys(out).length ? out : null;
    if (out.fmt === "text") { out.v = value; return out; }
    if (value.charAt(0) === "=" && value.length > 1) {
      out.f = value;
      if (!out.fmt && impliedFormat(value)) out.fmt = impliedFormat(value);
      return out;
    }
    var trimmed = value.trim(), upper = trimmed.toUpperCase(), saved = F.locale.dayFirst, number;
    if (locale) F.locale.dayFirst = dayFirst(locale);
    var date = /^\d{4}-\d{1,2}-\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2})?)?$|^\d{1,2}[/.]\d{1,2}[/.]\d{4}$/.test(trimmed) ? F.parseDate(trimmed) : null;
    F.locale.dayFirst = saved;
    var time = /^\d{1,2}:\d{2}(:\d{2})?(\s*[AaPp][Mm])?$/.test(trimmed) ? F.parseTime(trimmed) : null;
    // "1.234" or "1.234.567" where the dot groups thousands (it, de, es...): 1234, as Excel and Sheets read it there
    var dotGroups = /^[-+]?\d{1,3}(?:\.\d{3})+$/.test(trimmed) && separators(locale || LOCALE).group === ".";
    if (upper === "TRUE" || upper === "FALSE") out.v = upper === "TRUE";
    else if (!dotGroups && /^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(trimmed)) out.v = Number(trimmed);
    else if (/^[-+]?\d+(\.\d+)?%$/.test(trimmed)) { out.v = Number(trimmed.slice(0, -1)) / 100; if (!out.fmt) out.fmt = "percent"; }
    else if (date === null && (number = localNumber(trimmed, locale || LOCALE))) {
      out.v = number.v;
      if (!out.fmt || out.fmt === "number" || number.fmt === "currency") { out.fmt = number.fmt; delete out.cur; delete out.dec; }
      if (number.cur) out.cur = number.cur;
      if (number.dec !== undefined && out.fmt === number.fmt) out.dec = number.dec;
    }
    else if (date !== null) {
      out.v = date;
      if (out.fmt !== "date" && out.fmt !== "datetime") out.fmt = date % 1 ? "datetime" : "date";
    } else if (time !== null) { out.v = time; if (out.fmt !== "time") out.fmt = "time"; }
    else out.v = value;
    return out;
  }

  // ----- conditional formats -----------------------------------------------------------------------------------
  function box(text) {
    var parts = String(text).split(":"), a = F.parseCell(parts[0]), b = parts[1] ? F.parseCell(parts[1]) : a;
    return a && b ? { r1: Math.min(a.row, b.row), c1: Math.min(a.col, b.col), r2: Math.max(a.row, b.row), c2: Math.max(a.col, b.col) } : null;
  }
  function mix(a, b, t) {
    var x = parseInt(a.slice(1), 16), y = parseInt(b.slice(1), 16), out = "#";
    for (var shift = 16; shift >= 0; shift -= 8) {
      var v = Math.round(((x >> shift) & 255) * (1 - t) + ((y >> shift) & 255) * t);
      out += (v < 16 ? "0" : "") + v.toString(16);
    }
    return out;
  }
  function numbersIn(book, index, b) {
    var out = [];
    for (var r = b.r1; r <= Math.min(b.r2, b.r1 + 200000); r++) {
      for (var c = b.c1; c <= b.c2; c++) { var v = book.cellValue(index, r, c); if (typeof v === "number") out.push(v); }
    }
    return out;
  }
  function compile(rule, book, index) {
    var b = box(rule.range);
    if (!b) return null;
    var made = { b: b, rule: rule };
    if (rule.type === "top" || rule.type === "bottom" || rule.type === "scale" || rule.type === "bar") {
      var list = numbersIn(book, index, b).sort(function (x, y) { return x - y; });
      if (!list.length) return null;
      made.min = list[0]; made.max = list[list.length - 1];
      made.mid = list[Math.floor((list.length - 1) / 2)];
      var n = Math.min(rule.n || 10, list.length);
      made.cut = rule.type === "top" ? list[list.length - n] : list[n - 1];
    }
    return made;
  }
  function test(made, value) {
    var rule = made.rule, kind = rule.type;
    if (F.isErr(value) || value === null) return false;
    if (kind === "text") return F.toText(value).toLowerCase().indexOf(String(rule.text).toLowerCase()) >= 0;
    if (kind === "top") return typeof value === "number" && value >= made.cut;
    if (kind === "bottom") return typeof value === "number" && value <= made.cut;
    var c = F.compare(value, rule.value);
    if (typeof rule.value === "number" && typeof value !== "number") return kind === "ne";
    switch (kind) {
      case "gt": return c > 0;
      case "lt": return c < 0;
      case "ge": return c >= 0;
      case "le": return c <= 0;
      case "eq": return c === 0;
      case "ne": return c !== 0;
      case "between": {
        var lo = rule.value, hi = rule.value2;
        if (F.compare(lo, hi) > 0) { var t = lo; lo = hi; hi = t; }
        return F.compare(value, lo) >= 0 && F.compare(value, hi) <= 0;
      }
    }
    return false;
  }
  // draft {index, rule}: a rule being written, drawn in place of rule `index` (-1: after the others), not kept
  function rules(sheet, book, index, draft) {
    var list = (sheet.cf || []).slice();
    if (draft && draft.rule) { if (draft.index >= 0 && draft.index < list.length) list[draft.index] = draft.rule; else list.push(draft.rule); }
    var compiled = list.map(function (rule) { return compile(rule, book, index); }).filter(Boolean);
    return {
      any: compiled.length > 0,
      style: function (r, c, value) {
        var out = null;
        for (var i = 0; i < compiled.length; i++) {
          var m = compiled[i], b = m.b;
          if (r < b.r1 || r > b.r2 || c < b.c1 || c > b.c2) continue;
          var kind = m.rule.type;
          if (kind === "scale" || kind === "bar") {
            if (typeof value !== "number") continue;
            var span = m.max - m.min, t = span ? (value - m.min) / span : 1;
            out = out || {};
            if (kind === "bar") { out.bar = [Math.max(0.02, Math.min(1, t)), m.rule.color]; continue; }
            var colors = m.rule.colors;
            if (colors.length === 3) {
              var half = m.mid - m.min, top = m.max - m.mid;
              out.fill = value <= m.mid ? mix(colors[0], colors[1], half ? (value - m.min) / half : 1)
                : mix(colors[1], colors[2], top ? (value - m.mid) / top : 1);
            } else out.fill = mix(colors[0], colors[1], t);
            continue;
          }
          if (!test(m, value)) continue;
          out = out || {};
          if (m.rule.fill) out.fill = m.rule.fill;
          if (m.rule.color) out.color = m.rule.color;
          if (m.rule.b) out.b = true;
        }
        return out;
      }
    };
  }

  root.CarlEgidSheetFormat = { display: display, parseInput: parseInput, rules: rules, box: box, dayFirst: dayFirst,
                               impliedFormat: impliedFormat, localNumber: localNumber,
                               locale: function () { return LOCALE; } };
})(typeof window !== "undefined" ? window : globalThis);
