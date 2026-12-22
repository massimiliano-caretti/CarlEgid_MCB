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

lucide-react ships whole only to a page that uses it in a way that cannot be named (a namespace or default import,
`require`, a re-export, the `icons` object): a component that imports its icons by name gets `_build/lucide.<sha>.js`
with only those icons (`kinds/react_icons.py`). That file is cut from this same bundle, in memory, with no code
rewritten: the license banner, the UMD wrapper and the shared Icon / createLucideIcon code, then the definitions of
the imported icons, each a verbatim slice of the bundle, and their exports. Three icons are 2,192 bytes instead of
592,740 bytes; `tests/unit/assistant/artifacts/kinds/test_react_icons.py` checks that every icon splits out and that
both draw the same SVG.

The license files are the packages' own LICENSE files from the same versions. mermaid.min.js bundles its
dependencies, and their notices are kept in the file's "Bundled license information" comment. Those dependencies
include DOMPurify (Apache-2.0 or MPL-2.0), d3 (ISC), cytoscape, dagre-d3-es, KaTeX, khroma, lodash-es, marked, roughjs,
dayjs, stylis and uuid (MIT).

Sucrase was the preferred transpiler, but it publishes no single-file browser build, so @babel/standalone is used.

To update a file: download the new pinned version (at least two weeks old) into an empty folder, check that both CDNs
give the same bytes, then add it under a NEW file name (its version in the name), replace its LICENSE, this table,
`FILES` / `SHA256` in `kinds/vendored.py` and, for a React library, its names in `exports.json`.

## The React libraries of 2026-12-16 (AP-5)

Downloaded once on 2026-12-16 with the owner's approval of that day ("Sì, scarica": three.js, Chart.js, framer-motion,
clsx, tailwind-merge, class-variance-authority, and what the shadcn-style components need: react-day-picker with
date-fns, sonner, embla-carousel-react, cmdk). Every version was the newest at least two weeks old (published before
2026-12-02); the dependencies were resolved with `npm install --package-lock-only --ignore-scripts --before=2026-12-02`
(metadata only: nothing installed, nothing run). Each tarball came from registry.npmjs.org and was accepted only when
its sha512 matched the registry's integrity, which `scripts/dev/vendor_react_libs/lock.json` pins with the version and
license of each package. No package has an install script, and none was run.

