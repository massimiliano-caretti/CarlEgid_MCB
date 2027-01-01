// Type check of the interface's checked JavaScript files: interface/jsconfig.json lists them (strict false; checkJs
// false, so a file is checked because it starts with `// @ts-check`, and the files it imports are only read for their
// types). No build step: nothing is compiled or shipped, TypeScript only reads.
//
//   node scripts/dev/check_js_types.mjs            exit 0 = no error, 1 = errors (listed), 2 = no TypeScript found
//   node scripts/dev/check_js_types.mjs <jsconfig>  another configuration (the tests' probes)
//
// TypeScript is a development check only, pinned in scripts/dev/js_types/package.json and never installed by
// CarlEgid (`npm install` there needs the owner's OK). Until then the first copy found is used: $CARLEGID_TYPESCRIPT
// (typescript.js or its package folder), scripts/dev/js_types/node_modules/typescript, or the copy bundled with
// VS Code; a version other than the pin is said, not refused.
import { createRequire } from "node:module";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..", "..");
const config = resolve(process.argv[2] || join(root, "interface", "jsconfig.json"));
const pinned = JSON.parse(readFileSync(join(here, "js_types", "package.json"), "utf8")).devDependencies.typescript;

function candidates() {
  const found = [];
  if (process.env.CARLEGID_TYPESCRIPT) found.push(process.env.CARLEGID_TYPESCRIPT);
  found.push(join(here, "js_types", "node_modules", "typescript"));
  // The copy VS Code ships with its JavaScript support, where the usual installs put it (Linux, Windows, macOS)
  const bundled = join("resources", "app", "extensions", "node_modules", "typescript");
  for (const app of ["/usr/share/code", "/usr/lib/code", "/opt/visual-studio-code", "/snap/code/current/usr/share/code",
                     join(process.env.LOCALAPPDATA || homedir(), "Programs", "Microsoft VS Code")]) {
    found.push(join(app, bundled));
  }
  found.push("/Applications/Visual Studio Code.app/Contents/Resources/app/extensions/node_modules/typescript");
  return found;
}

function loadTypeScript() {
  const require = createRequire(import.meta.url);
  for (const candidate of candidates()) {
    const file = candidate.endsWith(".js") ? candidate : join(candidate, "lib", "typescript.js");
    if (existsSync(file)) return { ts: require(file), from: file };
  }
  return null;
}

const loaded = loadTypeScript();
if (!loaded) {
  console.error(`TypeScript not found: set CARLEGID_TYPESCRIPT, or (with the owner's OK) run npm install in ` +
                `scripts/dev/js_types (typescript ${pinned})`);
  process.exit(2);
}
const { ts, from } = loaded;
if (ts.version !== pinned) console.log(`note: TypeScript ${ts.version} (${from}); the pin is ${pinned}`);
const read = ts.readConfigFile(config, ts.sys.readFile);
if (read.error) {
  console.error(ts.flattenDiagnosticMessageText(read.error.messageText, "\n"));
  process.exit(1);
}
const parsed = ts.parseJsonConfigFileContent(read.config, ts.sys, dirname(config));
const program = ts.createProgram(parsed.fileNames, parsed.options);
const diagnostics = ts.getPreEmitDiagnostics(program);
for (const diagnostic of diagnostics) {
  const text = ts.flattenDiagnosticMessageText(diagnostic.messageText, "\n");
  if (diagnostic.file) {
    const { line, character } = diagnostic.file.getLineAndCharacterOfPosition(diagnostic.start);
    const name = diagnostic.file.fileName.startsWith(root) ? diagnostic.file.fileName.slice(root.length + 1)
      : diagnostic.file.fileName;
    console.log(`${name}:${line + 1}:${character + 1} TS${diagnostic.code} ${text}`);
  } else {
    console.log(`TS${diagnostic.code} ${text}`);
  }
}
console.log(`${parsed.fileNames.length} files checked, ${diagnostics.length} error(s) (TypeScript ${ts.version})`);
process.exit(diagnostics.length ? 1 : 0);
