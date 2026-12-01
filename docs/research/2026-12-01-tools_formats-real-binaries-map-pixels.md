# Real readpst / ebook-convert, active content, map point positions (2026-12-01)

Two "to verify" items of the formats tools: real-program tests for the Outlook and e-book readers (F104) and the
position of what the map preview draws (F097). No GPU, no network, no live CarlEgid: everything ran in pytest's
temporary folders.

## Programs on this computer
- readpst 0.6.76 (`/usr/bin/readpst`, pst-utils), Calibre 9.2.1 (`/usr/bin/ebook-convert`), bubblewrap present, so
  `run_program` runs both in the task sandbox (no network, writes only in its work folder).
- No `.pst` / `.ost` file exists on the disk (`locate`), and none may be downloaded: a real mailbox read is still
  open. It needs a sample from the owner; the test of the success path still uses the stand-in program.

## F104: what was checked, and how
1. **readpst on damaged files** (`test_real_readpst_refuses_damaged_files_inside_its_work_folder`). Three files:
   4 KB of pseudo-random bytes, a truncated header (`!BDN` + 6 bytes) and a 512-byte header with the Unicode index
   type but no index. Real readpst, through `mbox.read_pst` and the `mail_archive` tool:
   - readpst answers `Error opening File` (first two) and `Could not get root record` (third), exit 1, in
     0.8-1.5 s each (sandbox start included);
   - before, the message was `readpst failed (exit 1): Error opening File`. Now `read_pst` says what it means:
     `garbage.pst is not a readable Outlook data file (damaged, truncated or another format): readpst failed (exit
     1): Error opening File` (the tool prefixes `file not read:`). A time-out or a program that cannot start keeps
     its own message;
   - the `-o` folder is `<work>/out`, `<work>` is inside the test's temporary folder (`tempfile.tempdir` pointed
     there), readpst wrote no file, the source is byte-identical afterwards, every work folder is removed, and
     nothing new appears beside the samples.
2. **EPUB with active content through the real Calibre**
   (`test_real_calibre_converts_active_epub_inside_the_work_folder`). The EPUB has an inline `<script>`, an
   external `run.js`, a `<body onload>`, a `javascript:` link and a remote image. Each script would replace the
   page text with a marker built at run time (`['SCRIPT', 'RAN'].join('_')`), so the marker can only appear if
   something executed it. The writers' converter (`engine/domains/arts/writing/convert.py`) turns it into MOBI
   (3.0 s) and TXT (1.5 s); the MOBI is read back by the pure MOBI reader, the TXT as text. Both hold the headings
   and paragraphs, and no marker, script source, `javascript:`, `onload` or remote URL. Every `run_program` work
   folder lies inside the test folder, every file it wrote lies inside it, it is removed afterwards, and the two
   outputs are the only new files. `~/.config/calibre` and `~/.cache/calibre` were not modified by the manual runs
   (HOME is the work folder's `home/` and the real one is hidden by the sandbox).
3. **Readers never start anything** (`test_epub_active_content_is_read_as_text_never_run`,
   `test_html_mail_active_content_is_read_as_text_never_run`). `tests/support/no_launch.py` makes every way of
   starting a program or a browser (subprocess.Popen, os.system / popen / spawn* / exec* / fork, webbrowser.*) fail
   and records the attempt; the suite's network guard already refuses connections. The EPUB loader and an mbox
   whose only body is HTML (script with `fetch`, `onload`, `javascript:` link and iframe, remote image) are read:
   the text is there, none of the active content is, and no attempt is recorded. Read paths covered: the archive
   reader, the `message` description and the knowledge index.

Mutation checks: making `html_text` keep `<script>` content makes both reader tests fail; the guard records
`subprocess.run`, `webbrowser.open` and `os.system` when called. (The Calibre test still passes with that mutation:
Calibre's own MOBI / TXT outputs drop the scripts.)

## F097: point positions on the map preview
`test_map_preview_draws_points_and_line_ends_at_their_coordinates`: three points (two of them the corners of the
bounding box) and a three-vertex line near 45.4 N 9.2 E, drawn 600 px wide. The test writes the documented
projection out on its own (6% padding, x = longitude x cos(mid latitude), 46 px margins, 20 px title band, height
from the aspect kept between 0.35 and 1.3 of the width, centred) and checks, on pixel centres of the final PNG:
- a marker-coloured pixel within 1 px of every expected point, and no marker colour farther than 5.5 px (the dot
  radius) from them;
- line-coloured pixels within 2 px of both end vertices, and none farther than 2.5 px from the polyline;
- west is left of east, north above south, and the horizontal / vertical ratio is 0.2 cos(45.45 deg) / 0.1.

Mutation checks (each made the test fail, render.py restored): no cos(latitude) correction; the y axis flipped;
padding 3% instead of 6%; the drawing moved down by 1 final pixel.

## Time
Five new tests (86 -> 91 in the three touched files). Their own time, measured alone: Calibre test 4.9 s (two
conversions), readpst test 1.1 s (three sandbox starts; plus 2.8 s of the shared `services` fixture), map test 0.4 s
(numpy pixel masks), the two reader tests 0.02 s each. The whole three files took 33.5 s before and 49 s after on a
machine at load average 85 (other agents running), so that difference is mostly the load. The program tests skip
when readpst or Calibre is missing.