A second approval of the same day added react-hook-form 7.92.0 (the form component), vaul 1.1.2 (the drawer), input-otp
1.5.0 (the one-time code field) and react-resizable-panels 4.27.0 (the resizable panels), with the same checks and the
same cut-off (vaul's Radix packages resolved to the versions cmdk already bundles), and esbuild as a build-time
minifier. @hookform/resolvers was not taken: the form validates with react-hook-form's own rules.

Two ways, by what a package publishes:
  COPIED   its own browser build (UMD), byte for byte: Chart.js, framer-motion, clsx, embla-carousel-react,
           react-hook-form and react-day-picker's style sheet.
  BUNDLED  no browser build (ES modules or CommonJS only): `scripts/dev/vendor_react_libs/build.py` rewrites each module
           with the vendored Babel (bundle.cjs: ES modules to CommonJS, comments dropped but @license ones, whitespace
           compacted) into one script that sets a global, its banner naming the packages and versions inside, then
           minifies it with esbuild (names shortened; the `/*!` banner and the `@license` comments kept where they
           are; target ES2022, the syntax the inputs already use, so nothing is rewritten into helpers and the file
           stays the banner and one function, no global but the library's). The same tarballs give the same bytes
           (built twice, compared). React's automatic JSX runtime, which React 18's browser build lacks, is
           mapped to React.createElement.

esbuild 0.28.2 is a BUILD tool only (MIT, docs/THIRD_PARTY_NOTICES.md): never shipped, never run by CarlEgid. build.py
takes its platform package `@esbuild/linux-x64` (pinned in lock.json, `"build_tool"`), whose tarball carries the
binary, so the `esbuild` package and its install script are never used. The tarball is kept outside the repository in
`~/.cache/carlegid-vendor-build/` (or `CARLEGID_VENDOR_BUILD_CACHE`), checked against its sha512 at every build and
unpacked into the build's own folder; another platform needs its own `@esbuild/<platform>` pin first.

To check or rebuild: `python scripts/dev/vendor_react_libs/build.py <empty folder>` downloads the tarballs again,
checks them against lock.json, builds twice and prints each file's size and sha256 (the table below), and writes the
exported names (exports.json's entries for these libraries, read with Node.js in a vm, no network). Chart.js's browser
build leaves out three names its module exports (registerables, plugins, scales): `react_libs.CHART_POSTLUDE` adds them
in the page, so `Chart.register(...registerables)` works as written. vaul and cmdk each bundle their own copy of the
Radix dialog packages (a page that imports both loads that part twice).

Minified by esbuild on 2026-12-16 (the files took a new name, `.min.js`: the served copies are cached as immutable):

| Library | Before | gzip | After | gzip | Raw | gzip |
|---|---|---|---|---|---|---|
| three | 1,136,725 | 223,624 | 817,852 | 198,710 | -28% | -11% |
| three-orbit-controls | 24,721 | 5,123 | 20,980 | 4,785 | -15% | -7% |
| tailwind-merge | 52,466 | 11,905 | 32,056 | 9,950 | -39% | -16% |
| class-variance-authority | 2,550 | 1,006 | 1,410 | 811 | -45% | -19% |
| date-fns | 326,057 | 39,031 | 209,373 | 31,773 | -36% | -19% |
| react-day-picker | 147,106 | 26,606 | 94,308 | 22,564 | -36% | -15% |
| sonner | 49,960 | 11,674 | 36,351 | 10,287 | -27% | -12% |
| cmdk | 148,892 | 31,911 | 95,574 | 28,217 | -36% | -12% |

Not vendored: date-fns' locales (1.1 MB; the calendar names months and days through the browser's Intl in the page's
language), @hookform/resolvers and zod (FormField's rules validate), the motion package (`motion/react` is mapped to
framer-motion, the same code).

| File | Package | Version | How | Size | gzip | sha256 | License |
|---|---|---|---|---|---|---|---|
| three-0.187.0.min.js | three | 0.187.0 | bundled: build/three.module.js + three.core.js (three publishes ES modules only since r160) | 817,852 | 198,710 | 1a9715bc79a61f61685686c9c402a667709f2f34cdab1198e83e7fb8689ced7a | MIT (LICENSE-three) |
| three-orbit-controls-0.187.0.min.js | three (OrbitControls) | 0.187.0 | bundled: examples/jsm/controls/OrbitControls.js, three external | 20,980 | 4,785 | 17d00af28e5c9675e2c65d0f0ea49b2b18f75384598797892e3fb031b3b59896 | MIT (LICENSE-three) |
| chart-4.6.2.umd.min.js | chart.js | 4.6.2 | copied: dist/chart.umd.min.js | 212,619 | 71,941 | 3f288f4f26882c26b58931fb586a9b4f30370b5de38d69dc005b0bd05b08e113 | MIT (LICENSE-chart.js; bundled: @kurkle/color 0.6.6, MIT, its banner kept in the file) |
| framer-motion-14.14.0.min.js | framer-motion | 14.14.0 | copied: dist/framer-motion.js (its UMD build, React 18 or 19) | 237,265 | 80,537 | 1a9c48a6075d03b990844ef2d8170cb51b7464fe011d2595ccb6c6554e34d1c1 | MIT (LICENSE-framer-motion; bundled: motion-dom 14.14.0, motion-utils 14.7.0, MIT, same authors) |
| clsx-2.1.1.min.js | clsx | 2.1.1 | copied: dist/clsx.min.js | 543 | 305 | 232113196916be666253d1565e76e6924d82e4309bb877f0e44c07c73c32e665 | MIT (LICENSE-clsx) |
| tailwind-merge-3.7.3.min.js | tailwind-merge | 3.7.3 | bundled: dist/bundle-cjs.js | 32,056 | 9,950 | 9be43d337e163b96492239d96df77558fadd6a7435457ca624f2964a8d1d28e1 | MIT (LICENSE-tailwind-merge) |
| class-variance-authority-0.7.1.min.js | class-variance-authority | 0.7.1 | bundled: dist/index.js, clsx external | 1,410 | 811 | 1b3df2c334ea245752d9f5930650c6e5e084b50eb548ddde73004a9684032699 | Apache-2.0 (LICENSE-class-variance-authority) |
| date-fns-4.4.0.min.js | date-fns | 4.4.0 | bundled: index.js (every function; no locale but en-US) | 209,373 | 31,773 | 4089aa51b89e1fec3cb55ae329f1f47db33226ff654c7c369c5b11e155ba3b96 | MIT (LICENSE-date-fns) |
| react-day-picker-10.0.2.min.js | react-day-picker | 10.0.2 | bundled: dist/cjs, date-fns external (date-fns-4.4.0.min.js), @date-fns/tz 1.5.0 and date-fns' en-US locale inside | 94,308 | 22,564 | 6287baa0e52820d651f920f8deb62a9fa10563aa0bdd946034a355b23655983a | MIT (LICENSE-react-day-picker; bundled: NOTICE-react-day-picker-bundled.txt) |
| react-day-picker-10.0.2.css | react-day-picker | 10.0.2 | copied: src/style.css (`import "react-day-picker/style.css"`) | 11,314 | 2,215 | 996ebdae962c70f68f1f8dfec7651485f4a5b0faff0814f344da5036a5837a98 | MIT (LICENSE-react-day-picker) |
| sonner-2.0.8.min.js | sonner | 2.0.8 | bundled: dist/index.js (it writes its own style sheet) | 36,351 | 10,287 | dfd50dea1d566b6f9b797f061e532c4803129db1c1873ec19a03e7f7a3b66875 | MIT (LICENSE-sonner) |
| embla-carousel-react-8.6.0.umd.js | embla-carousel-react | 8.6.0 | copied: embla-carousel-react.umd.js (embla-carousel and embla-carousel-reactive-utils 8.6.0 inside) | 19,108 | 7,532 | 9055b1a034a49f50c48cee46ceab83faf5a32adb763c41b37d68cd7cc0a03c66 | MIT (LICENSE-embla-carousel-react: the package ships none, the text is its repository's LICENSE at tag v8.6.0) |
| cmdk-1.1.1.min.js | cmdk | 1.1.1 | bundled: dist/index.js with the 25 packages it needs (Radix dialog and its parts) | 95,574 | 28,217 | 902749e91d822e0a00b322a16e39ea667b52919f741f1e4ce681af3e554e6c1d | MIT (LICENSE-cmdk; bundled: NOTICE-cmdk-bundled.txt, all MIT but tslib 0BSD) |
| react-hook-form-7.92.0.umd.js | react-hook-form | 7.92.0 | copied: dist/index.umd.js | 48,838 | 16,371 | 3ccfa784901f0f5ee70a1db8a1c167b75f4c03610eaa7433f97305639e5af824 | MIT (LICENSE-react-hook-form) |
| vaul-1.1.2.min.js | vaul | 1.1.2 | bundled: dist/index.js with the same 25 packages as cmdk (it writes its own style sheet) | 113,415 | 32,628 | 15f01ba6d5ad6a92b11a3a3baea8262c001b2bdbd50421c013b86e91ba36b656 | MIT (LICENSE-vaul; bundled: NOTICE-vaul-bundled.txt, all MIT but tslib 0BSD) |
| input-otp-1.5.0.min.js | input-otp | 1.5.0 | bundled: dist/index.js (it writes its own style sheet) | 11,285 | 4,664 | a3cc8fd7367ff37684fcebbb605da72fe9784959f2921631ebddac6d5eeb5466 | MIT (LICENSE-input-otp) |
| react-resizable-panels-4.27.0.min.js | react-resizable-panels | 4.27.0 | bundled: dist/react-resizable-panels.cjs (already minified; Group, Panel, Separator, and its Grid and Workspace) | 181,416 | 60,279 | fc6e8903fb5df1f3469abb2e65cffcdcd1f1bba0ad8e4a9d4f735216f17337bb | MIT (LICENSE-react-resizable-panels) |

## The notebook kind's libraries (CodiCEBook)

Copied on 2026-12-14 from the interface's own vendored copies (`interface/vendor/`, listed in its VENDOR.md and in
docs/THIRD_PARTY_NOTICES.md): the same bytes, nothing downloaded. marked renders a notebook's Markdown cells,
DOMPurify sanitises that Markdown and the HTML outputs a notebook stores, KaTeX draws the mathematics. The KaTeX style
sheet names its fonts by a relative address, so the fonts sit in `katex-0.16.11/fonts/` beside it and a notebook's
version ships them under `_vendor/katex-0.16.11/fonts/` (`vendored.katex_files()`), the style sheet inlined in the page
with those addresses (`vendored.katex_style()`); only the woff2 fonts are kept, as in the interface (a browser that
reads woff2 never asks for the others).

| File | Package | Version | Size | Copied from | sha256 | License |
|---|---|---|---|---|---|---|
| marked-12.0.2.min.js | marked | 12.0.2 | 35,479 | `interface/vendor/marked.min.js` | 15fabce5b65898b32b03f5ed25e9f891a729ad4c0d6d877110a7744aa847a894 | MIT (LICENSE-marked) |
| purify-3.1.6.min.js | DOMPurify | 3.1.6 | 21,496 | `interface/vendor/purify.min.js` | c0845096a7c4a6741f362ac506c94c1c7d27dc603bcc1bf64a587f76f2dbe3a1 | Apache-2.0 OR MPL-2.0, used under Apache-2.0 (LICENSE-dompurify) |
| katex-0.16.11.min.js | KaTeX | 0.16.11 | 275,414 | `interface/vendor/katex/katex.min.js` | e6bfe5deebd4c7ccd272055bab63bd3ab2c73b907b6e6a22d352740a81381fd4 | MIT (LICENSE-katex) |
| katex-0.16.11/katex.min.css | KaTeX | 0.16.11 | 23,335 | `interface/vendor/katex/katex.min.css` | 717bc9ae7853b61f0f76455dddf0ecd4f527a783f42de2ac24684899c1c46258 | MIT (LICENSE-katex) |
| katex-0.16.11/fonts/KaTeX_AMS-Regular.woff2 | KaTeX fonts | 0.16.11 | 28,076 | `interface/vendor/katex/fonts/KaTeX_AMS-Regular.woff2` | 0cdd387c9590a1a9f9794560022dbb59654a7d86f187aa0c81495ad42d3a7308 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Caligraphic-Bold.woff2 | KaTeX fonts | 0.16.11 | 6,912 | `interface/vendor/katex/fonts/KaTeX_Caligraphic-Bold.woff2` | de7701e42cf1f4cf0b766c03fb27977207eee2f4fd5d76fa82188406da43ea4c | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Caligraphic-Regular.woff2 | KaTeX fonts | 0.16.11 | 6,908 | `interface/vendor/katex/fonts/KaTeX_Caligraphic-Regular.woff2` | 5d53e70ad607c2352162dec9e0923fb54ecdafaccbf604cd8dcf7d00facb989b | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Fraktur-Bold.woff2 | KaTeX fonts | 0.16.11 | 11,348 | `interface/vendor/katex/fonts/KaTeX_Fraktur-Bold.woff2` | 74444efd593c005e3f4573b44524704c0af0a937fe911cca9e94068d0d140d3f | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Fraktur-Regular.woff2 | KaTeX fonts | 0.16.11 | 11,316 | `interface/vendor/katex/fonts/KaTeX_Fraktur-Regular.woff2` | 51814d270d06ff0255dba0799994fa4d8c84d11f09951d47595f4abb1f3602dc | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Main-Bold.woff2 | KaTeX fonts | 0.16.11 | 25,324 | `interface/vendor/katex/fonts/KaTeX_Main-Bold.woff2` | 0f60d1b897938ec918c8ce073092411baf9438f6739465693ff18b0f9d20b021 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Main-BoldItalic.woff2 | KaTeX fonts | 0.16.11 | 16,780 | `interface/vendor/katex/fonts/KaTeX_Main-BoldItalic.woff2` | 99cd42a3c072d918f2f44984a807cf7aa16e13545fd0875fc07c6c65f99e715b | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Main-Italic.woff2 | KaTeX fonts | 0.16.11 | 16,988 | `interface/vendor/katex/fonts/KaTeX_Main-Italic.woff2` | 97479ca6cce906abc961ecac96faa5f9ca2e61b8e7670d475826bcdee9a7c267 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Main-Regular.woff2 | KaTeX fonts | 0.16.11 | 26,272 | `interface/vendor/katex/fonts/KaTeX_Main-Regular.woff2` | c2342cd8b869e01752a9321dc17213fc40d4d04c79688c1d43f2cf316abd7866 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Math-BoldItalic.woff2 | KaTeX fonts | 0.16.11 | 16,400 | `interface/vendor/katex/fonts/KaTeX_Math-BoldItalic.woff2` | dc47344dbb6cb5b655c8460d561f4df5f501b90c804ad3c6cec65fe322351ab1 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Math-Italic.woff2 | KaTeX fonts | 0.16.11 | 16,440 | `interface/vendor/katex/fonts/KaTeX_Math-Italic.woff2` | 7af58c5ec8f132a2ddde9027c6d7814decce4d3b822a11192a42a20e2e973264 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_SansSerif-Bold.woff2 | KaTeX fonts | 0.16.11 | 12,216 | `interface/vendor/katex/fonts/KaTeX_SansSerif-Bold.woff2` | e99ae51144bf1232efcc1bfe5add36262c6866b0faab24fa75740e1b98577a62 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_SansSerif-Italic.woff2 | KaTeX fonts | 0.16.11 | 12,028 | `interface/vendor/katex/fonts/KaTeX_SansSerif-Italic.woff2` | 00b26ac825e2095056396e0553b8ac26d3f8ad158c3826e28b4c45b385c4714a | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_SansSerif-Regular.woff2 | KaTeX fonts | 0.16.11 | 10,344 | `interface/vendor/katex/fonts/KaTeX_SansSerif-Regular.woff2` | 68e8c73ef42afd3ccec58bf0fba302cce448938e7fc020a5e31f8a952eee1342 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Script-Regular.woff2 | KaTeX fonts | 0.16.11 | 9,644 | `interface/vendor/katex/fonts/KaTeX_Script-Regular.woff2` | 036d4e95149b69ff9bcc0cd55771efeb25ffa3947293e69acd78d5ac328c684b | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Size1-Regular.woff2 | KaTeX fonts | 0.16.11 | 5,468 | `interface/vendor/katex/fonts/KaTeX_Size1-Regular.woff2` | 6b47c40166b6dbe21a5dfca7718413f2147fd2399be1ba605d8ad39cedf25dfe | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Size2-Regular.woff2 | KaTeX fonts | 0.16.11 | 5,208 | `interface/vendor/katex/fonts/KaTeX_Size2-Regular.woff2` | d04c54219f9eaec6d4d4fd42dfb28785975a4794d6b2fc71e566b9cd6db842dd | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Size3-Regular.woff2 | KaTeX fonts | 0.16.11 | 3,624 | `interface/vendor/katex/fonts/KaTeX_Size3-Regular.woff2` | 73d591271b1604960cb10bb90fee021670af7297017e0e98480b332d11f51995 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Size4-Regular.woff2 | KaTeX fonts | 0.16.11 | 4,928 | `interface/vendor/katex/fonts/KaTeX_Size4-Regular.woff2` | a4af7d414440a1c1790825cfb700cf9cf43b0f2c4b04f0ebc523011ad9853ec0 | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |
| katex-0.16.11/fonts/KaTeX_Typewriter-Regular.woff2 | KaTeX fonts | 0.16.11 | 13,568 | `interface/vendor/katex/fonts/KaTeX_Typewriter-Regular.woff2` | 71d517d67827787cfabdf186914cc3358eda539e37931941f2b2fd4a21f68c0b | SIL OFL 1.1 (katex-0.16.11/fonts/OFL.txt) |

## The notebook kind's cell editor: CodeMirror 6, built here (CodiCEBook)

CodeMirror 6 ships no single browser file, so this one is BUILT, not downloaded (the owner accepted the build step on
2026-12-14): `scripts/dev/vendor_codemirror/` holds the inputs (`package.json` with exact versions, `package-lock.json`
with each package's published integrity hash, `entry.js` naming what the page uses, `rollup.config.mjs`) and
`build.sh`, which copies them into an empty folder outside the repository, installs exactly the locked tree with
`npm ci --ignore-scripts` (no package runs anything), bundles it with Rollup 4.69.0 into one IIFE (the global
`CodeMirror6`) minified by terser, builds twice and refuses two different outputs. Every package was resolved with
`npm install --before=2026-11-30`, so each version was at least two weeks old on 2026-12-14. The check replaces the
two-CDN comparison of a downloaded file: rebuild and compare the sha256 below. Built on 2026-12-14 with Node 22.22.1
and npm 9.2.0: the same bytes four times out of four, two of them from a separate, empty npm cache (a real download
from the registry). Bundled, all MIT (NOTICE-codemirror-bundled.txt):
  @codemirror/state 6.7.6, view 6.44.2, commands 6.11.2, language 6.13.1, autocomplete 6.20.4, search 6.7.3,
  lang-python 6.2.1, legacy-modes 6.5.5 (Julia, R and shell modes), streamparser 6.0.0;
  @lezer/common 1.5.7, highlight 1.2.5, lr 1.4.13, python 1.1.20;
  @marijn/find-cluster-break 1.0.4, crelt 1.0.7, style-mod 4.1.5, w3c-keyname 2.2.8. The page fetches it only for who may edit, after its first
paint (assets/notebook_editor.js); the file name carries @codemirror/view's version.

| File | Package | Version | Size | Built by | sha256 | License |
|---|---|---|---|---|---|---|
| codemirror-6.44.2.min.js | CodeMirror 6 (17 packages, above) | view 6.44.2 | 444,614 | `scripts/dev/vendor_codemirror/build.sh` | 3cf243fef2c22ea905fb6fcd294b154c7b2a469dc34d5b84155900db5c38e774 | MIT (LICENSE-codemirror; bundled: NOTICE-codemirror-bundled.txt) |

To update it: change the versions in `package.json` (each at least two weeks old), run `npm install --before=<date two
weeks ago> --ignore-scripts` in an empty folder to make the new lock, copy the lock back, run `build.sh` into another
empty folder, then give the file a NEW name and update this table, `FILES` / `SHA256` in `kinds/vendored.py`, the
notice and docs/THIRD_PARTY_NOTICES.md.
