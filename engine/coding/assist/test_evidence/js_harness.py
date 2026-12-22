"""
The JavaScript twin of py_harness.py (agent.test_evidence): the same plan, the same result, run with node IN THE
SANDBOX (network off, the project read-only, only the job folder writable).

    node js_harness.mjs plan.json result.json

ES modules are imported by file URL, CommonJS modules through createRequire. Values: a decimal is a number, an
object a plain object; results are written as a test would write them ("a", [1, 2], { k: 1 }, undefined), errors as
`Name: message`. Synchronous calls cannot be interrupted, so the sandbox's timeout bounds the process; an async call
is raced against the per-call limit. Kept as text here (written into the job folder at run time) so the engine ships
no loose script.
"""

JS_HARNESS = r"""
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import path from "node:path";

const REPR_CHARS = 160;
const [planPath, resultPath] = process.argv.slice(2);
const plan = JSON.parse(readFileSync(planPath, "utf8"));
const timeoutMs = 1000 * (plan.per_call_timeout_s ?? 1);
const deadline = Date.now() + 1000 * (plan.max_seconds ?? 8);

function decode(v) {
  if (Array.isArray(v)) return v.map(decode);
  if (v && typeof v === "object") {
    if (v.$ === "dec") return Number(v.v);
    if (v.$ === "undef") return undefined;
    if (v.$ === "tuple") return v.v.map(decode);
    if (v.$ === "obj") return Object.fromEntries(Object.entries(v.v).map(([k, x]) => [k, decode(x)]));
  }
  return v;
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
  if (Array.isArray(v)) return "[" + v.map((x) => fmt(x, depth + 1)).join(", ") + "]";
  if (v instanceof Map) return "Map(" + [...v.entries()].map(([k, x]) => `${fmt(k, depth + 1)} => ${fmt(x, depth + 1)}`).join(", ") + ")";
  if (v instanceof Set) return "Set(" + [...v].map((x) => fmt(x, depth + 1)).join(", ") + ")";
  if (v instanceof Error) return `${v.name}: ${v.message}`;
  const name = v.constructor && v.constructor !== Object ? v.constructor.name + " " : "";
  const keys = Object.keys(v);
  return name + (keys.length ? "{ " + keys.map((k) => `${k}: ${fmt(v[k], depth + 1)}`).join(", ") + " }" : "{}");
}

const shown = (v) => { const t = fmt(v); return t.length <= REPR_CHARS ? t : t.slice(0, REPR_CHARS - 3) + "..."; };

async function call(fn, self, args) {
  try {
    let value = fn.apply(self, decode(args));
    if (value && typeof value.then === "function") {
      value = await Promise.race([value, new Promise((_, no) => setTimeout(() => no(new Error("TIMEOUT")), timeoutMs))]);
    }
    return { raised: false, text: shown(value), value };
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
  const obj = new Klass(...decode(target.init));
  const applied = [];
  let pending = target.methods.filter((m) => m.name !== method);
  for (let pass = 0; pass < 2; pass++) {
    const left = [];
    for (const entry of pending) {
      const groups = entry.setup[Math.min(variant, entry.setup.length - 1)];
      let done = false;
      for (const group of groups) {
        for (const args of group) {
          const r = await call(obj[entry.name], obj, args);
          if (!r.raised && r.value === undefined) { applied.push([entry.name, args]); done = true; break; }
        }
      }
      if (!done) left.push(entry);
    }
    pending = left;
  }
  return { obj, applied };
}

async function replay(Klass, target, applied) {
  const obj = new Klass(...decode(target.init));
  for (const [name, args] of applied) await call(obj[name], obj, args);
  return obj;
}

async function runClass(Klass, target) {
  const result = { name: target.name, kind: "class", rows: [], setup: {}, queries: [] };
  const queries = [];
  for (const entry of target.methods) {
    if (!entry.query) continue;
    const { obj } = await prepare(Klass, target, entry.name, 0);
    const argsList = entry.params.length ? target.query_args : [[]];
    const before = Object.keys(attributes(obj)).join(",");
    let ok = false;
    for (const args of argsList) if (!(await call(obj[entry.name], obj, args)).raised) ok = true;
    if (ok && Object.keys(attributes(obj)).join(",") === before) {
      for (const args of argsList) queries.push([entry.name, args]);
      result.queries.push(entry.name);
    }
    if (result.queries.length >= 2) break;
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
    for (let variant = 0; variant < target.variants; variant++) {
      if (Date.now() > deadline) { result.stopped = "time budget"; return result; }
      const { applied } = await prepare(Klass, target, entry.name, variant);
      (result.setup[entry.name] ??= []).push(applied);
      const mine = queries.filter((q) => q[0] !== entry.name);
      for (let index = 0; index < entry.cases.length; index++) {
        const obj = await replay(Klass, target, applied);
        const before = await snapshot(obj, mine);
        const r = await call(obj[entry.name], obj, entry.cases[index]);
        const after = await snapshot(obj, mine);
        result.rows.push({ m: entry.name, v: variant, c: index, raised: r.raised, out: r.text,
                           fx: r.raised ? [] : effects(before, after) });
      }
    }
  }
  return result;
}

async function runFunction(fn, target) {
  const rows = [];
  for (let index = 0; index < target.cases.length; index++) {
    const r = await call(fn, undefined, target.cases[index]);
    rows.push({ m: null, v: 0, c: index, raised: r.raised, out: r.text, fx: [] });
  }
  return { name: target.name, kind: "function", rows };
}

const modules = [];
for (const modulePlan of plan.modules) {
  const entry = { path: modulePlan.path, targets: [] };
  const file = path.join(plan.root, modulePlan.path);
  let mod;
  try {
    mod = modulePlan.commonjs ? createRequire(pathToFileURL(file))(file) : await import(pathToFileURL(file).href);
  } catch (e) {
    entry.error = String(e && e.stack ? e.stack.split("\n")[0] : e).slice(0, 300);
    modules.push(entry);
    continue;
  }
  for (const target of modulePlan.targets) {
    if (Date.now() > deadline) { entry.stopped = "time budget"; break; }
    const thing = mod[target.name] ?? (mod.default && mod.default[target.name]);
    if (typeof thing !== "function") continue;
    entry.targets.push(target.kind === "class" ? await runClass(thing, target) : await runFunction(thing, target));
  }
  modules.push(entry);
}
writeFileSync(resultPath, JSON.stringify({ modules, done: true }));
"""

__all__ = ["JS_HARNESS"]
