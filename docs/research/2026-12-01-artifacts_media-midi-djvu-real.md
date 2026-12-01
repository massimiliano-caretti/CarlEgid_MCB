# T42: MIDI through the real FluidSynth, DjVu through the real djvutxt (2026-12-01)

TODO item T42 (TODO.md line 4146). Until now the DjVu reader was covered only by a fake `djvutxt` script, and the
only real FluidSynth test rendered four piano notes. The programs are all installed now, in the `carlegid_tools`
conda environment that `engine/core/platform/program_paths.py` already searches: FluidSynth 2.6.1, DjVuLibre 3.5.28
(djvutxt, cjb2, c44, djvused, djvm), and MuseScore_General.sf3 in `~/.local/share/soundfonts`.

New test: `tests/integration/test_realfile_midi_djvu.py`. Each test skips, with the reason, when its programs are
missing. It turns the program search back on for itself, because the suite turns it off.

## 1. MIDI: create_midi and the "Play" path with FluidSynth + MuseScore General

The score has a drum track and 3 instruments: piano chords (Am F C G), finger bass, flute melody, and a drum
pattern of kick, snare and eighth-note hi-hat. It is 4 bars at 112 bpm, so 8.57 s.

Method:
- `create_midi` runs as the chat runs it, so FluidSynth runs inside the task sandbox with the network off. The test
  checks the tool's note ("WAV rendered by fluidsynth with the SoundFont MuseScore_General.sf3").
- Each track is rendered alone: the same .mid with only the tempo track and that track, through
  `render_with_fluidsynth` with no sandbox, used here as a measuring tool. The 4 renders run in parallel, because
  loading the 40 MB .sf3 takes about 3.8 s per FluidSynth start.
- The "Play" path is `GET /api/files/{id}/midi.wav`, the web player's route. The test uploads the .mid through
  the API and asks for the WAV twice. The second answer comes from the cache.

Results, at the default `midi.sample_rate` of 22050 Hz:

| what | measured | test threshold |
|---|---|---|
| channels | 2 (FluidSynth is stereo; the built-in synthesizer is mono) | 2 |
| length | 11.49 s = 8.57 s of score + 2.9 s of release tail | score .. score + 4 s |
| mix RMS / peak | -23.7 dBFS / 0.47 (never clips) | > -40 dBFS / < full scale |
| piano alone | -37.0 dBFS | each track -45 .. -15 dBFS |
| bass alone | -27.0 dBFS | |
| flute alone | -27.9 dBFS | |
| drums alone | -32.0 dBFS | |
| loudest minus quietest track | 10.0 dB | <= 15 dB |
| drums: onset contrast (30 ms after each eighth-note hit vs the 30 ms before) | 33.1 dB | > 15 dB |
| drums: share of energy above 5 kHz | 0.084 | > 0.01 |
| pitched tracks: onset contrast / share above 5 kHz | -0.4 .. 1.5 dB / 2e-7 .. 6e-5 | < 10 dB / < 0.001 |
| mix minus the sum of the 4 tracks alone | -47.6 dB | < -30 dB |
| "Play" WAV vs the create_midi WAV of the same score | identical PCM | stereo, length, level, drums present |

What the numbers mean:
- **Drums on channel 10.** The test checked that the two drum measures can tell a real drum kit from a mistake.
  It rendered the same drum notes on channel 1, where FluidSynth plays them as pitched piano notes. That version
  measured 4.9 dB of onset contrast and 5.6e-7 of energy above 5 kHz (at 44.1 kHz), against 33.8 dB and 0.073 for
  the real drum kit. So a drum track sent to the wrong channel fails the test.
- **Linearity.** FluidSynth is deterministic: two renders of the same file were bit-identical. It is also linear:
  the full mix equals the sum of the tracks rendered alone, with a residual of -48 to -53 dB. So every channel,
  drums included, is in the mix at the level measured alone.
- **Levels.** The piano is 10 dB quieter than the bass in this score. The piano was written at velocity 80 and the
  bass at 95, and the chords are held notes. This is a choice of the score, not a fault of the renderer. The
  owner's listen below confirms whether the balance sounds right.
- **Time.** About 10 s for the create_midi test (1 render in the sandbox, plus 4 renders in parallel), and about
  12 s for the "Play" test (start of the app plus 1 render).

