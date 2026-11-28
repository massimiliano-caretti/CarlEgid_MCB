# Vendored libraries of the artifact kinds

The react and mermaid kinds ship these files with the versions they render (under `_vendor/` in the artifact), so
the pages work offline under the artifact CSP (scripts only inline or from the artifact's own files). The bytes are
the same at every publish, so the content-addressed store keeps one blob per artifact. A react version ships only the
libraries its component imports (`kinds/react_libs.py`), and Babel only when Node.js is missing on the server (the
component is otherwise compiled at publish, `kinds/react_compile.py`).

Downloaded once on 2026-11-15 with the owner's approval. Each file was fetched from unpkg.com and from
cdn.jsdelivr.net and both copies were byte-identical. `tests/unit/assistant/artifacts/kinds/test_vendored.py` checks
the sha256 values below.

| File | Package | Version | URL | sha256 | License |
|---|---|---|---|---|---|
| react.production.min.js | react | 18.3.1 | https://unpkg.com/react@18.3.1/umd/react.production.min.js | d949f1c3687aedadcedac85261865f29b17cd273997e7f6b2bfc53b2f9d4c4dd | MIT (LICENSE-react) |
| react-dom.production.min.js | react-dom | 18.3.1 | https://unpkg.com/react-dom@18.3.1/umd/react-dom.production.min.js | 35f4f974f4b2bcd44da73963347f8952e341f83909e4498227d4e26b98f66f0d | MIT (LICENSE-react-dom) |
| babel.min.js | @babel/standalone | 7.26.4 | https://unpkg.com/@babel/standalone@7.26.4/babel.min.js | a12872ea8da3d29b2a296c51bfac7c482e81419c755f2207a49ad9b77200f4ea | MIT (LICENSE-babel-standalone) |
| mermaid.min.js | mermaid | 11.4.1 | https://unpkg.com/mermaid@11.4.1/dist/mermaid.min.js | a43bc1afd446f9c4cc66ac5dd45d02e8d65e26fc5344ec0ef787f88d6ddb6f9e | MIT (LICENSE-mermaid) |

The React libraries were downloaded on 2026-11-15 with the owner's approval of that day ("lucide-react, recharts,
lodash, papaparse, xlsx, d3, mathjs"), each version at least two weeks old. The npm packages were fetched from
unpkg.com and cdn.jsdelivr.net and both copies were byte-identical; SheetJS publishes its current releases only on
its own CDN (cdn.sheetjs.com), so that file has one source. The file names carry the version: the served libraries
are cached as immutable, so a new version must get a new name.

| File | Package | Version | Size | URL | sha256 | License |
|---|---|---|---|---|---|---|
| react-is-18.3.1.min.js | react-is (needed by recharts) | 18.3.1 | 2,310 | https://unpkg.com/react-is@18.3.1/umd/react-is.production.min.js | 750a6877c8377a677d676448e67ab7e331a7c0844fa579286f7def02f8e2dab6 | MIT (LICENSE-react-is) |
| lucide-react-0.577.0.min.js | lucide-react | 0.577.0 (the last 0.x: 1.x has no browser bundle) | 592,740 | https://unpkg.com/lucide-react@0.577.0/dist/umd/lucide-react.min.js | 6c2e34e517072603f1133cf79383063d3c5ed98fbfb4f809a6ccc3c17df8fbe5 | ISC (LICENSE-lucide-react) |
| recharts-3.10.1.js | recharts | 3.10.1 | 593,114 | https://unpkg.com/recharts@3.10.1/umd/Recharts.js | 2578de28c2eb9259c1d86b68102283eb57d59a1d02f6d5d1cdb9846a9fc4d721 | MIT (LICENSE-recharts; bundled: NOTICE-recharts-bundled.txt) |
| lodash-4.18.1.min.js | lodash | 4.18.1 | 73,234 | https://unpkg.com/lodash@4.18.1/lodash.min.js | a8d7e6291ad80256f976ace90824a71018d2f706992c9107b20bdced97bee27b | MIT (LICENSE-lodash) |
| papaparse-5.7.0.min.js | papaparse | 5.7.0 | 18,874 | https://unpkg.com/papaparse@5.7.0/papaparse.min.js | 4d5d2d6e3282b66aafaa5e6de8ca3ae06f8d3440111ae99c6a30f6c00cfac33e | MIT (LICENSE-papaparse) |
| xlsx-0.20.3.full.min.js | xlsx (SheetJS Community Edition) | 0.20.3 | 951,904 | https://cdn.sheetjs.com/xlsx-0.20.3/package/dist/xlsx.full.min.js | cc015130aa8521e7f088f88898eba949ccdcbfb38df0bd129b44b7273c3a6f41 | Apache-2.0 (LICENSE-xlsx) |
| d3-7.9.0.min.js | d3 | 7.9.0 | 279,706 | https://unpkg.com/d3@7.9.0/dist/d3.min.js | f2094bbf6141b359722c4fe454eb6c4b0f0e42cc10cc7af921fc158fceb86539 | ISC (LICENSE-d3) |
| mathjs-15.2.0.js | mathjs | 15.2.0 | 649,724 | https://unpkg.com/mathjs@15.2.0/lib/browser/math.js | b4de1e31da7797c3daaf7b8dae3b1d8bb0a7296c9cc8590f9359ac0250f8ddd6 | Apache-2.0 (LICENSE-mathjs; bundled: NOTICE-mathjs-bundled.txt) |

`NOTICE-*-bundled.txt` are the packages' own `*.LICENSE.txt` files listing what their bundles include (recharts:
decimal.js-light, React's use-sync-external-store shim; mathjs: decimal.js and others). `exports.json` lists the
names each library exports, read from these bundles once with Node.js (`vm`, no network); the react kind checks a
component's named imports against it (a misspelt icon is refused at publish with the near names).

The license files are the packages' own LICENSE files from the same versions. mermaid.min.js bundles its
dependencies, and their notices are kept in the file's "Bundled license information" comment. Those dependencies
include DOMPurify (Apache-2.0 or MPL-2.0), d3 (ISC), cytoscape, dagre-d3-es, KaTeX, khroma, lodash-es, marked, roughjs,
dayjs, stylis and uuid (MIT).

Sucrase was the preferred transpiler, but it publishes no single-file browser build, so @babel/standalone is used.

To update a file: download the new pinned version (at least two weeks old) into an empty folder, check that both CDNs
give the same bytes, then add it under a NEW file name (its version in the name), replace its LICENSE, this table,
`FILES` / `SHA256` in `kinds/vendored.py` and, for a React library, its names in `exports.json`.
