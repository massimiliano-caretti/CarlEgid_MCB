// Runs formula_vectors.json against the spreadsheet formula engine: node formula_runner.mjs <assets dir> <vectors>
// Prints one JSON line {passed, failures: [...], functions, aliases, missing}: RAND is seeded (the same numbers on
// every run), the day-first date order is used, and every alias of formula_names.json must name a function.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

export const ENGINE = ["formula.js", "formula_graph.js", "formula_functions.js", "formula_math.js", "formula_text.js",
                       "formula_lookup.js", "formula_dates.js"];

export function engine(assets) {
  const context = vm.createContext({});
  for (const name of ENGINE) vm.runInContext(readFileSync(join(assets, name), "utf8"), context, { filename: name });
  const F = context.CarlEgidFormula;
  const names = JSON.parse(readFileSync(join(assets, "formula_names.json"), "utf8"));
  for (const [lang, table] of Object.entries(names)) {
    if (lang === "about") continue;
    for (const [alias, target] of Object.entries(table)) {
      F.ALIASES[alias] = target;
      F.ALIASES[alias.normalize("NFD").replace(/[̀-ͯ]/g, "")] = target;
    }
  }
  let seed = 42;
  F.random = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
  return F;
}

const [assets, vectors] = process.argv.slice(2);
if (assets && vectors) {
  const F = engine(assets);
  const cases = JSON.parse(readFileSync(vectors, "utf8")).cases;
  const failures = [];
  let passed = 0;
  for (const item of cases) {
    const sheets = item.sheets || [{ name: "Sheet1", cells: item.cells }];
    let book;
    try {
      book = new F.Workbook(JSON.parse(JSON.stringify({ sheets }))).recalc();
      for (const edit of item.edits || []) {             // incremental: change cells, then update()
        const cells = book.sheets[0].cells;
        for (const [name, cell] of Object.entries(edit)) { if (cell === null) delete cells[name]; else cells[name] = cell; }
        book.update(0, Object.keys(edit).map((name) => { const p = F.parseCell(name); return { row: p.row, col: p.col }; }));
      }
    } catch (error) {
      failures.push(`${item.name}: threw ${error && error.stack}`);
      continue;
    }
    for (const [cell, expected] of Object.entries(item.expect)) {
      const got = book.value(0, cell);
      const same = typeof expected === "object" && expected !== null
        ? F.isErr(got) && got.error === expected.error
        : typeof expected === "number" ? typeof got === "number" && Math.abs(got - expected) < 1e-6 * Math.max(1, Math.abs(expected)) : got === expected;
      if (same) passed += 1;
      else failures.push(`${item.name} ${cell}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(got)}`);
    }
  }
  const missing = Object.entries(F.ALIASES).filter(([, target]) => !F.FUNCTIONS[target]).map(([alias]) => alias);
  console.log(JSON.stringify({ passed, failures, functions: Object.keys(F.FUNCTIONS).length,
                               aliases: Object.keys(F.ALIASES).length, missing }));
}
