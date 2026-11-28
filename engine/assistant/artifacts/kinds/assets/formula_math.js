// The spreadsheet kind, math and statistics functions of the formula engine (after formula_functions.js):
// SUMPRODUCT, PRODUCT, MEDIAN, MODE, STDEV / VAR (sample and population), PERCENTILE, QUARTILE, RANK, LARGE, SMALL,
// the *IFS family, rounding (ROUNDUP, CEILING, FLOOR, MROUND...), INT MOD POWER EXP LN LOG, trigonometry, RAND (from
// CarlEgidFormula.random, seeded by the tests), GCD / LCM / FACT / COMBIN, CORREL, SUBTOTAL.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, L = F.lib;
  var err = F.err, isErr = F.isErr;
  var isRange = L.isRange, scalar = L.scalar, numbers = L.numbers, num = L.num, need = L.need, criterion = L.criterion;

  function sum(list) { var s = 0; for (var i = 0; i < list.length; i++) s += list[i]; return s; }
  function mean(list) { return sum(list) / list.length; }
  function sorted(list) { return list.slice().sort(function (a, b) { return a - b; }); }
  // a function of one number: f(x) or an error
  function unary(fn) {
    return function (a) {
      if (need(a, 1)) return err("#VALUE!");
      var x = num(a[0]);
      return isErr(x) ? x : fn(x);
    };
  }
  // a function of the numbers of its arguments
  function over(fn, least) {
    return function (a) {
      var n = numbers(a);
      if (isErr(n)) return n;
      return n.length < (least || 1) ? err("#DIV/0!") : fn(n);
    };
  }
  function numbersOf(v) { return numbers([v]); }
  function variance(list, sample) {
    var m = mean(list), s = 0;
    for (var i = 0; i < list.length; i++) s += (list[i] - m) * (list[i] - m);
    return s / (list.length - (sample ? 1 : 0));
  }
  function precise(x) { return +x.toPrecision(15); }
  function rounder(mode) {                          // mode: "up" away from zero, "down" toward zero
    return function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var x = num(a[0]), d = a.length > 1 && a[1] !== null ? num(a[1]) : 0;
      if (isErr(x)) return x;
      if (isErr(d)) return d;
      var f = Math.pow(10, Math.trunc(d)), v = precise(Math.abs(x) * f);
      v = (mode === "up" ? Math.ceil(v) : Math.floor(v)) / f;
      return x < 0 ? -v : v;
    };
  }
  function percentile(list, k, exclusive) {
    var s = sorted(list), n = s.length;
    if (!n || k < 0 || k > 1) return err("#NUM!");
    var at = exclusive ? k * (n + 1) - 1 : k * (n - 1);
    if (at < 0 || at > n - 1) return err("#NUM!");
    var lo = Math.floor(at), frac = at - lo;
    return lo + 1 < n ? s[lo] + frac * (s[lo + 1] - s[lo]) : s[lo];
  }
  function percentileFn(exclusive, quart) {
    return function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var list = numbersOf(a[0]), k = num(a[1]);
      if (isErr(list)) return list;
      if (isErr(k)) return k;
      if (quart) { k = Math.trunc(k); if (k < 0 || k > 4 || (exclusive && (k === 0 || k === 4))) return err("#NUM!"); k /= 4; }
      return percentile(list, k, exclusive);
    };
  }
  function rank(average) {
    return function (a) {
      if (need(a, 2, 3) || !isRange(a[1])) return err("#VALUE!");
      var x = num(a[0]), list = numbersOf(a[1]), ascending = a.length > 2 && a[2] !== null && num(a[2]) !== 0;
      if (isErr(x)) return x;
      if (isErr(list)) return list;
      var better = 0, same = 0;
      list.forEach(function (v) { if (v === x) same++; else if (ascending ? v < x : v > x) better++; });
      if (!same) return err("#N/A");
      return average ? better + (same + 1) / 2 : better + 1;
    };
  }
  function nth(largest) {
    return function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var list = numbersOf(a[0]), k = num(a[1]);
      if (isErr(list)) return list;
      if (isErr(k)) return k;
      k = Math.ceil(k);
      if (k < 1 || k > list.length) return err("#NUM!");
      var s = sorted(list);
      return largest ? s[s.length - k] : s[k - 1];
    };
  }
  // the *IFS functions: the cells (r, c) of the first range that pass every (range, criterion) pair
  function matches(pairs) {
    var first = pairs[0].range, out = [];
    for (var i = 0; i < pairs.length; i++) {
      var p = pairs[i].range;
      if (!isRange(p) || p.rows() !== first.rows() || p.cols() !== first.cols()) return err("#VALUE!");
      pairs[i].test = criterion(pairs[i].spec);
    }
    for (var r = 0; r < first.rows(); r++) {
      for (var c = 0; c < first.cols(); c++) {
        var ok = true;
        for (var j = 0; j < pairs.length && ok; j++) ok = pairs[j].test(pairs[j].range.at(r, c));
        if (ok) out.push([r, c]);
      }
    }
    return out;
  }
  function pairsOf(a, from) {
    var pairs = [];
    for (var i = from; i + 1 < a.length; i += 2) pairs.push({ range: a[i], spec: a[i + 1] });
    return pairs;
  }
  function ifs(mode) {
    return function (a) {
      var counting = mode === "count";
      if (counting ? a.length < 2 || a.length % 2 : a.length < 3 || a.length % 2 === 0) return err("#VALUE!");
      var target = counting ? null : a[0], hits = matches(pairsOf(a, counting ? 0 : 1));
      if (isErr(hits)) return hits;
      if (counting) return hits.length;
      if (!isRange(target) || target.rows() !== a[1].rows() || target.cols() !== a[1].cols()) return err("#VALUE!");
      var values = [];
      for (var i = 0; i < hits.length; i++) {
        var v = hits[i][0] < target.rows() && hits[i][1] < target.cols() ? target.at(hits[i][0], hits[i][1]) : null;
        if (isErr(v)) return v;
        if (typeof v === "number") values.push(v);
      }
      if (mode === "sum") return sum(values);
      if (mode === "average") return values.length ? mean(values) : err("#DIV/0!");
      if (!values.length) return 0;
      return mode === "max" ? Math.max.apply(null, values) : Math.min.apply(null, values);
    };
  }
  function gcd(x, y) { x = Math.abs(x); y = Math.abs(y); while (y) { var t = y; y = x % y; x = t; } return x; }
  function fact(n) { var r = 1; for (var i = 2; i <= n; i++) r *= i; return r; }
  function stepped(kind) {                          // CEILING / FLOOR: a multiple of the significance
    return function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var x = num(a[0]), s = a.length > 1 && a[1] !== null ? num(a[1]) : (x < 0 ? -1 : 1);
      if (isErr(x)) return x;
      if (isErr(s)) return s;
      if (s === 0) return kind === "ceiling" ? 0 : err("#DIV/0!");
      if (x > 0 && s < 0) return err("#NUM!");
      var q = precise(x / s);
      return (kind === "ceiling" ? Math.ceil(q) : Math.floor(q)) * s;
    };
  }
  function steppedMath(kind) {                      // CEILING.MATH / FLOOR.MATH (mode: negatives away from zero)
    return function (a) {
      if (need(a, 1, 3)) return err("#VALUE!");
      var x = num(a[0]), s = a.length > 1 && a[1] !== null ? Math.abs(num(a[1])) : 1, mode = a.length > 2 && a[2] !== null ? num(a[2]) : 0;
      if (isErr(x)) return x;
      if (isErr(s)) return s;
      if (s === 0) return 0;
      var q = precise(Math.abs(x) / s), up = kind === "ceiling";
      if (x < 0) up = mode ? up : !up;
      return (x < 0 ? -1 : 1) * (up ? Math.ceil(q) : Math.floor(q)) * s;
    };
  }
  var SUBTOTALS = { 1: "AVERAGE", 2: "COUNT", 3: "COUNTA", 4: "MAX", 5: "MIN", 6: "PRODUCT", 7: "STDEV", 8: "STDEV.P",
                    9: "SUM", 10: "VAR", 11: "VAR.P" };

  var FUNCTIONS = {
    SUMPRODUCT: function (a) {
      if (!a.length) return err("#VALUE!");
      var arrays = a.map(function (v) { return isRange(v) ? v : F.Matrix.from([[scalar(v)]]); });
      var rows = arrays[0].rows(), cols = arrays[0].cols(), total = 0;
      if (arrays.some(function (m) { return m.rows() !== rows || m.cols() !== cols; })) return err("#VALUE!");
      for (var r = 0; r < rows; r++) {
        for (var c = 0; c < cols; c++) {
          var p = 1;
          for (var i = 0; i < arrays.length; i++) {
            var v = arrays[i].at(r, c);
            if (isErr(v)) return v;
            p *= typeof v === "number" ? v : typeof v === "boolean" && arrays[i] instanceof F.Matrix ? +v : 0;
          }
          total += p;
        }
      }
      return total;
    },
    PRODUCT: over(function (n) { return n.reduce(function (p, x) { return p * x; }, 1); }),
    SUMSQ: function (a) { var n = numbers(a); return isErr(n) ? n : sum(n.map(function (x) { return x * x; })); },
    MEDIAN: over(function (n) { return percentile(n, 0.5, false); }),
    MODE: over(function (n) {
      var counts = {}, best = null, most = 1;
      n.forEach(function (x) { counts[x] = (counts[x] || 0) + 1; if (counts[x] > most) { most = counts[x]; best = x; } });
      return best === null ? err("#N/A") : best;
    }),
    STDEV: over(function (n) { return Math.sqrt(variance(n, true)); }, 2),
    "STDEV.P": over(function (n) { return Math.sqrt(variance(n, false)); }),
    VAR: over(function (n) { return variance(n, true); }, 2),
    "VAR.P": over(function (n) { return variance(n, false); }),
    GEOMEAN: over(function (n) {
      if (n.some(function (x) { return x <= 0; })) return err("#NUM!");
      return Math.exp(sum(n.map(Math.log)) / n.length);
    }),
    AVERAGEA: function (a) {
      var list = L.flat(a).filter(function (v) { return v !== null; }), bad = L.firstError(list);
      if (bad) return bad;
      var n = list.map(function (v) { return typeof v === "number" ? v : v === true ? 1 : 0; });
      return n.length ? mean(n) : err("#DIV/0!");
    },
    PERCENTILE: percentileFn(false), "PERCENTILE.EXC": percentileFn(true),
    QUARTILE: percentileFn(false, true), "QUARTILE.EXC": percentileFn(true, true),
    RANK: rank(false), "RANK.AVG": rank(true),
    LARGE: nth(true), SMALL: nth(false),
    COUNTBLANK: function (a) {
      if (need(a, 1) || !isRange(a[0])) return err("#VALUE!");
      var n = 0, m = a[0];
      for (var r = 0; r < m.rows(); r++) for (var c = 0; c < m.cols(); c++) { var v = m.at(r, c); if (v === null || v === "") n++; }
      return n;
    },
    COUNTIFS: ifs("count"), SUMIFS: ifs("sum"), AVERAGEIFS: ifs("average"), MAXIFS: ifs("max"), MINIFS: ifs("min"),
    ROUNDUP: rounder("up"), ROUNDDOWN: rounder("down"),
    TRUNC: rounder("down"),
    MROUND: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var x = num(a[0]), m = num(a[1]);
      if (isErr(x)) return x;
      if (isErr(m)) return m;
      if (m === 0) return 0;
      if (x * m < 0) return err("#NUM!");
      return Math.round(precise(x / m)) * m;
    },
    INT: unary(Math.floor),
    MOD: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var x = num(a[0]), d = num(a[1]);
      if (isErr(x)) return x;
      if (isErr(d)) return d;
      return d === 0 ? err("#DIV/0!") : precise(x - d * Math.floor(x / d));
    },
    QUOTIENT: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var x = num(a[0]), d = num(a[1]);
      if (isErr(x)) return x;
      if (isErr(d)) return d;
      return d === 0 ? err("#DIV/0!") : Math.trunc(x / d);
    },
    POWER: function (a) { return need(a, 2) ? err("#VALUE!") : F.Workbook.prototype.binary("^", scalar(a[0]), scalar(a[1])); },
    EXP: unary(Math.exp),
    LN: unary(function (x) { return x > 0 ? Math.log(x) : err("#NUM!"); }),
    LOG10: unary(function (x) { return x > 0 ? Math.log10(x) : err("#NUM!"); }),
    LOG: function (a) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var x = num(a[0]), b = a.length > 1 && a[1] !== null ? num(a[1]) : 10;
      if (isErr(x)) return x;
      if (isErr(b)) return b;
      return x > 0 && b > 0 && b !== 1 ? Math.log(x) / Math.log(b) : err("#NUM!");
    },
    PI: function (a) { return a.length ? err("#VALUE!") : Math.PI; },
    RAND: function (a) { return a.length ? err("#VALUE!") : F.random(); },
    RANDBETWEEN: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var lo = num(a[0]), hi = num(a[1]);
      if (isErr(lo)) return lo;
      if (isErr(hi)) return hi;
      lo = Math.ceil(lo); hi = Math.floor(hi);
      return lo > hi ? err("#NUM!") : lo + Math.floor(F.random() * (hi - lo + 1));
    },
    CEILING: stepped("ceiling"), FLOOR: stepped("floor"),
    "CEILING.MATH": steppedMath("ceiling"), "FLOOR.MATH": steppedMath("floor"),
    SIGN: unary(function (x) { return x > 0 ? 1 : x < 0 ? -1 : 0; }),
    EVEN: unary(function (x) { var v = Math.ceil(Math.abs(x) / 2) * 2; return x < 0 ? -v : v; }),
    ODD: unary(function (x) { var v = Math.ceil(Math.abs(x)); if (v % 2 === 0) v += 1; return x < 0 ? -v : v; }),
    FACT: unary(function (x) { return x < 0 ? err("#NUM!") : fact(Math.floor(x)); }),
    GCD: over(function (n) {
      if (n.some(function (x) { return x < 0; })) return err("#NUM!");
      return n.map(Math.floor).reduce(gcd);
    }),
    LCM: over(function (n) {
      if (n.some(function (x) { return x < 0; })) return err("#NUM!");
      return n.map(Math.floor).reduce(function (x, y) { return x && y ? Math.abs(x * y) / gcd(x, y) : 0; });
    }),
    COMBIN: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var n = num(a[0]), k = num(a[1]);
      if (isErr(n)) return n;
      if (isErr(k)) return k;
      n = Math.trunc(n); k = Math.trunc(k);
      if (n < 0 || k < 0 || k > n) return err("#NUM!");
      var r = 1;
      for (var i = 1; i <= k; i++) r = r * (n - k + i) / i;
      return Math.round(r);
    },
    PERMUT: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var n = num(a[0]), k = num(a[1]);
      if (isErr(n)) return n;
      if (isErr(k)) return k;
      n = Math.trunc(n); k = Math.trunc(k);
      if (n < 0 || k < 0 || k > n) return err("#NUM!");
      var r = 1;
      for (var i = 0; i < k; i++) r *= n - i;
      return r;
    },
    RADIANS: unary(function (x) { return x * Math.PI / 180; }),
    DEGREES: unary(function (x) { return x * 180 / Math.PI; }),
    SIN: unary(Math.sin), COS: unary(Math.cos), TAN: unary(Math.tan), ATAN: unary(Math.atan),
    ASIN: unary(function (x) { return x < -1 || x > 1 ? err("#NUM!") : Math.asin(x); }),
    ACOS: unary(function (x) { return x < -1 || x > 1 ? err("#NUM!") : Math.acos(x); }),
    ATAN2: function (a) {
      if (need(a, 2)) return err("#VALUE!");
      var x = num(a[0]), y = num(a[1]);
      if (isErr(x)) return x;
      if (isErr(y)) return y;
      return x === 0 && y === 0 ? err("#DIV/0!") : Math.atan2(y, x);
    },
    CORREL: function (a) {
      if (need(a, 2) || !isRange(a[0]) || !isRange(a[1])) return err("#VALUE!");
      var x = a[0].values(), y = a[1].values(), xs = [], ys = [];
      if (x.length !== y.length) return err("#N/A");
      for (var i = 0; i < x.length; i++) if (typeof x[i] === "number" && typeof y[i] === "number") { xs.push(x[i]); ys.push(y[i]); }
      if (xs.length < 2) return err("#DIV/0!");
      var mx = mean(xs), my = mean(ys), sxy = 0, sxx = 0, syy = 0;
      for (var j = 0; j < xs.length; j++) { sxy += (xs[j] - mx) * (ys[j] - my); sxx += (xs[j] - mx) * (xs[j] - mx); syy += (ys[j] - my) * (ys[j] - my); }
      return sxx && syy ? sxy / Math.sqrt(sxx * syy) : err("#DIV/0!");
    },
    SUBTOTAL: function (a, book, sheet) {
      if (a.length < 2) return err("#VALUE!");
      var code = num(a[0]);
      if (isErr(code)) return code;
      var name = SUBTOTALS[Math.trunc(code) % 100];
      return name ? F.FUNCTIONS[name](a.slice(1), book, sheet) : err("#VALUE!");
    }
  };
  FUNCTIONS["STDEV.S"] = FUNCTIONS.STDEV;
  FUNCTIONS.STDEVP = FUNCTIONS["STDEV.P"];
  FUNCTIONS["VAR.S"] = FUNCTIONS.VAR;
  FUNCTIONS.VARP = FUNCTIONS["VAR.P"];
  FUNCTIONS["MODE.SNGL"] = FUNCTIONS.MODE;
  FUNCTIONS["PERCENTILE.INC"] = FUNCTIONS.PERCENTILE;
  FUNCTIONS["QUARTILE.INC"] = FUNCTIONS.QUARTILE;
  FUNCTIONS["RANK.EQ"] = FUNCTIONS.RANK;
  Object.keys(FUNCTIONS).forEach(function (name) { F.FUNCTIONS[name] = FUNCTIONS[name]; });
  F.lib.variance = variance;
  F.lib.mean = mean;
})(typeof window !== "undefined" ? window : globalThis);
