// Bundles one library of the react kind from the files of its npm packages into ONE plain script that sets a global
// (kinds/vendor/VENDOR.md), for the packages that publish no browser build. Run by build.py, never by the engine:
//     node bundle.cjs <babel.min.js> <build.json> <out.js>
// build.json: {packages: {name: folder}, entry: "pkg/sub/path", global: "THREE", banner: "...",
//              externals: [[regex, "window.React"]...], aliases: {"tslib": "tslib/tslib.es6.js"}}
// Nothing of the packages runs here: each module is read as text and rewritten by the vendored Babel (the same file
// react_compile.py runs) from ES modules to CommonJS, comments dropped except @license ones, whitespace compacted.
// The output wraps every module in a function and resolves its require() through a table made here:
//   (function(){ var E=[externals], F=[modules], R=[require maps]; ...; window.<global>=q(0); })();
// The same inputs always give the same bytes (modules in first-required order).
"use strict";
const fs = require("fs");
const path = require("path");

const [babelPath, buildPath, outPath] = process.argv.slice(2);
const Babel = require(babelPath);
const build = JSON.parse(fs.readFileSync(buildPath, "utf8"));
const packages = Object.entries(build.packages).map(([name, folder]) => [name, path.resolve(folder)]);
const externals = (build.externals || []).map(([pattern, expression]) => [new RegExp(pattern), expression]);
const aliases = build.aliases || {};
const manifests = new Map();

function manifest(folder) {
  if (!manifests.has(folder)) manifests.set(folder, JSON.parse(fs.readFileSync(path.join(folder, "package.json"), "utf8")));
  return manifests.get(folder);
}

function owner(file) {
  let found = null;
  for (const [name, folder] of packages) {
    if (file.startsWith(folder + path.sep) && (!found || folder.length > found[1].length)) found = [name, folder];
  }
  if (!found) throw new Error(`${file} is in none of the packages`);
  return found;
}

// the "browser" field's file map ({"./es5/node.js": "./es5/browser.js"})
function browserFile(file) {
  const [, folder] = owner(file);
  const map = manifest(folder).browser;
  if (!map || typeof map !== "object") return file;
  for (const [from, to] of Object.entries(map)) {
    if (typeof to === "string" && path.resolve(folder, from) === file) return path.resolve(folder, to);
  }
  return file;
}

function asFile(base) {
  const inner = path.join(base, "package.json");             // a sub-folder entry point ({"main": "../dist/x.js"})
  if (fs.existsSync(inner)) {
    const main = JSON.parse(fs.readFileSync(inner, "utf8")).main;
    if (main) return asFile(path.resolve(base, main));
  }
  for (const candidate of [base, base + ".js", base + ".cjs", base + ".mjs", path.join(base, "index.js"),
    path.join(base, "index.cjs")]) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return browserFile(candidate);
  }
  return null;
}

// a package.json "exports" entry: browser, then require, then default, then import
function pick(entry) {
  if (typeof entry === "string") return entry;
  if (Array.isArray(entry)) return pick(entry[0]);
  if (!entry || typeof entry !== "object") return null;
  for (const condition of ["browser", "require", "default", "import"]) {
    if (condition in entry) {
      const found = pick(entry[condition]);
      if (found) return found;
    }
  }
  return null;
}

function bare(spec) {
  const parts = spec.split("/");
  const name = spec.startsWith("@") ? parts.slice(0, 2).join("/") : parts[0];
  const sub = spec.slice(name.length + 1);
  const known = packages.find(([candidate]) => candidate === name);
  if (!known) return null;
  const folder = known[1], meta = manifest(folder);
  const exported = meta.exports;
  if (sub) {
    const entry = exported && typeof exported === "object" && !Array.isArray(exported) ? exported["./" + sub] : null;
    const chosen = entry ? pick(entry) : null;
    return asFile(path.resolve(folder, chosen || sub));
  }
  if (typeof meta.browser === "string") return asFile(path.resolve(folder, meta.browser));
  const main = exported ? pick(typeof exported === "object" && "." in exported ? exported["."] : exported) : null;
  return asFile(path.resolve(folder, main || meta.main || "index.js"));
}

function resolve(spec, from) {
  if (aliases[spec]) spec = aliases[spec];
  for (let i = 0; i < externals.length; i++) if (externals[i][0].test(spec)) return { external: i };
  const file = spec.startsWith(".") ? asFile(path.resolve(path.dirname(from), spec)) : bare(spec);
  if (!file) throw new Error(`cannot resolve "${spec}" from ${from}`);
  return { file };
}

function transform(file) {
  const code = fs.readFileSync(file, "utf8");
  return Babel.transform(code, {
    filename: path.basename(file), sourceType: "unambiguous", plugins: ["transform-modules-commonjs"],
    compact: true, minified: true, comments: false, babelrc: false, configFile: false,
    shouldPrintComment: (text) => /@license|@preserve/.test(text)
  }).code;
}

const REQUIRE = /(?<![\w$.])require\(\s*(["'])([^"'\n]+)\1\s*\)/g;
const ids = new Map(), modules = [], maps = [];

function add(file) {
  if (ids.has(file)) return ids.get(file);
  const id = modules.length;
  ids.set(file, id);
  modules.push(null);
  maps.push(null);
  const code = transform(file);
  modules[id] = code;
  const map = {};
  for (const match of code.matchAll(REQUIRE)) {
    const spec = match[2];
    if (spec in map) continue;
    const found = resolve(spec, file);
    map[spec] = "external" in found ? -1 - found.external : add(found.file);
  }
  maps[id] = map;
  return id;
}

const entry = resolve(build.entry, path.join(process.cwd(), "entry.js"));
if (!entry.file) throw new Error("the entry is an external");
add(entry.file);

const out = [
  build.banner ? `/*! ${build.banner.replace(/\*\//g, "* /")} */` : "",
  "(function(){var process={env:{NODE_ENV:\"production\"}};",
  `var E=[${externals.map(([, expression]) => expression).join(",")}];`,
  "var F=[\n" + modules.map((code) => `function(module,exports,require){${code}\n}`).join(",\n") + "\n];",
  `var R=${JSON.stringify(maps)};`,
  "var C=[];",
  "function q(i){var c=C[i];if(c)return c.exports;c=C[i]={exports:{}};" +
    "F[i].call(c.exports,c,c.exports,function(s){var t=R[i][s];" +
    "if(t===undefined)throw new Error(\"Cannot find module '\"+s+\"'\");return t<0?E[-1-t]:q(t);});return c.exports;}",
  `window.${build.global}=q(0);`,
  "})();\n"
].filter(Boolean).join("\n");
fs.writeFileSync(outPath, out);
process.stdout.write(`${modules.length} modules, ${Buffer.byteLength(out)} bytes\n`);
