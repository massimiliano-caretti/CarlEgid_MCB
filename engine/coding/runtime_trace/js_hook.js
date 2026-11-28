/*
 * Best-effort runtime trace for Node.js (trace_execution), loaded with `node --require js_hook.js`.
 *
 * LOWER PRECISION than the Python tracer: no block values. The functions EXPORTED by the focused project files
 * (CommonJS modules loaded with require; classes: their prototype and static methods) are wrapped to log, per call,
 * the arguments, the return value (promises: the resolved / rejected value) and the exceptions. Calls between
 * functions of the same module that do not go through its exports, and ES modules loaded with `import`, are not seen.
 *
 * Config: JSON file named by CARLEGID_TRACE_CONFIG {root, output_dir, focus_files, focus_functions, max_events,
 * max_seconds, calls_per_function, label}. Output: <output_dir>/js_trace_<pid>.json (one per process: the node
 * test runner starts a process per test file).
 */
'use strict';

const fs = require('fs');
const path = require('path');
const Module = require('module');
const util = require('util');

const config = JSON.parse(fs.readFileSync(process.env.CARLEGID_TRACE_CONFIG, 'utf8'));
const real = (p) => { try { return fs.realpathSync(p); } catch (e) { return path.resolve(p); } };
const root = real(config.root);
const focusFiles = new Set((config.focus_files || []).map(real));
const focusFunctions = new Set(config.focus_functions || []);
const maxEvents = Math.max(10, config.max_events || 400);
const perFunction = Math.max(1, config.calls_per_function || 4);
const SKIP = new Set(['node_modules', '.git', 'dist', 'build', 'coverage']);

const calls = [];
const counts = {};
const dropped = {};
let nextId = 1;
let depth = 0;
let events = 0;
let stopped = '';
let outcome = null;
const processed = new Set();

function summarize(value) {
  try {
    if (value && typeof value === 'object' && typeof value.length === 'number' && value.length > 6 && Array.isArray(value)) {
      const head = value.slice(0, 4).map(summarize).join(', ');
      const tail = value.slice(-2).map(summarize).join(', ');
      return `Array(len=${value.length})[${head}, …, ${tail}]`;
    }
    const text = util.inspect(value, { depth: 1, maxArrayLength: 6, maxStringLength: 60, breakLength: Infinity, compact: true });
    return text.length > 120 ? text.slice(0, 119) + '…' : text;
  } catch (error) {
    return '<uninspectable>';
  }
}

function relative(file) { return path.relative(root, file).split(path.sep).join('/'); }

function inProject(file) {
  if (!file || !path.isAbsolute(file)) return false;
  const resolved = real(file);
  if (!(resolved + path.sep).startsWith(root + path.sep)) return false;
  const parts = path.relative(root, resolved).split(path.sep);
  if (parts.slice(0, -1).some((part) => SKIP.has(part))) return false;
  if (resolved === __filename) return false;
  return true;
}

function fileWanted(file) {
  if (!inProject(file)) return false;
  if (focusFiles.size && !focusFiles.has(real(file)) && !focusFunctions.size) return false;
  return true;
}

function functionWanted(file, name) {
  if (!focusFiles.size && !focusFunctions.size) return true;
  return focusFiles.has(real(file)) || focusFunctions.has(name);
}

function record(rec) {
  if (stopped) return;
  calls.push(rec);
  events += 1;
  if (events >= maxEvents) stopped = `event cap reached (${maxEvents} calls)`;
}

function projectFrames(error) {
  const lines = String((error && error.stack) || '').split('\n').slice(1);
  const frames = [];
  for (const line of lines) {
    const match = line.match(/\(?([^()\s]+):(\d+):(\d+)\)?\s*$/);
    if (match && inProject(match[1])) frames.push(`${relative(real(match[1]))}:${match[2]}`);
    if (frames.length >= 3) break;
  }
  return frames.join(' < ');
}

