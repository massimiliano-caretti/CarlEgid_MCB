// Runs the document editor's HTML -> Markdown converter (assets/md_convert.js, after doc_markup.js as the document page
// loads them) in node over a tiny DOM built here:
//   node md_runner.mjs <assets dir> [plain]   reads a JSON list of HTML strings on stdin, prints the JSON list of
//                                             Markdown; "plain" leaves doc_markup.js out (as the slides load it)
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

const VOID = new Set(["br", "hr", "img", "input", "meta", "link", "col", "source", "wbr"]);
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: "\"", "#39": "'", nbsp: " " };
const decode = (s) => s.replace(/&(#?\w+);/g, (all, e) => ENTITIES[e] ?? (e[0] === "#" ? String.fromCodePoint(parseInt(e.slice(1), 10)) : all));

class Node {
  constructor(type, name, value) { this.nodeType = type; this.nodeName = name; this.nodeValue = value; this.childNodes = []; this.attrs = {}; this.parentNode = null; }
  getAttribute(key) { return key in this.attrs ? this.attrs[key] : null; }
  get textContent() { return this.nodeType === 3 ? this.nodeValue : this.childNodes.map((c) => c.textContent).join(""); }
  append(child) { child.parentNode = this; this.childNodes.push(child); }
}
function parse(html) {
  const root = new Node(1, "DIV"), stack = [root];
  const re = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9]+)\s*>|<([a-zA-Z0-9]+)((?:\s+[^\s=>\/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*\/?>|([^<]+)/g;
  let m;
  while ((m = re.exec(html))) {
    const top = stack[stack.length - 1];
    if (m[4] !== undefined) top.append(new Node(3, "#text", decode(m[4])));
    else if (m[2]) {
      const el = new Node(1, m[2].toUpperCase());
      for (const a of m[3].matchAll(/([^\s=>\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) el.attrs[a[1].toLowerCase()] = decode(a[2] ?? a[3] ?? a[4] ?? "");
      top.append(el);
      if (!VOID.has(m[2].toLowerCase())) stack.push(el);
    } else if (m[1]) {
      const name = m[1].toUpperCase();
      for (let i = stack.length - 1; i > 0; i--) if (stack[i].nodeName === name) { stack.length = i; break; }
    }
  }
  return root;
}
const context = vm.createContext({});
if (process.argv[3] !== "plain") vm.runInContext(readFileSync(join(process.argv[2], "doc_markup.js"), "utf8"), context, { filename: "doc_markup.js" });
vm.runInContext(readFileSync(join(process.argv[2], "md_convert.js"), "utf8"), context, { filename: "md_convert.js" });
const pages = JSON.parse(readFileSync(0, "utf8"));
console.log(JSON.stringify(pages.map((html) => context.CarlEgidMarkdown.fromNode(parse(html)))));
