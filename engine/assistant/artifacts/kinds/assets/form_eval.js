// The safe formula reader of the form kind (kinds/form.py inlines it before form.js): a formula is read into a small
// tree once and the tree is walked on every change. Nothing is ever run as code: no eval, no Function, no lookups on
// objects by a name the formula wrote. Its grammar is the one kinds/form_formula.py checks before publishing (keep
// the two in step):
//   or: and (or|"||" and)*    and: not (and|"&&" not)*    not: (not|"!") not | compare
//   compare: sum ((< <= > >= == = != <>) sum)?    sum: product ((+ -) product)*    product: unary ((* /) unary)*
//   unary: (- +) unary | power    power: primary "%"? ((^ **) unary)?
//   primary: number | "text" | 'text' | true | false | name | name(args) | (or)
// CarlEgidFormula.compile(text)   {tree, names, error}: names (lower case, once each) are what the formula reads
// CarlEgidFormula.run(tree, read)  the value (a number, or text); read(name) gives a field's or a result's value.
//                                  NaN when it cannot be computed (a name with no value, text in a sum)
// CarlEgidFormula.today()          today as days since 1970-01-01 (what a date field gives)
(function (root) {
  "use strict";
  var MAX = 400;
  var FUNCTIONS = { min: [1, 99], max: [1, 99], sum: [1, 99], avg: [1, 99], round: [1, 2], floor: [1, 1], ceil: [1, 1],
                    pow: [2, 2], sqrt: [1, 1], abs: [1, 1], "if": [2, 3], ln: [1, 1], log: [1, 1], exp: [1, 1],
                    mod: [2, 2], today: [0, 0] };
  var ALIASES = { se: "if", arrotonda: "round", radice: "sqrt", potenza: "pow", oggi: "today", minimo: "min",
                  massimo: "max", somma: "sum", media: "avg", average: "avg", power: "pow", "int": "floor" };
  var WORDS = { and: 1, or: 1, not: 1, "true": 1, "false": 1 };
  var TOKEN = /^\s*(?:((?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)|([\p{L}_][\p{L}\p{N}_]*)|("[^"]*"|'[^']*')|(\*\*|<=|>=|==|!=|<>|&&|\|\||[-+*/^%(),<>=!]))/u;
  var SIGNS = { "×": "*", "·": "*", "÷": "/", "−": "-", "–": "-", "≤": "<=", "≥": ">=", "≠": "!=" };

  function has(table, key) { return Object.prototype.hasOwnProperty.call(table, key); }

  function tokens(text) {
    var out = [], rest = text;
    while (rest.trim()) {
      var m = TOKEN.exec(rest);
      if (!m) throw new Error("'" + rest.trim().slice(0, 12) + "' is not understood");
      if (m[1] !== undefined) out.push({ k: "num", v: m[1] });
      else if (m[2] !== undefined) out.push({ k: "name", v: m[2] });
      else if (m[3] !== undefined) out.push({ k: "str", v: m[3].slice(1, -1) });
      else out.push({ k: "op", v: m[4] });
      rest = rest.slice(m[0].length);
    }
    return out;
  }

  function compile(given) {
    var text = String(given || "").replace(/[×·÷−–≤≥≠]/g, function (c) { return SIGNS[c]; })
      .replace(/²/g, "^2").replace(/³/g, "^3").trim();
    if (text.charAt(0) === "=" && text.charAt(1) !== "=") text = text.slice(1);
    if (text.indexOf(";") >= 0 && text.indexOf(",") < 0) text = text.replace(/;/g, ",");
    var names = [], list, at = 0;
    if (!text) return { tree: null, names: names, error: "empty" };
    if (text.length > MAX) return { tree: null, names: names, error: "too long" };
    function peek() { return list[at] || { k: "end", v: "" }; }
    function word() { var t = peek(); return t.k === "op" || t.k === "name" ? t.v.toLowerCase() : ""; }
    function expect(op) { if (word() !== op) throw new Error("'" + op + "' expected"); at++; }
    function chain(ops, below) {
      var left = below();
      while (ops.indexOf(word()) >= 0) { var op = word(); at++; left = ["b", op, left, below()]; }
      return left;
    }
    function orExpr() { return chain(["or", "||"], function () { return chain(["and", "&&"], notExpr); }); }
    function notExpr() {
      if (word() === "not" || word() === "!") { at++; return ["u", "!", notExpr()]; }
      var left = chain(["+", "-"], function () { return chain(["*", "/"], unary); });
      var op = word();
      if (["<", "<=", ">", ">=", "==", "=", "!=", "<>"].indexOf(op) >= 0) {
        at++;
        return ["b", op, left, chain(["+", "-"], function () { return chain(["*", "/"], unary); })];
      }
      return left;
    }
    function unary() {
      var op = word();
      if (op === "-" || op === "+") { at++; return ["u", op, unary()]; }
      var node = primary();
      if (word() === "%") { at++; node = ["b", "/", node, ["n", 100]]; }
      if (word() === "^" || word() === "**") { at++; node = ["b", "^", node, unary()]; }
      return node;
    }
    function primary() {
      var t = peek(); at++;
      if (t.k === "num") return ["n", parseFloat(t.v)];
      if (t.k === "str") return ["s", t.v];
      var low = t.v.toLowerCase();
      if (t.k === "name" && (low === "true" || low === "false")) return ["n", low === "true" ? 1 : 0];
      if (t.k === "name" && !has(WORDS, low)) {
        if (word() !== "(") { if (names.indexOf(low) < 0) names.push(low); return ["v", low]; }
        var name = has(ALIASES, low) ? ALIASES[low] : low;
        if (!has(FUNCTIONS, name)) throw new Error("unknown function '" + t.v + "'");
        at++;
        var args = [];
        if (word() !== ")") { args.push(orExpr()); while (word() === ",") { at++; args.push(orExpr()); } }
        expect(")");
        if (args.length < FUNCTIONS[name][0] || args.length > FUNCTIONS[name][1]) throw new Error(name + "(): wrong count");
        return ["f", name, args];
      }
      if (t.v === "(") { var inner = orExpr(); expect(")"); return inner; }
      throw new Error(t.k === "end" ? "the formula ends too soon" : "'" + t.v + "' is out of place");
    }
    try {
      list = tokens(text);
      var tree = orExpr();
      if (at < list.length) throw new Error("'" + list[at].v + "' is out of place");
      return { tree: tree, names: names, error: "" };
    } catch (error) {
      return { tree: null, names: names, error: String(error && error.message || error) };
    }
  }

  function num(value) {
    if (typeof value === "number") return value;
    if (typeof value === "boolean") return value ? 1 : 0;
    if (value === null || value === undefined || value === "") return NaN;
    var n = Number(String(value).trim());
    return isFinite(n) ? n : NaN;
  }

  function isText(value) { return typeof value === "string" && isNaN(num(value)); }

  function same(a, b) {
    if (isText(a) || isText(b)) return String(a).trim().toLowerCase() === String(b).trim().toLowerCase();
    return num(a) === num(b);
  }

  function today() {
    var now = new Date();
    return Math.round(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) / 86400000);
  }

  function call(name, args, value) {
    if (name === "if") {
      var test = value(args[0]);
      return (isText(test) ? test !== "" : num(test) !== 0 && !isNaN(num(test))) ? value(args[1])
        : (args.length > 2 ? value(args[2]) : 0);
    }
    var v = args.map(function (arg) { return num(value(arg)); });
    switch (name) {
      case "min": return Math.min.apply(null, v);
      case "max": return Math.max.apply(null, v);
      case "sum": return v.reduce(function (a, b) { return a + b; }, 0);
      case "avg": return v.reduce(function (a, b) { return a + b; }, 0) / v.length;
      case "round": {
        var digits = v.length > 1 ? Math.max(-12, Math.min(12, Math.round(v[1]))) : 0, f = Math.pow(10, digits);
        return Math.round((v[0] + (v[0] >= 0 ? 1 : -1) * Number.EPSILON * Math.abs(v[0])) * f) / f;
      }
      case "floor": return Math.floor(v[0]);
      case "ceil": return Math.ceil(v[0]);
      case "pow": return Math.pow(v[0], v[1]);
      case "sqrt": return Math.sqrt(v[0]);
      case "abs": return Math.abs(v[0]);
      case "ln": return Math.log(v[0]);
      case "log": return Math.log10(v[0]);
      case "exp": return Math.exp(v[0]);
      case "mod": return v[0] - v[1] * Math.floor(v[0] / v[1]);
      case "today": return today();
    }
    return NaN;
  }

  function run(tree, read) {
    function value(node) {
      switch (node[0]) {
        case "n": case "s": return node[1];
        case "v": {                                     // only plain values: never an object or a function
          var got = read(node[1]), type = typeof got;
          return type === "number" || type === "string" ? got : type === "boolean" ? (got ? 1 : 0) : NaN;
        }
        case "f": return call(node[1], node[2], value);
        case "u": {
          var x = value(node[2]);
          return node[1] === "!" ? (same(x, 0) || x === "" ? 1 : 0) : node[1] === "-" ? -num(x) : num(x);
        }
      }
      var op = node[1];
      if (op === "and" || op === "&&") return num(value(node[2])) && num(value(node[3])) ? 1 : 0;
      if (op === "or" || op === "||") return num(value(node[2])) || num(value(node[3])) ? 1 : 0;
      var a = value(node[2]), b = value(node[3]);
      switch (op) {
        case "+": return isText(a) || isText(b) ? String(a) + String(b) : num(a) + num(b);
        case "-": return num(a) - num(b);
        case "*": return num(a) * num(b);
        case "/": return num(a) / num(b);
        case "^": return Math.pow(num(a), num(b));
        case "=": case "==": return same(a, b) ? 1 : 0;
        case "!=": case "<>": return same(a, b) ? 0 : 1;
        case "<": return num(a) < num(b) ? 1 : 0;
        case "<=": return num(a) <= num(b) ? 1 : 0;
        case ">": return num(a) > num(b) ? 1 : 0;
        case ">=": return num(a) >= num(b) ? 1 : 0;
      }
      return NaN;
    }
    if (!tree) return NaN;
    try { return value(tree); } catch (error) { return NaN; }
  }

  root.CarlEgidFormula = { compile: compile, run: run, today: today, FUNCTIONS: FUNCTIONS };
})(typeof window !== "undefined" ? window : globalThis);
