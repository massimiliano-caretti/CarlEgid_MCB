# Third-party software, models and trademarks

CarlEgid's own source code is released under the MIT license ([LICENSE](../LICENSE), Copyright (c) 2026 Massimiliano
Caretti). This page lists everything CarlEgid contains or uses that was written by others, with its license, so that
anyone who copies, installs or redistributes CarlEgid knows which terms apply to which part.

There are four kinds of third-party material, with different consequences:

| Kind | In this repository? | Whose license applies | Where |
|---|---|---|---|
| Vendored files (JavaScript libraries, fonts, icons, images, one small face-detection model) | **yes**, copied into the tree | their own license; the notice travels with the file | [1](#1-files-copied-into-this-repository) |
| Python packages | no: installed by the user from PyPI / conda-forge | their own license, between the user and their authors | [2](#2-python-packages) |
| External programs and services | no: installed and run by the user | their own license or terms of service | [3](#3-external-programs-and-services) |
| Model weights | no: downloaded by the user (one exception: the 232 KB YuNet face detector, section 1) | their own license, which the user accepts | [4](#4-model-families) |

Audit of 2026-12-07 (commit `25cd56d90`): licenses read from the installed package metadata of the engine and agent
environments, from the license files in the tree and, where no local metadata existed, from the projects' published
license. Nothing that blocks the MIT license of CarlEgid's own code was found; the copyleft items and what they mean
for a redistributed bundle are in [section 5](#5-copyleft-items-and-what-they-mean).

## 1. Files copied into this repository

Every vendored file keeps its license; the license text is the file named in the last column.

| Path | Project | Version | License | License text |
|---|---|---|---|---|
| `interface/vendor/chart.umd.min.js` | Chart.js | 4.4.4 | MIT | `interface/vendor/LICENSE-chartjs` |
| `interface/vendor/highlight.min.js`, `hljs-*.min.css` | highlight.js | 11.9.0 | BSD-3-Clause | `interface/vendor/LICENSE-highlightjs` |
| `interface/vendor/marked.min.js` | marked | 12.0.2 | MIT | `interface/vendor/LICENSE-marked` |
| `interface/vendor/purify.min.js` | DOMPurify | 3.1.6 | Apache-2.0 OR MPL-2.0 (used under Apache-2.0) | `interface/vendor/LICENSE-dompurify` |
| `interface/vendor/katex/` (JS, CSS) | KaTeX | 0.16.11 | MIT | `interface/vendor/LICENSE-katex` |
| `interface/vendor/katex/fonts/*.woff2` | KaTeX fonts | 0.16.11 | SIL Open Font License 1.1 | `interface/vendor/katex/fonts/OFL.txt` |
| `interface/js/utils/lucide_icons.js`, icon shapes in `interface/index.html` | Lucide (lucide-static) | 0.460.0 | ISC | `interface/assets/icons/lucide/LICENSE` |
| `interface/assets/earth/*.jpg` | NASA Blue Marble / Black Marble (via Wikimedia Commons) | - | public domain (US government work) | `interface/assets/earth/SOURCES.md` |
| `integrations/vscode-carlegid/media/highlight.min.js` | highlight.js | 11.9.0 | BSD-3-Clause | `integrations/vscode-carlegid/media/LICENSE-highlightjs` |
| `engine/assistant/artifacts/kinds/vendor/react*.js` | React, React DOM, react-is | 18.3.1 | MIT | `LICENSE-react`, `LICENSE-react-dom`, `LICENSE-react-is` (same folder) |
| `engine/assistant/artifacts/kinds/vendor/babel.min.js` | @babel/standalone | 7.26.4 | MIT | `LICENSE-babel-standalone` |
| `engine/assistant/artifacts/kinds/vendor/mermaid.min.js` | Mermaid (bundles DOMPurify, js-yaml, lodash-es, cytoscape, dagre-d3-es, KaTeX, marked, d3 and others, all MIT / ISC / Apache-2.0) | 11.4.1 | MIT | `LICENSE-mermaid` |
| `engine/assistant/artifacts/kinds/vendor/lucide-react-0.577.0.min.js` | lucide-react | 0.577.0 | ISC | `LICENSE-lucide-react` |
| `engine/assistant/artifacts/kinds/vendor/recharts-3.10.1.js` | Recharts (bundles decimal.js-light, use-sync-external-store) | 3.10.1 | MIT | `LICENSE-recharts`, `NOTICE-recharts-bundled.txt` |
| `engine/assistant/artifacts/kinds/vendor/lodash-4.18.1.min.js` | lodash | 4.18.1 | MIT | `LICENSE-lodash` |
| `engine/assistant/artifacts/kinds/vendor/papaparse-5.7.0.min.js` | Papa Parse | 5.7.0 | MIT | `LICENSE-papaparse` |
| `engine/assistant/artifacts/kinds/vendor/xlsx-0.20.3.full.min.js` | SheetJS Community Edition | 0.20.3 | Apache-2.0 | `LICENSE-xlsx` |
| `engine/assistant/artifacts/kinds/vendor/d3-7.9.0.min.js` | D3 | 7.9.0 | ISC | `LICENSE-d3` |
| `engine/assistant/artifacts/kinds/vendor/mathjs-15.2.0.js` | math.js (bundles decimal.js and others) | 15.2.0 | Apache-2.0 | `LICENSE-mathjs`, `NOTICE-mathjs-bundled.txt` |
| `engine/assistant/artifacts/kinds/vendor/marked-12.0.2.min.js`, `purify-3.1.6.min.js` (the notebook kind) | marked, DOMPurify | 12.0.2, 3.1.6 | MIT; Apache-2.0 OR MPL-2.0 (used under Apache-2.0) | `LICENSE-marked`, `LICENSE-dompurify` |
| `engine/assistant/artifacts/kinds/vendor/katex-0.16.11.min.js`, `katex-0.16.11/` (CSS, fonts; the notebook kind) | KaTeX, KaTeX fonts | 0.16.11 | MIT; fonts SIL Open Font License 1.1 | `LICENSE-katex`, `katex-0.16.11/fonts/OFL.txt` |
| `engine/assistant/artifacts/kinds/vendor/codemirror-6.44.2.min.js` (the notebook kind's cell editor, built by `scripts/dev/vendor_codemirror/build.sh`) | CodeMirror 6 (bundles @codemirror/state, view, commands, language, autocomplete, search, lang-python, legacy-modes, streamparser, @lezer/common, highlight, lr, python, @marijn/find-cluster-break, crelt, style-mod, w3c-keyname) | view 6.44.2 | MIT | `LICENSE-codemirror`, `NOTICE-codemirror-bundled.txt` |
| `engine/assistant/artifacts/kinds/vendor/three-0.187.0.min.js`, `three-orbit-controls-0.187.0.min.js` (bundled by `scripts/dev/vendor_react_libs/build.py`) | three.js (and its OrbitControls) | 0.187.0 | MIT | `LICENSE-three` |
| `engine/assistant/artifacts/kinds/vendor/chart-4.6.2.umd.min.js` | Chart.js (bundles @kurkle/color 0.6.6, MIT) | 4.6.2 | MIT | `LICENSE-chart.js` |
| `engine/assistant/artifacts/kinds/vendor/framer-motion-14.14.0.min.js` | framer-motion (bundles motion-dom, motion-utils, MIT) | 14.14.0 | MIT | `LICENSE-framer-motion` |
| `engine/assistant/artifacts/kinds/vendor/clsx-2.1.1.min.js`, `tailwind-merge-3.7.3.min.js` | clsx, tailwind-merge | 2.1.1, 3.7.3 | MIT | `LICENSE-clsx`, `LICENSE-tailwind-merge` |
| `engine/assistant/artifacts/kinds/vendor/class-variance-authority-0.7.1.min.js` | class-variance-authority | 0.7.1 | Apache-2.0 | `LICENSE-class-variance-authority` |
| `engine/assistant/artifacts/kinds/vendor/date-fns-4.4.0.min.js` | date-fns | 4.4.0 | MIT | `LICENSE-date-fns` |
| `engine/assistant/artifacts/kinds/vendor/react-day-picker-10.0.2.min.js`, `react-day-picker-10.0.2.css` | React DayPicker (bundles @date-fns/tz 1.5.0 and date-fns' en-US locale, MIT) | 10.0.2 | MIT | `LICENSE-react-day-picker`, `NOTICE-react-day-picker-bundled.txt` |
| `engine/assistant/artifacts/kinds/vendor/sonner-2.0.8.min.js` | Sonner | 2.0.8 | MIT | `LICENSE-sonner` |
| `engine/assistant/artifacts/kinds/vendor/embla-carousel-react-8.6.0.umd.js` | Embla Carousel React (bundles embla-carousel, embla-carousel-reactive-utils) | 8.6.0 | MIT | `LICENSE-embla-carousel-react` |
| `engine/assistant/artifacts/kinds/vendor/cmdk-1.1.1.min.js` | cmdk (bundles 16 @radix-ui packages, aria-hidden, react-remove-scroll, react-remove-scroll-bar, react-style-singleton, use-callback-ref, use-sidecar, detect-node-es, get-nonce: MIT; tslib: 0BSD) | 1.1.1 | MIT | `LICENSE-cmdk`, `NOTICE-cmdk-bundled.txt` |
| `engine/assistant/artifacts/kinds/vendor/react-hook-form-7.92.0.umd.js` | React Hook Form | 7.92.0 | MIT | `LICENSE-react-hook-form` |
| `engine/assistant/artifacts/kinds/vendor/vaul-1.1.2.min.js` | Vaul (bundles the same Radix and helper packages as cmdk: MIT; tslib: 0BSD) | 1.1.2 | MIT | `LICENSE-vaul`, `NOTICE-vaul-bundled.txt` |
| `engine/assistant/artifacts/kinds/vendor/input-otp-1.5.0.min.js` | input-otp | 1.5.0 | MIT | `LICENSE-input-otp` |
| `engine/assistant/artifacts/kinds/vendor/react-resizable-panels-4.27.0.min.js` | React Resizable Panels | 4.27.0 | MIT | `LICENSE-react-resizable-panels` |
| `engine/security/guards/vendor/face_detection_yunet_2023mar.onnx` (the likeness guard's face detector, 232,589 bytes, SHA-256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`, unchanged from OpenCV Zoo `models/face_detection_yunet/`) | YuNet (OpenCV Zoo) | 2023mar | MIT, Copyright (c) 2020 Shiqi Yu | `engine/security/guards/vendor/LICENSE-yunet` |
| `engine/sandbox/helpers/triposr/model.py` (the minimal model code, rewritten from `tsr/`: the same module names so the published checkpoint loads; OmegaConf, rendering, rembg, torchmcubes and texture baking left out) | TripoSR (Tripo AI & Stability AI, github.com/VAST-AI-Research/TripoSR) | commit 107cefd (2026-06-04) | MIT | `engine/sandbox/helpers/triposr/LICENSE` |

The artifacts folder documents its sources and checksums in `engine/assistant/artifacts/kinds/vendor/VENDOR.md`, the
interface's in `interface/vendor/VENDOR.md`. Build tool only, not in the repository and not shipped: the files marked
`.min.js` that `scripts/dev/vendor_react_libs/build.py` bundles are minified by esbuild 0.28.2 (MIT, Copyright (c) 2020
Evan Wallace), whose binary the build reads from the npm package `@esbuild/linux-x64` into a cache folder outside the
tree; CarlEgid never runs it. Test fixtures: `tests/fixtures/open_meteo_*.json` hold Open-Meteo API
answers (CC BY 4.0, weather data by Open-Meteo.com, place names by GeoNames, CC BY 4.0); the other fixtures were made
for this project. CarlEgid's logos and icons (`interface/assets/carlegid*`, the extension icons) are the project's own.

## 2. Python packages

Not in the repository: the installers (`scripts/install/`) install them from PyPI and conda-forge into the user's
environments, at the versions of `requirements/*.lock.txt`. Their licenses as recorded in their metadata:

### Engine (`requirements/engine.txt`, environment `chatbot_llm`)

| Package | License | Package | License |
|---|---|---|---|
| fastapi | MIT | starlette | BSD-3-Clause |
| uvicorn | BSD-3-Clause | pydantic, pydantic-core | MIT |
| httpx | BSD-3-Clause | websockets | BSD-3-Clause |
| PyYAML | MIT | Jinja2 | BSD-3-Clause |
| numpy | BSD-3-Clause (and bundled permissive parts) | pillow | MIT-CMU |
| ddgs | MIT | jedi | MIT |
| tree-sitter-language-pack | MIT (grammars under their own, mostly MIT / Apache-2.0) | pytest | MIT |
| mcp | MIT | jsonschema | MIT |
| packaging | Apache-2.0 OR BSD-2-Clause | pypdf | BSD-3-Clause |
| python-docx, python-pptx, openpyxl | MIT | faster-whisper | MIT |
| ctranslate2 (via faster-whisper) | MIT | av (PyAV) | BSD-3-Clause; **the wheel bundles FFmpeg (LGPL-3.0+) and libx264 / libx265 (GPL-2.0+)** |
| **piper-tts** | **GPL-3.0-or-later** (links espeak-ng, GPL-3.0+) | vosk | Apache-2.0 |
| **caldav** | GPL-3.0-or-later OR Apache-2.0 (used under Apache-2.0) | icalendar | BSD-2-Clause |
| mss | MIT | segno | BSD-3-Clause |
| cryptography | Apache-2.0 OR BSD-3-Clause | PyJWT | MIT |
| pywebpush, py-vapid | MPL-2.0 | onnxruntime | MIT |

Transitive packages with a license other than MIT / BSD / Apache / ISC / PSF: **icalendar-searcher** (AGPL-3.0-or-later,
required by caldav 3.x), **recurring-ical-events** and **x-wr-timezone** (LGPL-3.0-or-later, via caldav), certifi and
tqdm (MPL-2.0). Every other transitive package of the engine lock is MIT, BSD-2/3-Clause, Apache-2.0, ISC or PSF-2.0.

### Agent's scripts (`requirements/agent.txt`, environment `chatbot_agent`)

| Package | License | Package | License |
|---|---|---|---|
| numpy, pandas, scipy | BSD-3-Clause | matplotlib | Matplotlib license (PSF-based; bundles DejaVu and STIX fonts) |
| requests | Apache-2.0 | reportlab | BSD (bundles fonts under their own licenses) |
| rembg | MIT | rapidocr-onnxruntime | Apache-2.0 |
| opencv-python(-headless) (via rapidocr / rembg) | Apache-2.0; **wheels bundle FFmpeg and Qt (LGPL)** | **py7zr** | **LGPL-2.1-or-later** (with its helpers inflate64, pybcj, pyppmd, multivolumefile) |
| rarfile | ISC (calls an external unrar / 7z) | zstandard | BSD-3-Clause |
| biopython | Biopython License Agreement OR BSD-3-Clause | pysam | MIT |
| anndata | BSD-3-Clause | h5py | BSD-3-Clause |
| **pyreadr** | **AGPL-3.0-or-later** | shapely (transitive) | BSD-3-Clause; bundles GEOS (LGPL-2.1) |

### Optional environments (`requirements/optional.txt`)

chatterbox-tts (MIT; its outputs carry an audio watermark), torch (BSD-3-Clause), transformers (Apache-2.0),
opentelemetry-sdk (Apache-2.0). In the voice environment, transitive: pykakasi (GPL-3.0-or-later), soxr
(LGPL-2.1-or-later), the NVIDIA CUDA wheels (NVIDIA's proprietary license).

Audio separation environment (`audio.separation_python`, by default `carlegid_media`, a venv over the agent's
environment; the separate_audio tool and the music agent's stems / karaoke): python-audio-separator (MIT), which
contains Demucs's code (MIT, Meta) and the UVR / BS-RoFormer inference code (MIT); librosa (ISC), soundfile
(BSD-3-Clause), audioread (MIT), torch (BSD-3-Clause). CarlEgid only runs it, in the task sandbox with the network
off; the model weights are in section 4. Development only (`requirements/dev.txt`):
ruff (MIT), import-linter (BSD-2-Clause).

The media environment `carlegid_media` (`requirements/media.txt`, over the agent's environment): transformers
(Apache-2.0), docling-core (MIT) with doclang (Apache-2.0), librosa (ISC), soundfile (BSD-3-Clause), audio-separator (MIT);
TripoSR's helper also uses scikit-image (BSD-3-Clause), PyYAML (MIT), numpy and Pillow from the agent's environment.

### Rust crates of the desktop helper (`native/carlegid_deskd/Cargo.lock`)

Not in the repository: `cargo` fetches them from crates.io when the user builds the optional desktop helper
(`python scripts/install/build_deskd.py`, docs/DESKD.md), at the versions of the committed `Cargo.lock`, and links them
into the binary in the user's own folder. x11rb and x11rb-protocol 0.14.0 (MIT OR Apache-2.0), rustix 1.1.6 and
linux-raw-sys 0.12.1 (Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT), bitflags 2.13.2 (MIT OR Apache-2.0),
gethostname 1.1.0 (Apache-2.0). No C library is linked besides the system's libc and libgcc_s.

### Rust crates of the native ports (`native/carlegid_native/Cargo.lock`)

These crates are not in the repository. `cargo` fetches them from crates.io when the user builds the optional
native ports (`python scripts/install/build_native.py`, docs/NATIVE.md), at the versions of the committed
`Cargo.lock`, and links them into the library in the user's own folder:

- pyo3, pyo3-ffi, pyo3-macros, pyo3-macros-backend and pyo3-build-config 0.30.1 (MIT OR Apache-2.0)
- heck 0.5.0, libc 0.2.192, once_cell 1.21.4, proc-macro2 1.0.107, quote 1.0.47 and syn 3.0.10 (MIT OR Apache-2.0)
- portable-atomic 1.15.0 (Apache-2.0 OR MIT)
- target-lexicon 0.13.6 (Apache-2.0 WITH LLVM-exception)
- unicode-ident 1.0.27 ((MIT OR Apache-2.0) AND Unicode-3.0)

Some of them only run at build time: the macro crates (pyo3-macros, pyo3-macros-backend, heck, proc-macro2, quote,
syn, unicode-ident), pyo3-build-config and target-lexicon. pyo3, pyo3-ffi, libc and once_cell are linked into the
library. portable-atomic is only built on targets without native 64-bit atomics (not on x86-64 Linux). The library
links the Python stable ABI and the system's libc.

## 3. External programs and services

CarlEgid calls these programs or services when they are installed or configured; it never ships them.

| Program / service | License or terms | Used for |
|---|---|---|
| Ollama | MIT | the default local model server |
| llama.cpp (llama-server, llama-quantize) | MIT | optional model server, GGUF export |
| ComfyUI | GPL-3.0 | image, video and music generation, over its HTTP API only (no ComfyUI code in this repository) |
| ripgrep | MIT OR Unlicense | code search |
| bubblewrap | LGPL-2.0-or-later | the sandbox of the agent's commands |
| Podman / Docker Engine | Apache-2.0 (Docker Desktop: proprietary terms) | optional container sandbox |
| git | GPL-2.0-only | version control tools |
| pandoc | GPL-2.0-or-later | document conversion |
| FFmpeg | LGPL-2.1+ or GPL-2+ depending on the build | audio / video |
| Node.js | MIT | JavaScript projects of the coding agent |
| FluidSynth / LilyPond / DjVuLibre / readpst (libpst) | LGPL-2.1+ / GPL-3.0+ / GPL-2.0+ / GPL-2.0+ | MIDI, notation, DjVu, Outlook archives |
| Graphviz | EPL | diagrams |
| Blender | GPL | 3D scripts the user runs |
| LibreOffice / wkhtmltopdf / TeX Live (LuaLaTeX) | MPL-2.0 / LGPL-3.0 / mixed free licenses | PDF export |
| Chrome / Chromium; Playwright browsers | proprietary / BSD-3-Clause and others | PDF printing, browser tool, pictures and videos of AppliCE |
| Pyodide 314.0.8 (CPython for WebAssembly, with numpy, pandas, matplotlib, micropip) | MPL-2.0 (Pyodide); PSF-2.0 (CPython); BSD-3-Clause (numpy, pandas); matplotlib license (PSF-based); MPL-2.0 (micropip) | the Run button of the code in the Showcase, in the browser; downloaded once on request by `scripts/install/fetch_pyodide.py` into `data/pyodide/`, never committed |
| unrar | RARLAB freeware license | RAR archives |
| DuckDuckGo and other search engines (via ddgs) | their terms of service | web search |
| Hugging Face Hub | its terms of service; each repository its own license | model and dataset search and downloads, on request |
| Open-Meteo, ipwho.is, ipinfo.io | their terms of service | weather; location lookup at start (`location.lookup`, can be off) |
| GitHub | its terms of service | update check of Settings > Updates |
| Anthropic, OpenRouter, any OpenAI-compatible endpoint | their terms of service | optional remote models, off by default |

## 4. Model families

No model weight is in this repository and CarlEgid downloads none by itself: the user pulls each model (Ollama, the
Model Hub with a confirmation per file, ComfyUI), and by doing so accepts that model's license. Defaults of
`config/settings.yaml` and their published licenses:

| Model | Role | License (check the model card of the exact checkpoint) |
|---|---|---|
| Qwen3.5 (4B, 9B), Qwen3-VL 8B, Qwen3 / Qwen3-Coder | chat, vision, coding (defaults) | Apache-2.0 |
| bge-m3 | document embeddings (default) | MIT |
| Z-Image Turbo (+ Qwen3 4B text encoder, FLUX.1 VAE) | images (default) | Apache-2.0 |
| Wan 2.2 TI2V 5B (+ umT5-XXL) | video (default) | Apache-2.0 |
| ACE-Step v1 3.5B | music (default) | Apache-2.0 |
| Whisper via faster-whisper | speech to text (default) | MIT |
| NVIDIA Parakeet-TDT-0.6B-v3 | speech to text (optional, `speech.stt_parakeet`) | CC-BY-4.0 (attribution below) |
| Piper voices | text to speech (default) | per voice (e.g. it_IT-paola: CC0; it_IT-riccardo: M-AILABS terms) |
| Kokoro-82M | text to speech | Apache-2.0 |
| Granite-Docling v2 500M (IBM) | hard documents: tables, formulas, scans (optional, off by default) | Apache-2.0 |
| Vosk small Italian | wake word (default) | Apache-2.0 |
| Chatterbox | custom voices (optional) | MIT (outputs watermarked) |
| Real-ESRGAN x4plus | image upscaling | BSD-3-Clause |
| htdemucs (Demucs v4, `955717e8-8726e21a.th`) | audio separation into 4 stems | **unclear**: the code is MIT, but the weights were trained with MUSDB18, which its maintainer describes as research-only data (the 6-stem model is likely CC BY-NC) |
| BS-RoFormer vocals (UVR checkpoint `model_bs_roformer_ep_317_sdr_12.9755`) | vocals / instrumental separation | **unclear**: no license is published for the checkpoint |
| U²-Net (rembg), RapidOCR models | background removal, OCR | Apache-2.0 |
| YuNet face detector (OpenCV Zoo, `face_detection_yunet_2023mar.onnx`) | the likeness guard's face check before a photograph becomes a 3D model ([3D objects](manual/3d-objects.md)); **shipped in the repository** (section 1, owner 2026-12-19), the models folder's copy only a fallback, never downloaded | MIT |
| TripoSR (Stability AI and Tripo AI, `model.ckpt` + `config.yaml`; DINO ViT-B/16's `config.json` / `preprocessor_config.json` of facebook/dino-vitb16, Apache-2.0, whose weights are inside `model.ckpt`) | one photograph becomes a 3D mesh (optional, `model3d.photo_to_3d`, off; [3D objects](manual/3d-objects.md)); read from `<models folder>/TripoSR`, never downloaded | MIT |

Attribution required by CC-BY-4.0: "Parakeet-TDT-0.6B-v3 by NVIDIA, licensed under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/)". CarlEgid does not ship or change the weights; it reads the user's
local copy (the Hugging Face transformers port of the checkpoint) and only computes its own input features
(engine/sandbox/helpers/parakeet_stt.py).

Models that are only named as options or presets carry restrictions of their own and are the user's choice:
Gemma / EmbeddingGemma (Gemma Terms of Use), Llama 3.x (Llama Community License and acceptable-use policy), SDXL
(CreativeML Open RAIL++-M), FLUX variants (some non-commercial), LTX-Video (LTXV Open Weights license), ACE-Step 1.5
(check the card: one component is reported under the Qwen Research License), gpt-oss and Devstral (Apache-2.0).

The two separation models above are on by the owner's decision (2026-12-08) with a visible warning: the
separate_audio tool's description and the first result of each account, the Media studio's Separate action, the
music agent and `config/settings.yaml` say that the separated tracks are for personal, non-commercial use.

## 5. Copyleft items and what they mean

CarlEgid's own files are MIT. Importing a library at run time does not change the license of the files that import it,
and MIT code can be combined with GPL, AGPL, LGPL and MPL code. What changes is the duty of whoever **distributes** a
bundle that contains those libraries (a Docker image, an installer with the environments inside, a packaged app):

| Item | Where it comes from | What a distributor of a bundle must do |
|---|---|---|
| piper-tts + espeak-ng (GPL-3.0+) | `requirements/engine.txt` | convey that part under GPL-3.0 with its source (or a written offer); under the FSF's reading the combined program in the bundle must be conveyable under GPL-3.0, which MIT allows |
| icalendar-searcher (AGPL-3.0+) via caldav, pyreadr (AGPL-3.0+) | engine lock, `requirements/agent.txt` | the same, plus the AGPL network clause if that code is modified and offered over a network |
| PyAV wheels (FFmpeg LGPL, x264 / x265 GPL-2.0+), OpenCV wheels (FFmpeg, Qt: LGPL) | engine and agent locks | ship the license texts and source offers; keep the LGPL libraries replaceable (they are shared libraries) |
| py7zr and helpers, recurring-ical-events, x-wr-timezone, GEOS, soxr (LGPL) | locks | license texts; libraries replaceable |
| certifi, tqdm, pywebpush, py-vapid (MPL-2.0) | locks | file-level: only modified MPL files must be offered in source |
| pykakasi (GPL-3.0+), NVIDIA CUDA wheels (proprietary) | optional voice environment | GPL duties / NVIDIA's redistribution terms |

None of this applies while each user installs the packages from PyPI on their own machine (the way the installers of
this repository work): nothing is distributed by the project. The Docker files under `scripts/install/docker/` build
the image locally; publishing such an image would make the publisher a distributor with the duties above.

**Rule of this project: no bundle is distributed.** No Docker image, offline installer or packed environment of
CarlEgid may be published, because piper-tts (GPL-3.0+) and icalendar-searcher (AGPL-3.0+, via caldav) would bring
their copyleft duties with it. CarlEgid is distributed as source (MIT); the dependencies are installed from PyPI by
the user. The sub-packages (the VS Code extension, the Python client and its alias, the browser extension, the
JetBrains plugin) each carry the same MIT `LICENSE`.

## 6. Trademarks

Names such as Ollama, ComfyUI, Hugging Face, Qwen, Llama, Gemma, FLUX, Stable Diffusion, Whisper, Piper, Kokoro,
ACE-Step, Wan, Chatterbox, Claude, Claude Code, Anthropic, OpenAI, Codex, GitHub, Visual Studio Code, JetBrains,
Docker, Podman, NVIDIA, CUDA, Python, PyTorch, Model Context Protocol, Telegram, Discord, Matrix, Signal, Google,
Microsoft, Outlook, Gmail, Home Assistant, n8n and the other product names in these pages are trademarks of their
respective owners. They are used only to say what CarlEgid works with. CarlEgid is not affiliated with, sponsored by or
endorsed by any of them.
