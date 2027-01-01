// The form / calculator widget: the results on top, the fields below, a page of them at a time. A widget has no
// input of any kind, so a number, a slider or a date moves by its step with − / +, a choice or a check changes with a
// tap, a text field shows its value. D: {g: the fields' signature, f: [{i, l, k: number | slider | date | select |
// check | text, v, a: min, b: max, s: step, o: option values, ol: option labels}], o: [{i, l, t: tree, f: format}]}.
// The formulas come as the trees of telegram_widgets/formula.py (form_eval.js's grammar) and run() walks them:
// nothing is run as code, and names are looked up in Maps, never on an object by a name a formula wrote.
var F = D.f, O = D.o, S = ld(), V = [], P = 0, N = 4, FI = new Map(), OI = new Map();
function today() {
  var d = new Date();
  return Math.round(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 864e5);
}
F.forEach(function (f, i) {
  var kept = S.g === D.g && Array.isArray(S.v) ? S.v[i] : undefined;
  FI.set(f.i, i);
  V[i] = kept !== undefined && kept !== null && typeof kept != "object" ? kept : f.k == "date" && f.v === "t" ? today() : f.v;
});
O.forEach(function (o, j) { OI.set(o.i, j); });
function num(v) {
  if (typeof v == "number") return v;
  if (typeof v == "boolean") return v ? 1 : 0;
  if (v === null || v === undefined || v === "") return NaN;
  var n = Number(String(v).trim());
  return isFinite(n) ? n : NaN;
}
function tx(v) { return typeof v == "string" && isNaN(num(v)); }
function eq(a, b) { return tx(a) || tx(b) ? String(a).trim().toLowerCase() == String(b).trim().toLowerCase() : num(a) === num(b); }
function fn(name, args, v) {
  if (name == "if") {
    var c = v(args[0]);
    return (tx(c) ? c !== "" : num(c) !== 0 && !isNaN(num(c))) ? v(args[1]) : args.length > 2 ? v(args[2]) : 0;
  }
  var x = args.map(function (a) { return num(v(a)); }), s = x.reduce(function (p, q) { return p + q; }, 0);
  switch (name) {
    case "min": return Math.min.apply(null, x);
    case "max": return Math.max.apply(null, x);
    case "sum": return s;
    case "avg": return s / x.length;
    case "round": var f = Math.pow(10, x.length > 1 ? Math.max(-12, Math.min(12, Math.round(x[1]))) : 0);
      return Math.round((x[0] + (x[0] >= 0 ? 1 : -1) * Number.EPSILON * Math.abs(x[0])) * f) / f;
    case "floor": return Math.floor(x[0]);
    case "ceil": return Math.ceil(x[0]);
    case "pow": return Math.pow(x[0], x[1]);
    case "sqrt": return Math.sqrt(x[0]);
    case "abs": return Math.abs(x[0]);
    case "ln": return Math.log(x[0]);
    case "log": return Math.log10(x[0]);
    case "exp": return Math.exp(x[0]);
    case "mod": return x[0] - x[1] * Math.floor(x[0] / x[1]);
    case "today": return today();
  }
  return NaN;
}
function run(t, rd) {
  function v(n) {
    var k = n[0], o = n[1];
    if (k == "n" || k == "s") return o;
    if (k == "v") { var g = rd(o); return typeof g == "number" || typeof g == "string" ? g : NaN; }
    if (k == "f") return fn(o, n[2], v);
    if (k == "u") { var y = v(n[2]); return o == "!" ? (eq(y, 0) || y === "" ? 1 : 0) : o == "-" ? -num(y) : num(y); }
    if (o == "and" || o == "&&") return num(v(n[2])) && num(v(n[3])) ? 1 : 0;
    if (o == "or" || o == "||") return num(v(n[2])) || num(v(n[3])) ? 1 : 0;
    var a = v(n[2]), b = v(n[3]), p = num(a), q = num(b);
    switch (o) {
      case "+": return tx(a) || tx(b) ? String(a) + String(b) : p + q;
      case "-": return p - q;
      case "*": return p * q;
      case "/": return p / q;
      case "^": return Math.pow(p, q);
      case "=": case "==": return eq(a, b) ? 1 : 0;
      case "!=": case "<>": return eq(a, b) ? 0 : 1;
      case "<": return p < q ? 1 : 0;
      case "<=": return p <= q ? 1 : 0;
      case ">": return p > q ? 1 : 0;
      case ">=": return p >= q ? 1 : 0;
    }
    return NaN;
  }
  if (!t) return NaN;
  try { return v(t); } catch (e) { return NaN; }
}
function val(i) {
  var f = F[i], v = V[i];
  return f.k == "check" ? (v ? 1 : 0) : f.k == "select" ? f.o[v] : v;
}
function calc() {
  var known = new Map(), busy = new Map();
  function rd(n) {
    if (FI.has(n)) return val(FI.get(n));
    if (!OI.has(n)) return NaN;
    if (known.has(n)) return known.get(n);
    if (busy.get(n)) return NaN;
    busy.set(n, 1);
    var x = run(O[OI.get(n)].t, rd);
    busy.set(n, 0);
    known.set(n, x);
    return x;
  }
  return O.map(function (o) { return rd(o.i); });
}
function out(x, f) {
  if (f == "text") return x === null || x === undefined || x !== x ? "—" : String(x);
  if (typeof x == "string" && isNaN(Number(x))) return x || "—";
  var n = Number(x);
  if (!isFinite(n)) return "—";
  try {
    if (f == "date") return new Date(Math.round(n) * 864e5).toLocaleDateString(undefined,
      { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" });
    var o = f == "integer" ? { maximumFractionDigits: 0 } : f == "percent" ? { style: "percent", maximumFractionDigits: 2 }
      : /^[A-Z]{3}$/.test(f) ? { style: "currency", currency: f } : { maximumFractionDigits: f == "field" ? 6 : 2 };
    return new Intl.NumberFormat(undefined, o).format(f == "percent" ? n / 100 : n);
  } catch (e) { return String(Math.round(n * 100) / 100); }
}
function shown(i) {
  var f = F[i], v = V[i];
  return f.k == "check" ? (v ? "✓" : "✗") : f.k == "select" ? f.ol[v] : f.k == "date" ? out(v, "date") : out(v, "field");
}
function move(i, d) {
  var f = F[i], v = V[i];
  if (f.k == "check") V[i] = !v;
  else if (f.k == "select") V[i] = (v + d + f.o.length) % f.o.length;
  else {
    var s = f.s || 1, x = Number((Math.round(((Number(v) || 0) + d * s) / s) * s).toFixed(10));
    if (f.a !== null && f.a !== undefined && x < f.a) x = f.a;
    if (f.b !== null && f.b !== undefined && x > f.b) x = f.b;
    V[i] = x;
  }
  sv({ g: D.g, v: V });
  draw();
}
function draw() {
  clr();
  var r = calc(), box = h("div", "c"), n = pages(F.length, N);
  ad(box, h("div", "m", L.r));
  O.forEach(function (o, j) { ad(box, ad(h("div", "w"), h("span", 0, o.l), h("span", j ? "v" : "v k", out(r[j], o.f)))); });
  if (O.length) ad(R, box);
  P = Math.min(P, n - 1);
  F.slice(P * N, P * N + N).forEach(function (f, k) {
    var i = P * N + k, row = ad(h("div", "w"), h("span", 0, f.l));
    if (f.k == "text") ad(row, h("span", "v", V[i]));
    else if (f.k == "check" || f.k == "select") ad(row, bt(shown(i), function () { move(i, 1); }));
    else ad(row, ad(h("span", "x"), bt("−", function () { move(i, -1); }), h("span", "v", shown(i)),
      bt("+", function () { move(i, 1); })));
    ad(R, row);
  });
  ad(R, nav(P, n, function (p) { P = p; draw(); }));
}
draw();
done();
