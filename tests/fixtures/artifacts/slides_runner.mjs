// Runs the slides editor's pure parts in node (assets/slides_model.js, slides_show.js, design_tokens.js):
//   node slides_runner.mjs <assets dir>   reads {deck: island data, edits: [[slide, region, Markdown]], keys: [[key,
//   count, digits]], design: design island} on stdin, prints {markdown, json, keys, layout, design}
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

const context = vm.createContext({ setTimeout, clearTimeout });
for (const name of ["slides_model.js", "slides_show.js", "design_tokens.js"]) {
  vm.runInContext(readFileSync(join(process.argv[2], name), "utf8"), context, { filename: name });
}
const input = JSON.parse(readFileSync(0, "utf8"));
const Model = context.CarlEgidSlideModel;
const out = {};
if (input.deck) {
  const deck = Model.create(input.deck);
  for (const [index, region, text] of input.edits || []) deck.slides[index].md[region] = text;
  for (const [index, layout] of input.layouts || []) Model.setLayout(deck.slides[index], layout);
  out.markdown = Model.toMarkdown(deck);
  deck.format = "json";
  out.json = Model.toJSON(deck);
  out.regions = deck.slides.map((slide) => ({ layout: slide.layout, md: slide.md }));
}
if (input.keys) out.keys = input.keys.map(([key, count, digits]) => context.CarlEgidSlideShow.keyAction(key, count, digits));
if (input.clock) out.clock = input.clock.map((seconds) => context.CarlEgidSlideShow.clock(seconds));
if (input.design) {
  const tokens = context.CarlEgidDesignTokens;
  out.design = tokens.saved(input.design);
  out.resolved = tokens.resolve(tokens.merged(input.design), "{colors.primary}", "colour");
  out.wrongKind = tokens.resolve(tokens.merged(input.design), "{colors.primary}", "number");
}
console.log(JSON.stringify(out));
