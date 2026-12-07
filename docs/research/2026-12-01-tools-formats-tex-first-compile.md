# TeX sandbox: fonts on a chat's first compile (2026-12-01, T20 in part)

LuaLaTeX runs in the task sandbox, where HOME is hidden. luaotfload's font cache therefore lives in the chat's working
folder, in `.texmf-var`, so each new chat builds it on its first PDF. This note records that first compile.

## Method

- **Programs:** lualatex (TeX Live), bwrap and pandoc. pandoc comes from the agent's conda environment, because
  `create_document` looks for it next to `agent.python_executable`.
- **Machine:** the machine was busy during every run. The load average was about 40, from other jobs.
- **Tests:** `tests/unit/tools/files/test_fl_latex_sandbox.py` run with the engine Python. All 9 tests run; none are
  skipped. The 8 existing tests include the fontspec compile, TeX Gyre Pagella + DejaVu Sans, which asserts that
  `.texmf-var` is created in the workspace.
- **New test:** `test_markdown_to_pdf_with_a_system_font_first_compile_in_an_empty_workspace`:
  - `create_document` Markdown -> PDF in a fresh chat;
  - the body font is Liberation Serif, a fontconfig system font from `/usr/share/fonts`, not a TeX Live font;
  - it asserts that `.texmf-var` does not exist before the compile and is filled after it;
  - it asserts a PDF over 1 KB, and that pdffonts sees LiberationSerif embedded;
  - it then times a second compile in the same chat.
  - it is marked `slow` (about 20 s, with timing bounds): the default run skips it; run it with `--run-slow`.

## Numbers

| Run | First compile (cache built) | Second compile (warm cache) |
|---|---|---|
| sandboxed `create_document`, run 1 | 19.9 s | 11.4 s |
| sandboxed `create_document`, run 2 | 18.7 s | 13.9 s |
| sandboxed `create_document`, run 3 | 22.4 s | 12.4 s |
| plain pandoc, no sandbox, fresh TEXMFVAR | 14.8 s | 8.6 s (third run: 8.7 s) |

- The cache is 13 MB after the first compile.
- One warm lualatex pass takes 3.5 s. pandoc runs lualatex more than once.

## What this means

- A new chat's first PDF costs about 6-9 s more than the next ones, because of luaotfload's font database. The
  sandbox adds about 3-4 s on each run.
- The test's bound is a first compile under 120 s (`FIRST_COMPILE_BUDGET_S`), and a second compile no slower than
  the first + 5 s. A cache that stops working, or grows into a minutes-long rebuild, becomes visible.
- **Possible next step, not done:** seed each chat's `.texmf-var` from a shared, read-only cache. This would save
  the 6-9 s once per chat. It is a behaviour change that needs its own measurement, and it would ship behind a
  setting.

## Found on the way (not changed)

`create_document`'s `heading_font` reaches the PDF only as pandoc's `sansfont`. The default LaTeX template sets the
headings in the bold main font, so in the PDF the headings do not use `heading_font`. pdffonts shows only the body
family and the math font. The docx path applies the heading font through the styler.

## Still blocked (T20, the ComfyUI half)

- video extend, soundtrack and crash resume need the shared ComfyUI;
- Wan2.2 video runs take far more than 10 minutes;
- testing crash resume means killing a ComfyUI that this session did not start.

All of this is left for a long run approved by the owner.
