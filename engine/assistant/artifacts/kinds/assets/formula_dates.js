// The spreadsheet kind, date / time and finance functions of the formula engine (after formula_functions.js).
// A date is a serial day since 1899-12-30 (Excel's, from March 1900 on), a time its fraction of a day. A date
// written as text is read year first (2026-03-01) or in the page's order (CarlEgidFormula.locale.dayFirst, set by
// sheet_format.js from the browser's language; day first when unknown).
//   dates     DATE YEAR MONTH DAY WEEKDAY WEEKNUM ISOWEEKNUM EDATE EOMONTH DATEDIF NETWORKDAYS WORKDAY DAYS DAYS360
//             HOUR MINUTE SECOND TIME DATEVALUE TIMEVALUE YEARFRAC
//   finance   PMT FV PV NPV IRR RATE NPER IPMT PPMT SLN EFFECT NOMINAL (Excel's sign convention: money paid is
//             negative)
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, L = F.lib;
  var err = F.err, isErr = F.isErr, DAY_MS = L.DAY_MS, EPOCH = Date.UTC(1899, 11, 30);
  var scalar = L.scalar, num = L.num, need = L.need;
  F.locale = F.locale || { dayFirst: true };

  function serial(y, m, d) { return Math.round((Date.UTC(y, m, d) - EPOCH) / DAY_MS); }
  function parts(n) {
    var d = new Date(EPOCH + Math.floor(n + 1e-9) * DAY_MS);
    return { y: d.getUTCFullYear(), m: d.getUTCMonth(), d: d.getUTCDate(), w: d.getUTCDay() };
  }
  function lastDay(y, m) { return new Date(Date.UTC(y, m + 1, 0)).getUTCDate(); }
  // a date argument: a serial, or text read as a date
  function date(v) {
    v = scalar(v);
    if (isErr(v)) return v;
    if (typeof v === "string") { var p = parseDate(v); return p === null ? err("#VALUE!") : p; }
    var n = F.toNumber(v);
    if (isErr(n)) return n;
    return n < 0 ? err("#NUM!") : Math.floor(n + 1e-9);
  }
  function parseDate(text) {
    var s = String(text).trim(), m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(s), t = 0;
    if (m) {
      if (m[4]) t = (+m[4] * 3600 + +m[5] * 60 + +(m[6] || 0)) / 86400;
      return valid(+m[1], +m[2] - 1, +m[3]) ? serial(+m[1], +m[2] - 1, +m[3]) + t : null;
    }
    m = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})$/.exec(s);
    if (!m) return null;
    var y = +m[3] < 100 ? 2000 + +m[3] : +m[3], a = +m[1], b = +m[2];
    var day = F.locale.dayFirst ? a : b, month = F.locale.dayFirst ? b : a;
    return valid(y, month - 1, day) ? serial(y, month - 1, day) : null;
  }
  function valid(y, m, d) { return m >= 0 && m < 12 && d >= 1 && d <= lastDay(y, m); }
  function parseTime(text) {
    var m = /^(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?\s*([AaPp][Mm])?$/.exec(String(text).trim());
    if (!m) return null;
    var h = +m[1] % (m[4] ? 12 : 24) + (m[4] && /p/i.test(m[4]) ? 12 : 0);
    return (h * 3600 + +m[2] * 60 + +(m[3] || 0)) / 86400;
  }
  function timePart(v, unit) {
    v = scalar(v);
    if (typeof v === "string") { var t = parseTime(v); if (t === null) t = parseDate(v); if (t === null) return err("#VALUE!"); v = t; }
    var n = F.toNumber(v);
    if (isErr(n)) return n;
    if (n < 0) return err("#NUM!");
    var seconds = Math.round((n - Math.floor(n)) * 86400) % 86400;
    return unit === "h" ? Math.floor(seconds / 3600) : unit === "m" ? Math.floor(seconds / 60) % 60 : seconds % 60;
  }
  function dateArgs(a, count) {
    var out = [];
    for (var i = 0; i < count; i++) { var d = date(a[i]); if (isErr(d)) return d; out.push(d); }
    return out;
  }
  function holidays(v) {
    var set = {};
    if (v === undefined || v === null) return set;
    var list = L.isRange(v) ? v.values() : [v];
    list.forEach(function (x) { if (typeof x === "number") set[Math.floor(x)] = true; });
    return set;
  }
  function workday(n, off) { var w = parts(n).w; return w !== 0 && w !== 6 && !off[n]; }
  function addMonths(n, months, toEnd) {
    var p = parts(n), m = p.m + Math.trunc(months), y = p.y + Math.floor(m / 12);
    m = ((m % 12) + 12) % 12;
    return serial(y, m, toEnd ? lastDay(y, m) : Math.min(p.d, lastDay(y, m)));
  }
  function weekday(n, type) {
    var w = parts(n).w;                             // 0 = Sunday
    if (type === 1 || type === 17) return w + 1;
    if (type === 2 || type === 11) return w === 0 ? 7 : w;
    if (type === 3) return w === 0 ? 6 : w - 1;
    if (type >= 12 && type <= 16) { var start = type - 10; return ((w - start + 7) % 7) + 1; }
    return err("#NUM!");
  }
  function isoWeek(n) {
    var p = parts(n), dayOfWeek = p.w === 0 ? 7 : p.w, thursday = n - dayOfWeek + 4, ty = parts(thursday).y;
    return Math.floor((thursday - serial(ty, 0, 1)) / 7) + 1;
  }
  function days360(a, b, european) {
    var x = parts(a), y = parts(b), d1 = x.d, d2 = y.d;
    if (european) { if (d1 === 31) d1 = 30; if (d2 === 31) d2 = 30; }
    else {
      if (d1 === 31 || (x.m === 1 && d1 === lastDay(x.y, 1))) d1 = 30;
      if (d2 === 31 && d1 >= 30) d2 = 30;
    }
    return (y.y - x.y) * 360 + (y.m - x.m) * 30 + (d2 - d1);
  }

  // ----- finance -----------------------------------------------------------------------------------------------
  function finance(a, count, defaults) {            // the numeric arguments, missing ones from defaults
    var out = [];
    for (var i = 0; i < count; i++) {
      var v = i < a.length && a[i] !== null ? num(a[i]) : defaults[i];
      if (v === undefined) return err("#VALUE!");
      if (isErr(v)) return v;
      out.push(v);
    }
    return out;
  }
  function fv(r, n, pmt, pv, type) {
    if (r === 0) return -(pv + pmt * n);
    var g = Math.pow(1 + r, n);
    return -(pv * g + pmt * (1 + r * type) * (g - 1) / r);
  }
  function pmt(r, n, pv, future, type) {
    if (r === 0) return -(pv + future) / n;
    var g = Math.pow(1 + r, n);
    return -(r * (future + pv * g)) / ((1 + r * type) * (g - 1));
  }
  function ipmt(r, per, n, pv, future, type) {
    var p = pmt(r, n, pv, future, type), interest;
    if (per === 1) interest = type === 1 ? 0 : -pv;
    else interest = type === 1 ? fv(r, per - 2, p, pv, 1) - p : fv(r, per - 1, p, pv, 0);
    return interest * r;
  }
  function newton(f, guess) {                       // a root of f near guess, or null
    var x = guess;
    for (var i = 0; i < 100; i++) {
      var y = f(x), h = 1e-7, d = (f(x + h) - y) / h;
      if (!isFinite(y) || !isFinite(d) || d === 0) return null;
      var next = x - y / d;
      if (Math.abs(next - x) < 1e-10) return next;
      x = next;
    }
    return Math.abs(f(x)) < 1e-6 ? x : null;
  }

  var FUNCTIONS = {
    DATE: function (a) {
      if (need(a, 3)) return err("#VALUE!");
      var y = num(a[0]), m = num(a[1]), d = num(a[2]);
      if (isErr(y)) return y;
      if (isErr(m)) return m;
      if (isErr(d)) return d;
      y = Math.trunc(y);
      if (y < 1900) y += 1900;
      var s = serial(y, Math.trunc(m) - 1, Math.trunc(d));
      return s < 0 || y > 9999 ? err("#NUM!") : s;
    },
    YEAR: function (a) { var d = need(a, 1) ? err("#VALUE!") : date(a[0]); return isErr(d) ? d : parts(d).y; },
    MONTH: function (a) { var d = need(a, 1) ? err("#VALUE!") : date(a[0]); return isErr(d) ? d : parts(d).m + 1; },
    DAY: function (a) { var d = need(a, 1) ? err("#VALUE!") : date(a[0]); return isErr(d) ? d : parts(d).d; },
    WEEKDAY: function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var d = date(a[0]), type = a.length > 1 && a[1] !== null ? num(a[1]) : 1;
      return isErr(d) ? d : isErr(type) ? type : weekday(d, type);
    },
    WEEKNUM: function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var d = date(a[0]), type = a.length > 1 && a[1] !== null ? num(a[1]) : 1;
      if (isErr(d)) return d;
      if (type === 21) return isoWeek(d);
      var start = type === 1 || type === 17 ? 0 : type === 2 || type === 11 ? 1 : type >= 12 && type <= 16 ? type - 10 : -1;
      if (start < 0) return err("#NUM!");
      var jan1 = serial(parts(d).y, 0, 1), offset = (parts(jan1).w - start + 7) % 7;
      return Math.floor((d - jan1 + offset) / 7) + 1;
    },
    ISOWEEKNUM: function (a) { var d = need(a, 1) ? err("#VALUE!") : date(a[0]); return isErr(d) ? d : isoWeek(d); },
    EDATE: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var d = date(a[0]), m = num(a[1]);
      return isErr(d) ? d : isErr(m) ? m : addMonths(d, m, false);
    },
    EOMONTH: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var d = date(a[0]), m = num(a[1]);
      return isErr(d) ? d : isErr(m) ? m : addMonths(d, m, true);
    },
    DATEDIF: function (a) {
      if (need(a, 3)) return err("#VALUE!");
      var ds = dateArgs(a, 2), unit = L.text(a[2]);
      if (isErr(ds)) return ds;
      if (isErr(unit)) return unit;
      if (ds[0] > ds[1]) return err("#NUM!");
      var x = parts(ds[0]), y = parts(ds[1]), months = (y.y - x.y) * 12 + (y.m - x.m) - (y.d < x.d ? 1 : 0);
      switch (unit.toUpperCase()) {
        case "Y": return Math.floor(months / 12);
        case "M": return months;
        case "D": return ds[1] - ds[0];
        case "YM": return months % 12;
        case "MD": return y.d >= x.d ? y.d - x.d : y.d + lastDay(y.m === 0 ? y.y - 1 : y.y, (y.m + 11) % 12) - x.d;
        case "YD": {
          var shifted = serial(y.y, x.m, Math.min(x.d, lastDay(y.y, x.m)));
          if (shifted > ds[1]) shifted = serial(y.y - 1, x.m, Math.min(x.d, lastDay(y.y - 1, x.m)));
          return ds[1] - shifted;
        }
      }
      return err("#NUM!");
    },
    NETWORKDAYS: function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var ds = dateArgs(a, 2);
      if (isErr(ds)) return ds;
      var off = holidays(a[2]), lo = Math.min(ds[0], ds[1]), hi = Math.max(ds[0], ds[1]), n = 0;
      if (hi - lo > 400000) return err("#NUM!");
      for (var d = lo; d <= hi; d++) if (workday(d, off)) n++;
      return ds[0] > ds[1] ? -n : n;
    },
    WORKDAY: function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var d = date(a[0]), n = num(a[1]);
      if (isErr(d)) return d;
      if (isErr(n)) return n;
      var off = holidays(a[2]), step = n < 0 ? -1 : 1, left = Math.abs(Math.trunc(n));
      if (left > 100000) return err("#NUM!");
      while (left > 0) { d += step; if (workday(d, off)) left--; }
      return d;
    },
    DAYS: function (a) { var ds = need(a, 2) ? err("#VALUE!") : dateArgs(a, 2); return isErr(ds) ? ds : ds[0] - ds[1]; },
    DAYS360: function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var ds = dateArgs(a, 2), eu = a.length > 2 && a[2] !== null && F.toBool(scalar(a[2])) === true;
      return isErr(ds) ? ds : days360(ds[0], ds[1], eu);
    },
    HOUR: function (a) { return need(a, 1) ? err("#VALUE!") : timePart(a[0], "h"); },
    MINUTE: function (a) { return need(a, 1) ? err("#VALUE!") : timePart(a[0], "m"); },
    SECOND: function (a) { return need(a, 1) ? err("#VALUE!") : timePart(a[0], "s"); },
    TIME: function (a) {
      var v = need(a, 3) ? err("#VALUE!") : finance(a, 3, []);
      if (isErr(v)) return v;
      var seconds = Math.trunc(v[0]) * 3600 + Math.trunc(v[1]) * 60 + Math.trunc(v[2]);
      if (seconds < 0) return err("#NUM!");
      return (seconds % 86400) / 86400;
    },
    DATEVALUE: function (a) {
      var s = need(a, 1) ? err("#VALUE!") : L.text(a[0]);
      if (isErr(s)) return s;
      var d = parseDate(s);
      return d === null ? err("#VALUE!") : Math.floor(d);
    },
    TIMEVALUE: function (a) {
      var s = need(a, 1) ? err("#VALUE!") : L.text(a[0]);
      if (isErr(s)) return s;
      var t = parseTime(s);
      if (t === null) { var d = parseDate(s); t = d === null ? null : d - Math.floor(d); }
      return t === null ? err("#VALUE!") : t;
    },
    YEARFRAC: function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var ds = dateArgs(a, 2), basis = a.length > 2 && a[2] !== null ? num(a[2]) : 0;
      if (isErr(ds)) return ds;
      var lo = Math.min(ds[0], ds[1]), hi = Math.max(ds[0], ds[1]);
      if (basis === 0) return days360(lo, hi, false) / 360;
      if (basis === 4) return days360(lo, hi, true) / 360;
      if (basis === 2) return (hi - lo) / 360;
      if (basis === 3) return (hi - lo) / 365;
      if (basis === 1) {
        var y1 = parts(lo).y, y2 = parts(hi).y, span = serial(y2 + 1, 0, 1) - serial(y1, 0, 1);
        return (hi - lo) / (span / (y2 - y1 + 1));
      }
      return err("#NUM!");
    },

    // ----- finance -------------------------------------------------------------------------------------------
    PMT: function (a) {
      var v = finance(a, 5, [undefined, undefined, undefined, 0, 0]);
      return isErr(v) ? v : v[1] === 0 ? err("#NUM!") : pmt(v[0], v[1], v[2], v[3], v[4] ? 1 : 0);
    },
    FV: function (a) {
      var v = finance(a, 5, [undefined, undefined, undefined, 0, 0]);
      return isErr(v) ? v : fv(v[0], v[1], v[2], v[3], v[4] ? 1 : 0);
    },
    PV: function (a) {
      var v = finance(a, 5, [undefined, undefined, undefined, 0, 0]);
      if (isErr(v)) return v;
      var r = v[0], n = v[1], p = v[2], future = v[3], type = v[4] ? 1 : 0;
      if (r === 0) return -(future + p * n);
      var g = Math.pow(1 + r, n);
      return -(future + p * (1 + r * type) * (g - 1) / r) / g;
    },
    NPV: function (a) {
      if (a.length < 2) return err("#VALUE!");
      var r = num(a[0]), list = L.numbers(a.slice(1));
      if (isErr(r)) return r;
      if (isErr(list)) return list;
      return list.reduce(function (s, x, i) { return s + x / Math.pow(1 + r, i + 1); }, 0);
    },
    IRR: function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var list = L.numbers([a[0]]), guess = a.length > 1 && a[1] !== null ? num(a[1]) : 0.1;
      if (isErr(list)) return list;
      if (!list.some(function (x) { return x > 0; }) || !list.some(function (x) { return x < 0; })) return err("#NUM!");
      var r = newton(function (x) { return list.reduce(function (s, v, i) { return s + v / Math.pow(1 + x, i); }, 0); }, guess);
      return r === null ? err("#NUM!") : r;
    },
    RATE: function (a) {
      var v = finance(a, 6, [undefined, undefined, undefined, 0, 0, 0.1]);
      if (isErr(v)) return v;
      var n = v[0], p = v[1], pv = v[2], future = v[3], type = v[4] ? 1 : 0;
      var r = newton(function (x) {
        if (Math.abs(x) < 1e-12) return pv + p * n + future;
        var g = Math.pow(1 + x, n);
        return pv * g + p * (1 + x * type) * (g - 1) / x + future;
      }, v[5]);
      return r === null ? err("#NUM!") : r;
    },
    NPER: function (a) {
      var v = finance(a, 5, [undefined, undefined, undefined, 0, 0]);
      if (isErr(v)) return v;
      var r = v[0], p = v[1], pv = v[2], future = v[3], type = v[4] ? 1 : 0;
      if (r === 0) return p === 0 ? err("#NUM!") : -(pv + future) / p;
      var x = (p * (1 + r * type) - future * r) / (p * (1 + r * type) + pv * r);
      return x <= 0 ? err("#NUM!") : Math.log(x) / Math.log(1 + r);
    },
    IPMT: function (a) {
      var v = finance(a, 6, [undefined, undefined, undefined, undefined, 0, 0]);
      if (isErr(v)) return v;
      if (v[1] < 1 || v[1] > v[2]) return err("#NUM!");
      return ipmt(v[0], Math.trunc(v[1]), v[2], v[3], v[4], v[5] ? 1 : 0);
    },
    PPMT: function (a) {
      var v = finance(a, 6, [undefined, undefined, undefined, undefined, 0, 0]);
      if (isErr(v)) return v;
      if (v[1] < 1 || v[1] > v[2]) return err("#NUM!");
      var type = v[5] ? 1 : 0;
      return pmt(v[0], v[2], v[3], v[4], type) - ipmt(v[0], Math.trunc(v[1]), v[2], v[3], v[4], type);
    },
    SLN: function (a) {
      var v = need(a, 3) ? err("#VALUE!") : finance(a, 3, []);
      return isErr(v) ? v : v[2] === 0 ? err("#DIV/0!") : (v[0] - v[1]) / v[2];
    },
    EFFECT: function (a) {
      var v = need(a, 2) ? err("#VALUE!") : finance(a, 2, []);
      if (isErr(v)) return v;
      var n = Math.trunc(v[1]);
      return v[0] <= 0 || n < 1 ? err("#NUM!") : Math.pow(1 + v[0] / n, n) - 1;
    },
    NOMINAL: function (a) {
      var v = need(a, 2) ? err("#VALUE!") : finance(a, 2, []);
      if (isErr(v)) return v;
      var n = Math.trunc(v[1]);
      return v[0] <= 0 || n < 1 ? err("#NUM!") : n * (Math.pow(1 + v[0], 1 / n) - 1);
    }
  };
  Object.keys(FUNCTIONS).forEach(function (name) { F.FUNCTIONS[name] = FUNCTIONS[name]; });
  F.parseDate = parseDate;
  F.parseTime = parseTime;
  F.serialOf = serial;
})(typeof window !== "undefined" ? window : globalThis);