Not changed: `-o synth.dynamic-sample-loading=1` was tried to make the .sf3 load faster. It gave the same PCM,
but took 5.9 s instead of 3.8 s (with 130 MB of memory instead of 240 MB), so the command stays as it is.

## 2. DjVu through djvutxt, and a bug it found

The test builds a bundled DjVu of 4 pages with the real DjVuLibre:
- page 1: bitonal, made with cjb2, with a text layer;
- page 2: bitonal, with no text layer (like an image plate);
- page 3: colour, made with c44, with a text layer;
- page 4: bitonal, with no text layer.

The text layers are set with `djvused ... set-txt`, and `djvm -c` bundles the pages.

**Bug found.** The plain output of `djvutxt` puts a form feed between pages, but it writes nothing at all for a
page that has no text layer. With DjVuLibre 3.5.28, the 4 pages above came out as only two texts. So the loader:
- labelled page 3's text as "page 2";
- moved the text of every page after a page without text to the wrong page number;
- never listed any page as having no text.

Scanned books often have blank pages and image plates, so this happened in real books, in the knowledge index and
in the citations.

**Fix** (`engine/formats/common/programs.py`):
- `djvu_pages` now runs `djvutxt -detail=page`. This writes one S-expression per page, and `()` for a page with no
  text.
- `djvu_page_texts` parses these expressions. It understands the string escapes, including the octal bytes that
  `djvutxt -escape` writes. If the output is not in this form, the code falls back to splitting the plain text at
  the form feeds.
- The loader (`engine/knowledge/loaders/ebooks.py`) now gets exactly one string per page.

Result: `extractor == "djvutxt"`, sections "page 1" and "page 3" with their exact text, and `pages_without_text == [2, 4]`.

Follow-up found in review: a DjVu without any text layer (a common scanned book) now lists all its pages as pages
without text, and the knowledge index used to hand such a file whole to the OCR engine, which cannot open a .djvu
(Tesseract fails; the vision model would get the raw file as an "image"). `engine/knowledge/ocr.py` now reads page
lists only of PDFs and comics (`renders_pages`) and reads only image files whole, and `index_build._load` skips OCR
for the other formats (DjVu, XPS). Such a file is reported "no text found (djvutxt)", as before. Rendering DjVu
pages for OCR (`ddjvu`) would be a separate feature.

Two more checks:
- The real program's output with UTF-8, quotes, backslashes, brackets and tabs was parsed the same way, with and
  without `-escape`.
- The unit test's fake djvutxt (`tests/unit/knowledge/loaders/test_docformats_ebooks.py`) now writes the
  `-detail=page` form, with a page without text in the middle. A new unit test covers the parser's edge cases.

## 3. For the owner's guided page (item 55): a 2-minute listen

The WAVs are made by the test, at CarlEgid's default 22050 Hz:

```
CARLEGID_T42_LISTEN_DIR=<folder> ~/miniforge3/envs/chatbot_llm/bin/python -m pytest -q tests/integration/test_realfile_midi_djvu.py
```

- `groove.wav`: the create_midi rendering, all 4 tracks.
- `groove_play.wav`: the "Play" rendering, the same audio as the web player plays it.
- `groove_piano.wav`, `groove_bass.wav`, `groove_lead.wav`, `groove_drums.wav`: each track alone, for comparison.
- `groove.mid`: the MIDI file itself.

Steps for the guided page:
- [ ] Play `groove.wav`. You hear a piano, an electric bass, a flute and a drum kit, in A minor at 112 bpm, for
  about 9 s plus a short fade.
- [ ] Drums: a kick on beats 1 and 3, a snare on 2 and 4, a closed hi-hat on every eighth note. They sound like
  real drums, not like piano notes.
- [ ] Instruments: each one sounds like its name. Play `groove_piano.wav`, `groove_bass.wav`, `groove_lead.wav`
  and `groove_drums.wav` if in doubt.
- [ ] Levels: no instrument covers the others, and nothing crackles or distorts. The piano is measured 10 dB
  quieter than the bass: say whether that sounds right.
- [ ] `groove_play.wav` sounds the same as `groove.wav`. The measured PCM is identical.
