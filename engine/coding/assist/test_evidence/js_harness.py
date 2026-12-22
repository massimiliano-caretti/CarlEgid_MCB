"""
The JavaScript twin of py_harness.py (agent.test_evidence): the same plan, the same result, run with node IN THE
SANDBOX (network off, the project read-only, only the job folder writable).

    node js_harness.mjs plan.json result.json

ES modules are imported by file URL, CommonJS modules through createRequire; the modules whose classes build
arguments ({"$": "new"}) are loaded first. Values: a decimal is a number, an object a plain object, a date a Date;
results are written as a test would write them ("a", [1, 2], { k: 1 }, new Date("..."), undefined), errors as
`Name: message`. A class called as a constructor target is called with `new`. Walks, preparation and queries follow
py_harness.py. Synchronous calls cannot be interrupted, so the sandbox's timeout bounds the process; an async call
is raced against the per-call limit. Kept as text here (written into the job folder at run time) so the engine ships
no loose script.
"""

JS_HARNESS = r"""
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import path from "node:path";

const REPR_CHARS = 160;
const MAX_WALK = 24;
const MAX_REPEAT = 6;
const [planPath, resultPath] = process.argv.slice(2);
const plan = JSON.parse(readFileSync(planPath, "utf8"));
const timeoutMs = 1000 * (plan.per_call_timeout_s ?? 1);
const deadline = Date.now() + 1000 * (plan.max_seconds ?? 8);
const loaded = new Map();
const RETURNED = [];

function returnedId(v) {
  if ((typeof v === "number" || typeof v === "string")) return v;
  if (v && typeof v === "object" && (typeof v.id === "number" || typeof v.id === "string")) return v.id;
  return undefined;
}

async function load(rel, commonjs) {
  if (loaded.has(rel)) return loaded.get(rel);
  const file = path.join(plan.root, rel);
  let mod;
  try {
    mod = commonjs ? createRequire(pathToFileURL(file))(file) : await import(pathToFileURL(file).href);
  } catch (e) { mod = null; }
  loaded.set(rel, mod);
  return mod;
}

function news(v, out) {
  if (Array.isArray(v)) { v.forEach((x) => news(x, out)); return out; }
  if (v && typeof v === "object") {
    if (v.$ === "new") out.push([v.path, !!v.cjs]);
    for (const x of Object.values(v)) news(x, out);
  }
  return out;
}

function exported(mod, name) {
  if (!mod) return undefined;
  if (typeof mod === "function" && mod.name === name) return mod;
  return mod[name] ?? (mod.default && mod.default[name]);
}

function decode(v) {
  if (Array.isArray(v)) return v.map(decode);
  if (v && typeof v === "object") {
    if (v.$ === "dec") return Number(v.v);
    if (v.$ === "undef") return undefined;
    if (v.$ === "ret") return v.v < RETURNED.length ? RETURNED[v.v] : undefined;
    if (v.$ === "tuple") return v.v.map(decode);
    if (v.$ === "obj") return Object.fromEntries(Object.entries(v.v).map(([k, x]) => [k, decode(x)]));
    if (v.$ === "date") return new Date(v.v + "T00:00:00" + (v.tz ? "Z" : ""));
    if (v.$ === "dt") return new Date(v.v + (v.tz ? "Z" : ""));
    if (v.$ === "time") return v.v.slice(0, 5);
    if (v.$ === "td") return v.v * 1000;
    if (v.$ === "new") {
      const mod = loaded.get(v.path);
      const Klass = exported(mod, v.cls);
      const args = decode(v.args || []);
      if (v.free) return exported(mod, v.fn)(...args);
      if (v.fn) return Klass[v.fn](...args);
      return new Klass(...args);
    }
  }
  return v;
}

function fmtDate(d) {
  if (isNaN(d.getTime())) return "Invalid Date";
  const iso = d.toISOString();
  return `new Date("${iso.endsWith("T00:00:00.000Z") ? iso.slice(0, 10) : iso.replace(".000Z", "Z")}")`;
}

function fmt(v, depth = 0) {
  if (depth > 3) return "...";
  if (v === undefined) return "undefined";
  if (v === null) return "null";
  if (typeof v === "string") return JSON.stringify(v);
  if (typeof v === "number") return Object.is(v, -0) ? "-0" : String(v);
  if (typeof v === "bigint") return `${v}n`;
  if (typeof v === "function") return `[Function ${v.name || "anonymous"}]`;
  if (typeof v !== "object") return String(v);
  if (v instanceof Date) return fmtDate(v);
  if (Array.isArray(v)) return "[" + v.map((x) => fmt(x, depth + 1)).join(", ") + "]";
  if (v instanceof Map) return "Map(" + [...v.entries()].map(([k, x]) => `${fmt(k, depth + 1)} => ${fmt(x, depth + 1)}`).join(", ") + ")";
  if (v instanceof Set) return "Set(" + [...v].map((x) => fmt(x, depth + 1)).join(", ") + ")";
  if (v instanceof Error) return `${v.name}: ${v.message}`;
  const name = v.constructor && v.constructor !== Object ? v.constructor.name + " " : "";
  const keys = Object.keys(v);
  return name + (keys.length ? "{ " + keys.map((k) => `${k}: ${fmt(v[k], depth + 1)}`).join(", ") + " }" : "{}");
}

const shown = (v, limit = REPR_CHARS) => { const t = fmt(v); return t.length <= limit ? t : t.slice(0, limit - 3) + "..."; };
const fingerprint = (obj) => fmt(obj, -6);

function getters(obj) {
  const found = [];
  let proto = obj && Object.getPrototypeOf(obj);
  while (proto && proto !== Object.prototype) {
    for (const [k, d] of Object.entries(Object.getOwnPropertyDescriptors(proto))) {
      if (d.get && !k.startsWith("_") && !found.includes(k)) found.push(k);
    }
    proto = Object.getPrototypeOf(proto);
  }
  return found.slice(0, 6);
}

async function call(fn, self, args, ctor = false, props = false) {
  try {
    const decoded = decode(args);
    let value = ctor ? new fn(...decoded) : fn.apply(self, decoded);
    if (value && typeof value.then === "function") {
      value = await Promise.race([value, new Promise((_, no) => setTimeout(() => no(new Error("TIMEOUT")), timeoutMs))]);
    }
    let text = shown(value);
    if (props && value && typeof value === "object") {
      for (const k of getters(value)) {
        try { text += ` | .${k} = ${shown(value[k])}`; } catch (e) { text += ` | .${k} throws ${e && e.name}`; }
      }
    }
    return { raised: false, text, value };
  } catch (e) {
    const text = e instanceof Error ? `${e.name}: ${e.message}` : `thrown ${fmt(e)}`;
    return { raised: true, text, value: undefined };
  }
}

function attributes(obj) {
  const out = {};
  for (const k of Object.keys(obj ?? {})) if (!k.startsWith("_") && typeof obj[k] !== "function") out[k] = obj[k];
  return out;
}

async function snapshot(obj, queries) {
  const attrs = attributes(obj);
  const found = {}, lists = {};
  for (const [k, v] of Object.entries(attrs)) { found[k] = shown(v); if (Array.isArray(v)) lists[k] = [...v]; }
  for (const k of getters(obj)) { try { found[k] = shown(obj[k]); } catch (e) { found[k] = "throws"; } }
  for (const [name, args] of queries) {
    const r = await call(obj[name], obj, args);
    found[`${name}(${decode(args).map((a) => shown(a)).join(", ")})`] = (r.raised ? "raises " : "") + r.text;
  }
  return { found, lists };
}

function effects(before, after) {
  const out = [];
  for (const [k, v] of Object.entries(after.found)) {
    const old = before.found[k];
    if (old === v) continue;
    const a = after.lists[k], b = before.lists[k];
    if (a && b && fmt(a.slice(0, b.length)) === fmt(b)) out.push(`${k} += ${shown(a.slice(b.length))}`);
    else if (k.includes("(")) out.push(`${k}: ${old} -> ${v}`);
    else out.push(`${k} = ${v}`);
  }
  return out;
}

async function prepare(Klass, target, method, variant) {
  RETURNED.length = 0;
  const obj = new Klass(...decode(target.init));
  const applied = [];
  let pending = target.methods.filter((m) => m.name !== method && m.setup.some((s) => s.length));
  for (let pass = 0; pass < 2; pass++) {
    const left = [];
    for (const entry of pending) {
      const groups = entry.setup[Math.min(variant, entry.setup.length - 1)];
      let done = false;
      for (const group of groups) {
        for (const args of group) {
          const before = fingerprint(obj);
          const r = await call(obj[entry.name], obj, args);
          if (!r.raised && (r.value === undefined || entry.builds) && fingerprint(obj) !== before) {
            applied.push([entry.name, args]); done = true;
            if (returnedId(r.value) !== undefined) RETURNED.push(returnedId(r.value));
            break;
          }
        }
      }
      if (!done) left.push(entry);
    }
    pending = left;
  }
  return { obj, applied };
}

async function replay(Klass, target, applied) {
  RETURNED.length = 0;
  const obj = new Klass(...decode(target.init));
  for (const [name, args] of applied) {
    const r = await call(obj[name], obj, args);
    if (returnedId(r.value) !== undefined) RETURNED.push(returnedId(r.value));
  }
  return obj;
}

function resolved(args) {
  const out = {};
  args.forEach((a, i) => { if (a && typeof a === "object" && a.$ === "ret") out[String(i)] = shown(decode(a)); });
  return out;
}

function outcome(r) {
  return (r.raised ? "E:" : "R:") + r.text.replace(/-?\d+(?:\.\d+)?/g, (m) => (Number(m) === 0 ? "0" : Number(m) < 0 ? "-" : "+"));
}

function keyOf(spec, value) {
  if (spec.kind === "num") {
    const n = Number(value && typeof value === "object" ? value.v : value);
    return Number.isFinite(n) ? Math.trunc(Math.round(n / Number(spec.unit) * 1e6) / 1e6) : null;
  }
  const d = decode(value);
  if (!(d instanceof Date)) return null;
  const anchor = new Date(spec.anchor + (spec.tz ? "Z" : ""));
  return Math.floor((d.getTime() - anchor.getTime()) / 1000 / spec.step);
}

function valueOf(spec, key) {
  if (spec.kind === "num") {
    const n = key * Number(spec.unit);
    return spec.dec ? { $: "dec", v: n.toFixed(2) } : n;
  }
  const anchor = new Date(spec.anchor + "Z");
  const moment = new Date(anchor.getTime() + key * spec.step * 1000).toISOString().slice(0, 19);
  if (spec.tag === "date") return { $: "date", v: moment.slice(0, 10), ...(spec.tz ? { tz: 1 } : {}) };
  return { $: "dt", v: moment, ...(spec.tz ? { tz: 1 } : {}) };
}

async function explore(entry, run) {
  const added = [], varied = [];
  const base = entry.cases.find((c, i) => entry.varied[i] < 0);
  if (!base) return [added, varied];
  for (const spec of entry.explore || []) {
    const index = spec.i, points = new Map();
    entry.cases.forEach((c, i) => {
      if (entry.varied[i] === index || entry.varied[i] < 0) {
        const key = keyOf(spec, c[index]);
        if (key !== null && !points.has(key)) points.set(key, c);
      }
    });
    const known = new Map();
    for (const [key, c] of points) known.set(key, outcome(await run(c)));
    const order = [...known.keys()].sort((a, b) => a - b);
    for (let i = 0; i + 1 < order.length; i++) {
      let low = order[i], high = order[i + 1];
      if (known.get(low) === known.get(high) || high - low <= 1 || Date.now() > deadline) continue;
      const lowClass = known.get(low);
      let steps = 0;
      while (high - low > 1 && steps < MAX_WALK && Date.now() < deadline) {
        const middle = Math.floor((low + high) / 2);
        const args = [...base]; args[index] = valueOf(spec, middle); steps++;
        if (outcome(await run(args)) === lowClass) low = middle; else high = middle;
      }
      for (const key of [low, high]) {
        if (!points.has(key)) {
          const args = [...base]; args[index] = valueOf(spec, key);
          points.set(key, args); added.push(args); varied.push(index);
        }
      }
    }
  }
  return [added, varied];
}

async function walked(entry, result, run) {
  if (!entry.explore || !entry.explore.length) return;
  const [added, varied] = await explore(entry, run);
  if (added.length) {
    entry.cases = entry.cases.concat(added);
    entry.varied = entry.varied.concat(varied);
    (result.added ??= {})[entry.name || ""] = [added, varied];
  }
}

// The same call made again and again on one prepared object until it is refused (at most MAX_REPEAT times).
async function repeated(Klass, target, entry, applied, queries) {
  const rows = [];
  for (const index of entry.repeat || []) {
    const obj = await replay(Klass, target, applied);
    const before = await snapshot(obj, queries);
    const outcomes = [];
    for (let count = 0; count < MAX_REPEAT; count++) {
      const mark = fingerprint(obj);
      const r = await call(obj[entry.name], obj, entry.cases[index]);
      outcomes.push((r.raised ? "throws " : "") + r.text);
      if (r.raised || fingerprint(obj) === mark) break;
    }
    if (outcomes.length > 1) {
      const after = await snapshot(obj, queries);
      rows.push({ m: entry.name, v: -2, c: index, raised: false, rep: outcomes.length, out: outcomes.join(" / "),
                  fx: effects(before, after), sub: resolved(entry.cases[index]) });
    }
  }
  return rows;
}

async function runClass(Klass, target) {
  const result = { name: target.key || target.name, kind: "class", rows: [], setup: {}, queries: [] };
  const queries = [];
  for (const entry of target.methods) {
    if (!entry.query) continue;
    const { obj } = await prepare(Klass, target, entry.name, 0);
    const argsList = entry.qargs && entry.qargs.length ? entry.qargs : (entry.params.length ? target.query_args : [[]]);
    const before = fingerprint(obj);
    let ok = false;
    for (const args of argsList) if (!(await call(obj[entry.name], obj, args)).raised) ok = true;
    if (ok && fingerprint(obj) === before) {
      for (const args of argsList) queries.push([entry.name, args]);
      result.queries.push(entry.name);
    }
    if (result.queries.length >= 3) break;
  }
  const all = await prepare(Klass, target, "", 0);
  result.setup["*"] = all.applied;
  const again = new Set(all.applied.map(([name]) => name));
  for (const entry of target.methods) {
    if (again.has(entry.name)) {          // the same preparing call once more ("open('a')" twice)
      const obj = await replay(Klass, target, all.applied);
      const r = await call(obj[entry.name], obj, entry.cases[0]);
      result.rows.push({ m: entry.name, v: -1, c: 0, raised: r.raised, out: r.text, fx: [] });
    }
    if (Date.now() < deadline) {
      const mine = queries.filter((q) => q[0] !== entry.name);
      result.rows.push(...(await repeated(Klass, target, entry, all.applied, mine)));
    }
    for (let variant = 0; variant < target.variants; variant++) {
      if (Date.now() > deadline) { result.stopped = "time budget"; return result; }
      const { applied } = await prepare(Klass, target, entry.name, variant);
      (result.setup[entry.name] ??= []).push(applied);
      const mine = queries.filter((q) => q[0] !== entry.name);
      if (variant === 0) {
        await walked(entry, result, async (args) => {
          const obj = await replay(Klass, target, applied);
          return call(obj[entry.name], obj, args);
        });
      }
      for (let index = 0; index < entry.cases.length; index++) {
        const obj = await replay(Klass, target, applied);
        const before = await snapshot(obj, mine);
        const r = await call(obj[entry.name], obj, entry.cases[index]);
        const after = await snapshot(obj, mine);
        result.rows.push({ m: entry.name, v: variant, c: index, raised: r.raised, out: r.text,
                           fx: r.raised ? [] : effects(before, after), sub: resolved(entry.cases[index]) });
      }
    }
  }
  return result;
}

async function runFunction(fn, target) {
  const result = { name: target.key || target.name, kind: "function", rows: [] };
  const ctor = !!target.ctor;
  await walked(target, result, (args) => call(fn, undefined, args, ctor, ctor));
  for (let index = 0; index < target.cases.length; index++) {
    const r = await call(fn, undefined, target.cases[index], ctor, ctor);
    result.rows.push({ m: null, v: 0, c: index, raised: r.raised, out: r.text, fx: [] });
  }
  return result;
}

for (const [rel, cjs] of news(plan.modules, [])) await load(rel, cjs);
const modules = [];
for (const modulePlan of plan.modules) {
  const entry = { path: modulePlan.path, targets: [] };
  const file = path.join(plan.root, modulePlan.path);
  let mod;
  try {
    mod = modulePlan.commonjs ? createRequire(pathToFileURL(file))(file) : await import(pathToFileURL(file).href);
    loaded.set(modulePlan.path, mod);
  } catch (e) {
    entry.error = String(e && e.stack ? e.stack.split("\n")[0] : e).slice(0, 300);
    modules.push(entry);
    continue;
  }
  for (const target of modulePlan.targets) {
    if (Date.now() > deadline) { entry.stopped = "time budget"; break; }
    const thing = exported(mod, target.name);
    if (typeof thing !== "function") continue;
    try {
      entry.targets.push(target.kind === "class" ? await runClass(thing, target) : await runFunction(thing, target));
    } catch (error) {                       // one target that cannot be prepared: the others run
      (entry.failed ??= []).push(`${target.name}: ${String(error && error.message || error)}`.slice(0, 300));
    }
  }
  modules.push(entry);
}
writeFileSync(resultPath, JSON.stringify({ modules, done: true }));
"""

__all__ = ["JS_HARNESS"]
