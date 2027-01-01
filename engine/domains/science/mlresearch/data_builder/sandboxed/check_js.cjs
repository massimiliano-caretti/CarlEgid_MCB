// A recipe's JavaScript check over many rows, run by the data builder INSIDE CarlEgid's code sandbox
// (sandbox_checks.py): node check_js.cjs <request.json>.
//
// The request: {"code": "function check(value, row) {...}", "items": [{"value", "row"}], "timeout_s"}. check() returns
// true / false, [ok, reason] or {ok, reason}; an exception or a run longer than timeout_s is a failed check with its
// reason. The code runs in a fresh vm context (no require, no process); the answer is one line on stdout:
// MARKER + {"results": [[ok, reason], ...]} or {"error": "..."}.
"use strict";

const fs = require("fs");
const vm = require("vm");

const MARKER = "CARLEGID_CHECK_RESULT ";
const answer = (value) => process.stdout.write(MARKER + JSON.stringify(value) + "\n");
const text = (value) => String(value ?? "").slice(0, 500);

function verdict(value) {
  if (Array.isArray(value) && value.length) return [Boolean(value[0]), text(value[1])];
  if (value && typeof value === "object") return [Boolean(value.ok), text(value.reason)];
  if (value === undefined || value === null) return [false, "check() returned nothing (return true or false)"];
  return [Boolean(value), ""];
}

const request = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const timeout = Math.max(1, Math.round(Number(request.timeout_s || 10) * 1000));
const context = vm.createContext({ console: { log() {}, error() {}, warn() {} } });
try {
  vm.runInContext(`${request.code}\n;globalThis.__check = typeof check === "function" ? check : undefined;`, context, { timeout });
} catch (error) {
  answer({ error: text(`${error?.name || "Error"}: ${error?.message || error}`) });
  process.exit(0);
}
if (typeof context.__check !== "function") {
  answer({ error: "define function check(value, row)" });
  process.exit(0);
}
const results = [];
for (const item of request.items || []) {
  context.__value = item.value;
  context.__row = item.row;
  try {
    results.push(verdict(vm.runInContext("__check(__value, __row)", context, { timeout })));
  } catch (error) {
    results.push([false, text(`${error?.name || "Error"}: ${error?.message || error}`)]);
  }
}
answer({ results });
