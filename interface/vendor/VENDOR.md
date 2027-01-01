# Third-party files of the web interface

These files are copies of other projects' releases, served as they are by `interface/serve_interface.py`. They keep
their own licenses; the license text of each is the `LICENSE-*` file named in the table (the KaTeX fonts: `katex/fonts/OFL.txt`).
The full list of third-party software of the repository is [docs/THIRD_PARTY_NOTICES.md](../../docs/THIRD_PARTY_NOTICES.md).

| File | Project | Version | License | License text |
|---|---|---|---|---|
| `chart.umd.min.js` | Chart.js | 4.4.4 | MIT | `LICENSE-chartjs` |
| `highlight.min.js` | highlight.js | 11.9.0 | BSD-3-Clause | `LICENSE-highlightjs` |
| `hljs-light.min.css`, `hljs-dark.min.css` | highlight.js GitHub themes | 11.9.0 | BSD-3-Clause | `LICENSE-highlightjs` |
| `marked.min.js` | marked | 12.0.2 | MIT | `LICENSE-marked` |
| `purify.min.js` | DOMPurify | 3.1.6 | Apache-2.0 OR MPL-2.0 (used under Apache-2.0) | `LICENSE-dompurify` |
| `katex/katex.min.js`, `katex/katex.min.css` | KaTeX | 0.16.11 | MIT | `LICENSE-katex` |
| `katex/fonts/*.woff2` | KaTeX fonts | 0.16.11 | SIL Open Font License 1.1 | `katex/fonts/OFL.txt` |

`vendor/three.min.js` (three.js 0.187.0, MIT) is not a copy in this folder: `serve_interface.py` (SHARED_VENDOR) serves
the artifacts' own vendored file, `engine/assistant/artifacts/kinds/vendor/three-0.187.0.min.js` (its license
`LICENSE-three` beside it), only when the Entity's living form in the top bar is shown (interface.entity_avatar).

A new or updated library: put its file here, its license text beside it, and a row in this table and in
docs/THIRD_PARTY_NOTICES.md.
