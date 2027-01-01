// The spreadsheet kind, the functions of the formula engine (formula.js): CarlEgidFormula.FUNCTIONS[name](args,
// book, sheet, nodes) where an argument is a value or an array (a CarlEgidFormula.Range or Matrix). Errors inside a
// range propagate like Excel's: SUM over a #DIV/0! is #DIV/0!; COUNT, COUNTA and the *IF functions skip them.
// The shared helpers are CarlEgidFormula.lib (used by formula_math.js, formula_text.js, formula_lookup.js and
// formula_dates.js, which add the other functions).
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula;
  var err = F.err, isErr = F.isErr, toNumber = F.toNumber, toText = F.toText, toBool = F.toBool;
  var DAY_MS = 86400000, EPOCH = Date.UTC(1899, 11, 30);

  function isRange(v) { return F.isArray(v); }
  function scalar(v) {
    if (isRange(v)) return v.rows() === 1 && v.cols() === 1 ? v.at(0, 0) : err("#VALUE!");
    return v;
  }
  function flat(args) {
    var out = [];
    args.forEach(function (a) { if (isRange(a)) out.push.apply(out, a.values()); else out.push(a); });
    return out;
  }
  // the numbers of the arguments: in a range only real numbers count, a direct argument is coerced
  function numbers(args) {
    var out = [];
    for (var i = 0; i < args.length; i++) {
      var a = args[i];
      if (isRange(a)) {
        var vs = a.values();
        for (var j = 0; j < vs.length; j++) {
          if (isErr(vs[j])) return vs[j];
          if (typeof vs[j] === "number") out.push(vs[j]);
        }
      } else if (a !== null) {
        var n = toNumber(a);
        if (isErr(n)) return n;
        out.push(n);
      }
    }
    return out;
  }
  function num(v) { return toNumber(scalar(v)); }
  function text(v) { var s = scalar(v); return isErr(s) ? s : toText(s); }
  function firstError(list) { for (var i = 0; i < list.length; i++) if (isErr(list[i])) return list[i]; return null; }
  function need(args, low, high) { return args.length < low || args.length > (high === undefined ? low : high); }

  function wildcard(text) {
    return new RegExp("^" + text.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/~\*/g, "\u0001").replace(/~\?/g, "\u0002")
      .replace(/\*/g, "[\\s\\S]*").replace(/\?/g, "[\\s\\S]").replace(/\u0001/g, "\\*").replace(/\u0002/g, "\\?") + "$", "i");
  }
  // ----- criteria (SUMIF, COUNTIF, AVERAGEIF) --------------------------------------------------------------------
  function criterion(spec) {
    var c = scalar(spec);
    if (typeof c === "number" || typeof c === "boolean") return function (v) { return F.compare(v, c) === 0 && v !== null; };
    var s = toText(c), m = /^(<=|>=|<>|<|>|=)?(.*)$/.exec(s), op = m[1] || "=", rest = m[2];
    var target = rest !== "" && !isNaN(Number(rest)) ? Number(rest) : rest;
    if (typeof target === "string" && (op === "=" || op === "<>") && /[*?]/.test(target)) {
      var re = wildcard(target);
      return function (v) { var hit = re.test(toText(v)); return op === "=" ? hit : !hit; };
    }
    return function (v) {
      if (target === "" && op === "=") return v === null || v === "";
      if (typeof target === "number" && typeof v !== "number") return op === "<>";
      var r = F.compare(v === null ? (typeof target === "number" ? 0 : "") : v, target);
      return op === "=" ? r === 0 : op === "<>" ? r !== 0 : op === "<" ? r < 0 : op === ">" ? r > 0 : op === "<=" ? r <= 0 : r >= 0;
    };
  }
  function ifAggregate(args, mode) {
    if (need(args, 2, 3) || !isRange(args[0])) return err("#VALUE!");
    var test = criterion(args[1]), range = args[0], values = isRange(args[2]) ? args[2] : range;
    var sum = 0, count = 0;
    for (var r = 0; r < range.rows(); r++) {
      for (var c = 0; c < range.cols(); c++) {
        if (!test(range.at(r, c))) continue;
        if (mode === "count") { count++; continue; }
        var v = r < values.rows() && c < values.cols() ? values.at(r, c) : null;
        if (isErr(v)) return v;
        if (typeof v === "number") { sum += v; count++; }
      }
    }
    if (mode === "count") return count;
    if (mode === "sum") return sum;
    return count ? sum / count : err("#DIV/0!");
  }

  // ----- lookup ------------------------------------------------------------------------------------------------
  function findIn(list, wanted, mode) {
    // mode 0 exact (wildcards on text), 1 largest <= wanted (sorted ascending), -1 smallest >= wanted
    if (mode === 0) {
      var re = typeof wanted === "string" && /[*?]/.test(wanted) ? wildcard(wanted) : null;
      for (var i = 0; i < list.length; i++) {
        if (re ? re.test(toText(list[i])) : list[i] !== null && F.compare(list[i], wanted) === 0) return i;
      }
      return -1;
    }
    var best = -1;
    for (var j = 0; j < list.length; j++) {
      if (list[j] === null) continue;
      var c = F.compare(list[j], wanted);
      if (c === 0) return j;
      if (mode === 1 && c < 0) best = j;
      if (mode === -1 && c > 0 && (best < 0 || F.compare(list[j], list[best]) < 0)) best = j;
    }
    return best;
  }
  function column(range, c) { var out = []; for (var r = 0; r < range.rows(); r++) out.push(range.at(r, c)); return out; }
  function row(range, r) { var out = []; for (var c = 0; c < range.cols(); c++) out.push(range.at(r, c)); return out; }
  function line(range) { return range.cols() === 1 ? column(range, 0) : row(range, 0); }

  // ----- dates and TEXT ----------------------------------------------------------------------------------------
  function serialNow(withTime) {
    var d = new Date(), local = Date.UTC(d.getFullYear(), d.getMonth(), d.getDate(), d.getHours(), d.getMinutes(), d.getSeconds());
    var serial = (local - EPOCH) / DAY_MS;
    return withTime ? serial : Math.floor(serial);
  }
  function dateParts(serial) {
    var d = new Date(EPOCH + Math.round(serial * DAY_MS));
    return { y: d.getUTCFullYear(), m: d.getUTCMonth() + 1, d: d.getUTCDate(), H: d.getUTCHours(), M: d.getUTCMinutes() };
  }
  function pad(n, w) { var s = String(n); while (s.length < w) s = "0" + s; return s; }
  function group(intText) { return intText.replace(/\B(?=(\d{3})+(?!\d))/g, ","); }
  function formatNumber(n, pattern) {
    var percent = /%$/.test(pattern), body = pattern.replace(/%$/, ""), dot = body.indexOf(".");
    var decimals = dot < 0 ? 0 : body.length - dot - 1, value = percent ? n * 100 : n;
    var fixed = Math.abs(value).toFixed(decimals), parts = fixed.split(".");
    var whole = body.indexOf(",") >= 0 ? group(parts[0]) : parts[0];
    return (value < 0 ? "-" : "") + whole + (parts[1] ? "." + parts[1] : "") + (percent ? "%" : "");
  }
  function formatText(value, pattern) {
    var p = String(pattern);
    if (/[dmyhs]/i.test(p) && !/^[#0.,%]+$/.test(p)) {
      var n = toNumber(value);
      if (isErr(n)) return n;
      var t = dateParts(n);
      return p.replace(/yyyy|yy|mm|dd|d|m|hh|nn|ss/gi, function (tok) {
        var low = tok.toLowerCase();
        return low === "yyyy" ? String(t.y) : low === "yy" ? pad(t.y % 100, 2) : low === "mm" ? pad(t.m, 2)
          : low === "dd" ? pad(t.d, 2) : low === "d" ? String(t.d) : low === "m" ? String(t.m)
          : low === "hh" ? pad(t.H, 2) : low === "nn" ? pad(t.M, 2) : "00";
      });
    }
    if (/^[#0.,%]+$/.test(p)) {
      var x = toNumber(value);
      return isErr(x) ? x : formatNumber(x, p.replace(/#/g, "0").replace(/^0+(?=0)/, "0").replace(/,0+$/, ""));
    }
    return toText(value);
  }

  // ----- the table ---------------------------------------------------------------------------------------------
  var FUNCTIONS = {
    SUM: function (a) { var n = numbers(a); return isErr(n) ? n : n.reduce(function (s, x) { return s + x; }, 0); },
    AVERAGE: function (a) {
      var n = numbers(a);
      if (isErr(n)) return n;
      return n.length ? n.reduce(function (s, x) { return s + x; }, 0) / n.length : err("#DIV/0!");
    },
    MIN: function (a) { var n = numbers(a); return isErr(n) ? n : n.length ? Math.min.apply(null, n) : 0; },
    MAX: function (a) { var n = numbers(a); return isErr(n) ? n : n.length ? Math.max.apply(null, n) : 0; },
    COUNT: function (a) {
      return flat(a).filter(function (v) { return typeof v === "number"; }).length;
    },
    COUNTA: function (a) {
      return flat(a).filter(function (v) { return v !== null && v !== ""; }).length;
    },
    IF: function (a) {
      if (need(a, 1, 3)) return err("#VALUE!");
      var c = toBool(scalar(a[0]));
      if (isErr(c)) return c;
      return c ? (a.length > 1 ? scalar(a[1]) : true) : (a.length > 2 ? scalar(a[2]) : false);
    },
    IFERROR: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var v = scalar(a[0]);
      return isErr(v) ? scalar(a[1]) : v;
    },
    ROUND: function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var x = num(a[0]), d = a.length > 1 ? num(a[1]) : 0;
      if (isErr(x)) return x;
      if (isErr(d)) return d;
      var f = Math.pow(10, Math.trunc(d)), r = Math.round(Math.abs(x) * f + 1e-9) / f;
      return x < 0 ? -r : r;
    },
    ABS: function (a) { var x = need(a, 1) ? err("#VALUE!") : num(a[0]); return isErr(x) ? x : Math.abs(x); },
    SQRT: function (a) {
      var x = need(a, 1) ? err("#VALUE!") : num(a[0]);
      return isErr(x) ? x : x < 0 ? err("#NUM!") : Math.sqrt(x);
    },
    LEN: function (a) { var s = need(a, 1) ? err("#VALUE!") : text(a[0]); return isErr(s) ? s : s.length; },
    UPPER: function (a) { var s = need(a, 1) ? err("#VALUE!") : text(a[0]); return isErr(s) ? s : s.toUpperCase(); },
    LOWER: function (a) { var s = need(a, 1) ? err("#VALUE!") : text(a[0]); return isErr(s) ? s : s.toLowerCase(); },
    CONCAT: function (a) {
      var list = flat(a), bad = firstError(list);
      return bad || list.map(toText).join("");
    },
    TEXT: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var v = scalar(a[0]), p = text(a[1]);
      return isErr(v) ? v : isErr(p) ? p : formatText(v, p);
    },
    TODAY: function () { return serialNow(false); },
    NOW: function () { return serialNow(true); },
    AND: function (a) {
      var list = flat(a).filter(function (v) { return v !== null; }), bad = firstError(list);
      if (bad) return bad;
      if (!list.length) return err("#VALUE!");
      for (var i = 0; i < list.length; i++) { var b = toBool(list[i]); if (isErr(b)) return b; if (!b) return false; }
      return true;
    },
    OR: function (a) {
      var list = flat(a).filter(function (v) { return v !== null; }), bad = firstError(list);
      if (bad) return bad;
      if (!list.length) return err("#VALUE!");
      for (var i = 0; i < list.length; i++) { var b = toBool(list[i]); if (isErr(b)) return b; if (b) return true; }
      return false;
    },
    NOT: function (a) { var b = need(a, 1) ? err("#VALUE!") : toBool(scalar(a[0])); return isErr(b) ? b : !b; },
    VLOOKUP: function (a) {
      if (need(a, 3, 4) || !isRange(a[1])) return err("#VALUE!");
      var wanted = scalar(a[0]), index = num(a[2]), approximate = a.length > 3 && a[3] !== null ? toBool(scalar(a[3])) : true;
      if (isErr(wanted)) return wanted;
      if (isErr(index)) return index;
      if (index < 1 || index > a[1].cols()) return err("#REF!");
      var at = findIn(column(a[1], 0), wanted, approximate ? 1 : 0);
      return at < 0 ? err("#N/A") : a[1].at(at, Math.trunc(index) - 1);
    },
    XLOOKUP: function (a) {
      if (need(a, 3, 5) || !isRange(a[1]) || !isRange(a[2])) return err("#VALUE!");
      var wanted = scalar(a[0]);
      if (isErr(wanted)) return wanted;
      var mode = a.length > 4 && a[4] !== null ? num(a[4]) : 0, list = line(a[1]);
      var at = findIn(list, wanted, mode === -1 ? 1 : mode === 1 ? -1 : 0);
      if (at < 0) return a.length > 3 && a[3] !== null ? scalar(a[3]) : err("#N/A");
      return a[2].cols() === 1 ? a[2].at(at, 0) : a[2].at(0, at);
    },
    INDEX: function (a) {
      if (need(a, 2, 3) || !isRange(a[0])) return err("#VALUE!");
      var r = num(a[1]), c = a.length > 2 && a[2] !== null ? num(a[2]) : 1, range = a[0];
      if (isErr(r)) return r;
      if (isErr(c)) return c;
      if (range.rows() === 1 && a.length === 2) { c = r; r = 1; }
      if (r < 1 || c < 1 || r > range.rows() || c > range.cols()) return err("#REF!");
      return range.at(Math.trunc(r) - 1, Math.trunc(c) - 1);
    },
    MATCH: function (a) {
      if (need(a, 2, 3) || !isRange(a[1])) return err("#VALUE!");
      var wanted = scalar(a[0]), mode = a.length > 2 && a[2] !== null ? num(a[2]) : 1;
      if (isErr(wanted)) return wanted;
      var at = findIn(line(a[1]), wanted, mode > 0 ? 1 : mode < 0 ? -1 : 0);
      return at < 0 ? err("#N/A") : at + 1;
    },
    SUMIF: function (a) { return ifAggregate(a, "sum"); },
    COUNTIF: function (a) { return ifAggregate(a, "count"); },
    AVERAGEIF: function (a) { return ifAggregate(a, "average"); }
  };
  FUNCTIONS.CONCATENATE = FUNCTIONS.CONCAT;
  Object.keys(FUNCTIONS).forEach(function (name) { F.FUNCTIONS[name] = FUNCTIONS[name]; });
  F.lib = { isRange: isRange, scalar: scalar, flat: flat, numbers: numbers, num: num, text: text, firstError: firstError,
            need: need, criterion: criterion, findIn: findIn, column: column, row: row, line: line, wildcard: wildcard,
            serialNow: serialNow, pad: pad, DAY_MS: DAY_MS };
  F.formatText = formatText;
  F.formatNumber = formatNumber;
  F.dateParts = dateParts;
  F.EPOCH = EPOCH;
})(typeof window !== "undefined" ? window : globalThis);