function wrapFunction(fn, name, file) {
  if (typeof fn !== 'function' || fn.__carlegidTraced) return fn;
  if (!functionWanted(file, name) && !functionWanted(file, name.split('.').pop())) return fn;
  const rel = relative(real(file));
  const wrapped = function (...args) {
    const key = `${rel}:${name}`;
    const n = (counts[key] = (counts[key] || 0) + 1);
    const detailed = n <= perFunction && !stopped;
    const rec = { id: nextId++, depth, func: name, file: rel, line: 0, n, args: args.map(summarize), entries: [] };
    depth += 1;
    try {
      const result = new.target ? Reflect.construct(fn, args, new.target) : fn.apply(this, args);
      if (detailed) {
        if (result && typeof result.then === 'function') {
          rec.return = 'Promise';
          result.then((v) => { rec.resolved = summarize(v); }, (e) => { rec.rejected = String(e && e.stack ? e.message : e); });
        } else {
          rec.return = summarize(result);
        }
        record(rec);
      } else {
        dropped[key] = (dropped[key] || 0) + 1;
      }
      return result;
    } catch (error) {
      rec.raised = { type: (error && error.name) || typeof error, msg: String(error && error.message !== undefined ? error.message : error).slice(0, 200),
        line: 0, stack: projectFrames(error) };
      if (!detailed) rec.note = `details not recorded (call #${n} of this function)`;
      record(rec);
      throw error;
    } finally {
      depth -= 1;
    }
  };
  // An ES5 constructor called with `new` builds its instance from new.target.prototype (the wrapper's): sharing the
  // original prototype keeps the instances' methods and instanceof
  if (fn.prototype !== undefined) {
    try { wrapped.prototype = fn.prototype; } catch (e) { /* non-writable prototype */ }
  }
  try { Object.defineProperty(wrapped, 'name', { value: fn.name }); } catch (e) { /* read-only name */ }
  Object.defineProperty(wrapped, '__carlegidTraced', { value: true });
  return wrapped;
}

function isClass(fn) {
  try { return /^class[\s{]/.test(Function.prototype.toString.call(fn)); } catch (e) { return false; }
}

function wrapClass(cls, name, file) {
  const proto = cls.prototype || {};
  for (const key of Object.getOwnPropertyNames(proto)) {
    if (key === 'constructor') continue;
    const descriptor = Object.getOwnPropertyDescriptor(proto, key);
    if (descriptor && typeof descriptor.value === 'function' && descriptor.writable) {
      proto[key] = wrapFunction(descriptor.value, `${name}.${key}`, file);
    }
  }
  for (const key of Object.getOwnPropertyNames(cls)) {
    if (['length', 'name', 'prototype'].includes(key)) continue;
    const descriptor = Object.getOwnPropertyDescriptor(cls, key);
    if (descriptor && typeof descriptor.value === 'function' && descriptor.writable) {
      cls[key] = wrapFunction(descriptor.value, `${name}.${key}`, file);
    }
  }
  return cls;
}

function wrapExports(exported, file) {
  if (typeof exported === 'function') {
    if (isClass(exported)) return wrapClass(exported, exported.name || 'default', file);
    const wrapped = wrapFunction(exported, exported.name || 'default', file);
    for (const key of Object.keys(exported)) {            // module.exports = fn; fn.helper = ...
      try { wrapped[key] = typeof exported[key] === 'function' ? wrapFunction(exported[key], key, file) : exported[key]; } catch (e) { /* frozen */ }
    }
    return wrapped;
  }
  if (exported && typeof exported === 'object') {
    for (const key of Object.keys(exported)) {
      const descriptor = Object.getOwnPropertyDescriptor(exported, key);
      if (!descriptor || typeof descriptor.value !== 'function' || !descriptor.writable) continue;
      exported[key] = isClass(descriptor.value) ? wrapClass(descriptor.value, key, file) : wrapFunction(descriptor.value, key, file);
    }
  }
  return exported;
}

const originalLoad = Module._load;
Module._load = function (request, parent, isMain) {
  const exported = originalLoad.apply(this, arguments);
  if (stopped) return exported;
  let file;
  try { file = Module._resolveFilename(request, parent, isMain); } catch (e) { return exported; }
  if (!fileWanted(file)) return exported;
  const cached = require.cache[file];
  if (processed.has(file)) return cached ? cached.exports : exported;
  processed.add(file);
  const wrapped = wrapExports(exported, file);
  if (cached) cached.exports = wrapped;
  return wrapped;
};

function write() {
  const data = {
    format: 1, runtime: `Node ${process.version}`, backend: 'require hook (exported functions only)', target: config.label || '',
    calls, events, dropped_calls: dropped, stopped, pid: process.pid, outcome,
  };
  const out = path.join(config.output_dir, `js_trace_${process.pid}.json`);
  try { fs.writeFileSync(out, JSON.stringify(data)); } catch (e) { /* the output folder is gone */ }
}

global.__carlegidTraceOutcome = (value) => { outcome = value; };
process.on('exit', (code) => {
  if (!outcome) outcome = { kind: config.kind || 'script', exit_code: code, status: code === 0 ? 'passed' : 'FAILED' };
  write();
});
const timer = setTimeout(() => {
  stopped = `time limit reached (${config.max_seconds || 30} s)`;
  outcome = { kind: config.kind || 'script', exit_code: null, status: 'timeout' };
  write();
  process.exit(124);
}, Math.max(1, config.max_seconds || 30) * 1000);
timer.unref();
