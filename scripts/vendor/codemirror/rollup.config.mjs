// One IIFE file, minified: the same bytes from the same lock (build.sh checks it).
import { nodeResolve } from "@rollup/plugin-node-resolve";
import terser from "@rollup/plugin-terser";

export default {
  input: "entry.js",
  output: { file: "dist/codemirror.min.js", format: "iife", name: "CodeMirror6", generatedCode: "es2015" },
  plugins: [nodeResolve({ browser: true }), terser({ format: { comments: false } })],
};
