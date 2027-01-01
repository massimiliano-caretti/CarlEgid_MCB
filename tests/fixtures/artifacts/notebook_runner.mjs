// Runs the notebook kind's model (assets/notebook_model.js) in node:
//   node notebook_runner.mjs <assets dir>   reads {payload, steps: [[operation, ...arguments]]} on stdin and prints
//   {text, draft, outOfOrder, dirty, ids, drafted} after the steps (operation: setSource, setType, insert, remove, move,
//   setLanguage, applyDraft: a draft taken from another model, given as its steps; drafted: that model's text)
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

const context = { globalThis: {} };
context.globalThis = context;
vm.createContext(context);
vm.runInContext(readFileSync(join(process.argv[2], "notebook_model.js"), "utf8"), context);
const { CodiCEBookModel } = context;

function run(payload, steps) {
  const model = CodiCEBookModel.load(payload);
  let drafted = null;
  for (const [operation, ...args] of steps) {
    if (operation === "applyDraft") { const other = run(payload, args[0]); drafted = other.text; model.applyDraft(other.draft); }
    else model[operation](...args);
  }
  return { text: model.serialize(), draft: model.draft(), outOfOrder: model.outOfOrder(), dirty: model.dirty(),
           ids: model.cells.map((cell, index) => model.id(index)), drafted };
}

const input = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(input.map(({ payload, steps }) => run(payload, steps))));
