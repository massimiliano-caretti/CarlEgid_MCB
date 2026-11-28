// Compiles one React component (JSX / TSX) at publish time with the vendored Babel, run by react_compile.py in the
// sandbox (no network, a time and output limit). The options are the runner's own (assets/react.js compile), so a
// page compiled here behaves like one compiled in the browser.
//   node compile_jsx.cjs <babel.min.js> <runner react.js> <input.json {path, code}> <output.json>
// output: {ok: true, code} | {ok: false, message, line, column}
"use strict";
const fs = require("fs");
const [babelPath, runnerPath, inputPath, outputPath] = process.argv.slice(2);
const Babel = require(babelPath);
const runner = require(runnerPath);
const source = JSON.parse(fs.readFileSync(inputPath, "utf8"));
let result;
try {
  result = { ok: true, code: runner.compile(Babel, String(source.code || ""), String(source.path || "App.jsx")) };
} catch (error) {
  const where = error && error.loc ? error.loc : {};
  const text = String((error && error.message) || error).split("\n")[0];
  result = { ok: false, message: text.slice(0, 500), line: where.line || null, column: where.column || null };
}
fs.writeFileSync(outputPath, JSON.stringify(result));
