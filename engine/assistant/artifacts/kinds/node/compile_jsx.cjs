// Compiles a React component's files (JSX / TSX) at publish time with the vendored Babel, run by react_compile.py in the
// sandbox (no network, a time and output limit). The options are the runner's own (assets/react.js compile), so a
// page compiled here behaves like one compiled in the browser.
//   node compile_jsx.cjs <babel.min.js> <runner react.js> <input.json> <output.json>
// input {path, code} -> output {ok: true, code} | {ok: false, message, line, column}
// input {files: [{path, code}, ...]} -> output {results: [one of those per file, in order]}
"use strict";
const fs = require("fs");
const [babelPath, runnerPath, inputPath, outputPath] = process.argv.slice(2);
const Babel = require(babelPath);
const runner = require(runnerPath);
const source = JSON.parse(fs.readFileSync(inputPath, "utf8"));

function one(item) {
  try {
    return { ok: true, code: runner.compile(Babel, String(item.code || ""), String(item.path || "App.jsx")) };
  } catch (error) {
    const where = error && error.loc ? error.loc : {};
    const text = String((error && error.message) || error).split("\n")[0];
    return { ok: false, message: text.slice(0, 500), line: where.line || null, column: where.column || null };
  }
}

// {files: [{path, code}, ...]} -> {results: [...]} (one Babel load for every file of a component), else one file
const result = Array.isArray(source.files) ? { results: source.files.map(one) } : one(source);
fs.writeFileSync(outputPath, JSON.stringify(result));
