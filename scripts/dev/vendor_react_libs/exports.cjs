// The names each library's global exports (exports.json: the react kind checks a component's named imports against
// them), read by loading the built files in a Node.js vm context after React's: no network, no file written.
//     node exports.cjs '{"react": [files], "libraries": {name: {files: [...], global: "THREE"}}}'
"use strict";
const fs = require("fs");
const vm = require("vm");

const plan = JSON.parse(process.argv[2]);
const found = {};
for (const [name, library] of Object.entries(plan.libraries)) {
  const quiet = { log() {}, warn() {}, error() {}, info() {}, debug() {} };
  const context = vm.createContext({ console: quiet, queueMicrotask, setTimeout, clearTimeout, performance });
  context.window = context;
  context.self = context;
  for (const file of plan.react.concat(library.files)) {
    vm.runInContext(fs.readFileSync(file, "utf8"), context, { filename: file });
  }
  const value = context[library.global];
  if (value == null) throw new Error(`${name}: window.${library.global} was not set`);
  found[name] = Object.keys(value).filter((key) => key !== "__esModule" && key !== "default").sort();
}
process.stdout.write(JSON.stringify(found));
