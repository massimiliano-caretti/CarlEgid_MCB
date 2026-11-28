// The spreadsheet kind, text, logical and information functions of the formula engine (after
// formula_functions.js): LEFT RIGHT MID FIND SEARCH SUBSTITUTE REPLACE TRIM PROPER REPT TEXTJOIN SPLIT / TEXTSPLIT
// TEXTBEFORE TEXTAFTER VALUE EXACT CHAR CODE CLEAN FIXED; IFS SWITCH XOR IFNA TRUE FALSE NA; ISBLANK ISNUMBER ISTEXT
// ISERROR ISERR ISNA ISLOGICAL ISEVEN ISODD ISNONTEXT TYPE ERROR.TYPE.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, L = F.lib;
  var err = F.err, isErr = F.isErr, toText = F.toText, toBool = F.toBool;
  var scalar = L.scalar, num = L.num, text = L.text, need = L.need, flat = L.flat;

  function strings(a, count) {                      // the first `count` arguments as text, or the first error
    var out = [];
    for (var i = 0; i < count; i++) {
      var s = i < a.length && a[i] !== null ? text(a[i]) : "";
      if (isErr(s)) return s;
      out.push(s);
    }
    return out;
  }
  function count(v, fallback) {                     // a character count argument (missing -> fallback)
    if (v === null || v === undefined) return fallback;
    var n = num(v);
    return isErr(n) ? n : n < 0 ? err("#VALUE!") : Math.floor(n);
  }
  function side(fromRight) {
    return function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var s = text(a[0]), n = count(a.length > 1 ? a[1] : null, 1);
      if (isErr(s)) return s;
      if (isErr(n)) return n;
      return fromRight ? (n ? s.slice(-n) : "") : s.slice(0, n);
    };
  }
  function finder(insensitive) {
    return function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var s = strings(a, 2), start = a.length > 2 && a[2] !== null ? num(a[2]) : 1;
      if (isErr(s)) return s;
      if (isErr(start)) return start;
      if (start < 1 || start > s[1].length + 1) return err("#VALUE!");
      var at;
      if (insensitive) {
        var re = L.wildcard(s[0]), source = re.source.slice(1, -1), found = new RegExp(source, "i").exec(s[1].slice(start - 1));
        at = found ? found.index + start - 1 : -1;
      } else at = s[1].indexOf(s[0], start - 1);
      return at < 0 ? err("#VALUE!") : at + 1;
    };
  }
  function cut(after) {                             // TEXTBEFORE / TEXTAFTER (text, delimiter, [instance])
    return function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var s = strings(a, 2), n = a.length > 2 && a[2] !== null ? num(a[2]) : 1;
      if (isErr(s)) return s;
      if (isErr(n)) return n;
      var d = s[1], parts = d ? s[0].split(d) : [s[0]];
      n = Math.trunc(n);
      if (!n || Math.abs(n) >= parts.length) return err("#N/A");
      var at = n > 0 ? n : parts.length + n;
      return after ? parts.slice(at).join(d) : parts.slice(0, at).join(d);
    };
  }
  function is(test) {
    return function (a) { return need(a, 1) ? err("#VALUE!") : test(scalar(a[0])); };
  }
  function parseNumber(s, decimal, group) {
    var t = String(s).trim().replace(/\s/g, "");
    if (group) t = t.split(group).join("");
    if (decimal && decimal !== ".") t = t.split(decimal).join(".");
    var percent = /%$/.test(t), cur = t.replace(/^[€$£]|[€$£]$/g, "").replace(/%$/, "");
    var n = Number(cur);
    if (cur === "" || isNaN(n)) return err("#VALUE!");
    return percent ? n / 100 : n;
  }
  var ERROR_TYPES = { "#NULL!": 1, "#DIV/0!": 2, "#VALUE!": 3, "#REF!": 4, "#NAME?": 5, "#NUM!": 6, "#N/A": 7, "#SPILL!": 9, "#CALC!": 14 };

  var FUNCTIONS = {
    LEFT: side(false), RIGHT: side(true),
    MID: function (a) {
      if (need(a, 3)) return err("#VALUE!");
      var s = text(a[0]), start = num(a[1]), n = count(a[2], 0);
      if (isErr(s)) return s;
      if (isErr(start)) return start;
      if (isErr(n)) return n;
      return start < 1 ? err("#VALUE!") : s.substr(Math.floor(start) - 1, n);
    },
    FIND: finder(false), SEARCH: finder(true),
    SUBSTITUTE: function (a) {
      if (need(a, 3, 4)) return err("#VALUE!");
      var s = strings(a, 3);
      if (isErr(s)) return s;
      if (!s[1]) return s[0];
      if (a.length < 4 || a[3] === null) return s[0].split(s[1]).join(s[2]);
      var n = num(a[3]), at = -1;
      if (isErr(n) || n < 1) return err("#VALUE!");
      for (var i = 0; i < n; i++) { at = s[0].indexOf(s[1], at + 1); if (at < 0) return s[0]; }
      return s[0].slice(0, at) + s[2] + s[0].slice(at + s[1].length);
    },
    REPLACE: function (a) {
      if (need(a, 4)) return err("#VALUE!");
      var s = text(a[0]), start = num(a[1]), n = count(a[2], 0), put = text(a[3]);
      if (isErr(s)) return s;
      if (isErr(start) || start < 1) return err("#VALUE!");
      if (isErr(n)) return n;
      if (isErr(put)) return put;
      return s.slice(0, start - 1) + put + s.slice(start - 1 + n);
    },
    TRIM: function (a) { var s = need(a, 1) ? err("#VALUE!") : text(a[0]); return isErr(s) ? s : s.replace(/ +/g, " ").trim(); },
    CLEAN: function (a) {
      var s = need(a, 1) ? err("#VALUE!") : text(a[0]);
      return isErr(s) ? s : s.replace(/[\u0000-\u001f]/g, "");
    },
    PROPER: function (a) {
      var s = need(a, 1) ? err("#VALUE!") : text(a[0]);
      return isErr(s) ? s : s.toLowerCase().replace(/(^|[^A-Za-zÀ-ɏ'])([a-zà-ɏ])/g, function (all, p, c) { return p + c.toUpperCase(); });
    },
    REPT: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var s = text(a[0]), n = count(a[1], 0);
      if (isErr(s)) return s;
      if (isErr(n)) return n;
      return s.length * n > 32767 ? err("#VALUE!") : s.repeat(n);
    },
    TEXTJOIN: function (a) {
      if (a.length < 3) return err("#VALUE!");
      var d = text(a[0]), skip = toBool(scalar(a[1]));
      if (isErr(d)) return d;
      if (isErr(skip)) return skip;
      var list = flat(a.slice(2)), bad = L.firstError(list);
      if (bad) return bad;
      list = list.map(toText);
      if (skip) list = list.filter(function (s) { return s !== ""; });
      var out = list.join(d);
      return out.length > 32767 ? err("#VALUE!") : out;
    },
    SPLIT: function (a) {                           // SPLIT(text, delimiters, [each character], [drop empty])
      if (need(a, 2, 4)) return err("#VALUE!");
      var s = strings(a, 2), each = a.length > 2 && a[2] !== null ? toBool(scalar(a[2])) : true;
      var drop = a.length > 3 && a[3] !== null ? toBool(scalar(a[3])) : true;
      if (isErr(s)) return s;
      if (!s[1]) return err("#VALUE!");
      var parts = each ? s[0].split(new RegExp("[" + s[1].replace(/[\]\\^-]/g, "\\$&") + "]")) : s[0].split(s[1]);
      if (drop) parts = parts.filter(function (p) { return p !== ""; });
      parts = parts.map(function (p) { var n = Number(p); return p.trim() !== "" && !isNaN(n) ? n : p; });
      return parts.length ? F.Matrix.from([parts]) : err("#VALUE!");
    },
    TEXTSPLIT: function (a) {                       // TEXTSPLIT(text, column delimiter, [row delimiter])
      if (need(a, 2, 3)) return err("#VALUE!");
      var s = strings(a, 3);
      if (isErr(s)) return s;
      var rows = s[2] ? s[0].split(s[2]) : [s[0]];
      return F.Matrix.from(rows.map(function (r) { return s[1] ? r.split(s[1]) : [r]; }));
    },
    TEXTBEFORE: cut(false), TEXTAFTER: cut(true),
    VALUE: function (a) {
      if (need(a, 1)) return err("#VALUE!");
      var v = scalar(a[0]);
      if (isErr(v) || typeof v === "number") return v;
      if (typeof v === "boolean") return err("#VALUE!");
      var n = F.toNumber(v === null ? 0 : v);
      return isErr(n) ? parseNumber(v) : n;
    },
    NUMBERVALUE: function (a) {
      if (need(a, 1, 3)) return err("#VALUE!");
      var s = strings(a, 3);
      return isErr(s) ? s : parseNumber(s[0] || "0", s[1] || ".", s[2] || ",");
    },
    EXACT: function (a) { var s = need(a, 2) ? err("#VALUE!") : strings(a, 2); return isErr(s) ? s : s[0] === s[1]; },
    CHAR: function (a) {
      var n = need(a, 1) ? err("#VALUE!") : num(a[0]);
      return isErr(n) ? n : n < 1 || n > 255 ? err("#VALUE!") : String.fromCharCode(Math.floor(n));
    },
    UNICHAR: function (a) {
      var n = need(a, 1) ? err("#VALUE!") : num(a[0]);
      return isErr(n) ? n : n < 1 || n > 0x10ffff ? err("#VALUE!") : String.fromCodePoint(Math.floor(n));
    },
    CODE: function (a) {
      var s = need(a, 1) ? err("#VALUE!") : text(a[0]);
      return isErr(s) ? s : s ? s.charCodeAt(0) : err("#VALUE!");
    },
    UNICODE: function (a) {
      var s = need(a, 1) ? err("#VALUE!") : text(a[0]);
      return isErr(s) ? s : s ? s.codePointAt(0) : err("#VALUE!");
    },
    FIXED: function (a) {
      if (need(a, 1, 3)) return err("#VALUE!");
      var x = num(a[0]), d = a.length > 1 && a[1] !== null ? num(a[1]) : 2, plain = a.length > 2 && a[2] !== null && toBool(scalar(a[2])) === true;
      if (isErr(x)) return x;
      if (isErr(d)) return d;
      var round = F.FUNCTIONS.ROUND([x, d]), digits = Math.max(0, Math.trunc(d));
      var out = Math.abs(round).toFixed(digits);
      if (!plain) out = out.replace(/^(\d+)/, function (w) { return w.replace(/\B(?=(\d{3})+(?!\d))/g, ","); });
      return (round < 0 ? "-" : "") + out;
    },
    T: function (a) { var v = need(a, 1) ? err("#VALUE!") : scalar(a[0]); return isErr(v) ? v : typeof v === "string" ? v : ""; },
    N: function (a) {
      var v = need(a, 1) ? err("#VALUE!") : scalar(a[0]);
      return isErr(v) ? v : typeof v === "number" ? v : v === true ? 1 : 0;
    },

    // ----- logical -------------------------------------------------------------------------------------------
    IFS: function (a) {
      if (a.length < 2 || a.length % 2) return err("#VALUE!");
      for (var i = 0; i < a.length; i += 2) {
        var c = toBool(scalar(a[i]));
        if (isErr(c)) return c;
        if (c) return scalar(a[i + 1]);
      }
      return err("#N/A");
    },
    SWITCH: function (a) {
      if (a.length < 3) return err("#VALUE!");
      var v = scalar(a[0]);
      if (isErr(v)) return v;
      for (var i = 1; i + 1 < a.length; i += 2) {
        var c = scalar(a[i]);
        if (isErr(c)) return c;
        if (F.compare(v, c) === 0 && typeof v === typeof c) return scalar(a[i + 1]);
      }
      return a.length % 2 === 0 ? scalar(a[a.length - 1]) : err("#N/A");
    },
    XOR: function (a) {
      var list = flat(a).filter(function (v) { return v !== null; }), bad = L.firstError(list), on = 0;
      if (bad) return bad;
      if (!list.length) return err("#VALUE!");
      for (var i = 0; i < list.length; i++) { var b = toBool(list[i]); if (isErr(b)) return b; if (b) on++; }
      return on % 2 === 1;
    },
    IFNA: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var v = scalar(a[0]);
      return isErr(v) && v.error === "#N/A" ? scalar(a[1]) : v;
    },
    TRUE: function (a) { return a.length ? err("#VALUE!") : true; },
    FALSE: function (a) { return a.length ? err("#VALUE!") : false; },
    NA: function (a) { return a.length ? err("#VALUE!") : err("#N/A"); },

    // ----- information ---------------------------------------------------------------------------------------
    ISBLANK: is(function (v) { return v === null; }),
    ISNUMBER: is(function (v) { return typeof v === "number"; }),
    ISTEXT: is(function (v) { return typeof v === "string"; }),
    ISNONTEXT: is(function (v) { return typeof v !== "string"; }),
    ISLOGICAL: is(function (v) { return typeof v === "boolean"; }),
    ISERROR: is(function (v) { return isErr(v); }),
    ISERR: is(function (v) { return isErr(v) && v.error !== "#N/A"; }),
    ISNA: is(function (v) { return isErr(v) && v.error === "#N/A"; }),
    ISEVEN: is(function (v) { var n = F.toNumber(v); return isErr(n) ? n : Math.floor(Math.abs(n)) % 2 === 0; }),
    ISODD: is(function (v) { var n = F.toNumber(v); return isErr(n) ? n : Math.floor(Math.abs(n)) % 2 === 1; }),
    ISFORMULA: function (a, book, sheet, nodes) {
      var n = nodes && nodes[0];
      if (!n || n.type !== "cell") return err("#VALUE!");
      var s = n.sheet ? book.sheetIndex(n.sheet) : sheet, cell = book.raw(s, n.r1, n.c1);
      return !!(cell && cell.f);
    },
    TYPE: function (a) {
      if (need(a, 1)) return err("#VALUE!");
      var v = a[0];
      if (L.isRange(v) && (v.rows() > 1 || v.cols() > 1)) return 64;
      v = scalar(v);
      return isErr(v) ? 16 : typeof v === "string" ? 2 : typeof v === "boolean" ? 4 : 1;
    },
    "ERROR.TYPE": function (a) {
      var v = need(a, 1) ? err("#VALUE!") : scalar(a[0]);
      return isErr(v) && ERROR_TYPES[v.error] ? ERROR_TYPES[v.error] : err("#N/A");
    }
  };
  Object.keys(FUNCTIONS).forEach(function (name) { F.FUNCTIONS[name] = FUNCTIONS[name]; });
})(typeof window !== "undefined" ? window : globalThis);
