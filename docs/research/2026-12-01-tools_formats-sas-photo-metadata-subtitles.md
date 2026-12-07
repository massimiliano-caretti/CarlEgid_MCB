# Tools and formats, 2026-12-01: SAS .sas7bdat checked, photo metadata kept, subtitles parsed by ffmpeg

Items F092 and F100 of TODO_LIST.md. Everything below runs on the machine as it is: no download, no new package.

## F092: SAS .sas7bdat read by CarlEgid and by ReadStat

**Problem.** `read_sas` (engine/sandbox/helpers/pylib/carlegid_data_readers.py) had never read a real
.sas7bdat file. No sample is installed, a download needs the owner's OK, and no installed library writes the
format: pyreadstat 1.3.6 reads it but writes only dta / sav / por / xport, and R has no haven.

**Method.** `tests/support/sas7bdat_writer.py` is a small writer for tests (about 190 lines, based on the public
descriptions of the format and checked against the pandas reader; nothing comes from SAS). It writes 64-bit,
little-endian, uncompressed files with:
- a 1024-byte header;
- one metadata page with the row-size, column-size, column-text, column-name and column-attributes subheaders,
  plus one format-and-label subheader per column;
- data pages, as many as the rows need;
- numeric columns (8-byte doubles, with SAS missing ".") and fixed-width character columns;
- names, labels and formats (DATE9. on a date column).

Two independent readers check each file:
- pandas `read_sas` (pandas 2.3.3), which CarlEgid uses;
- ReadStat through `pyreadstat.read_sas7bdat` (1.3.6), the reference. ReadStat is a separate C implementation.

`tests/integration/test_statfiles_formats.py::test_sas7bdat_compared_with_readstat` compares names, labels,
formats, column types, every value, missing values (numeric "." and blank text), dates, UTF-8 text, a 700-row file
over 10 data pages, and a 150-row partial read. It also runs `describe()` and `load()` from start to finish.

**Results.**
- Both readers accept every file. ReadStat reports the encoding as UTF-8, the table name ADSL and the formats `$8`,
  `BEST12`, `8.1` and `DATE9`. For every column, CarlEgid's format is the start of ReadStat's format: pandas gives
  the format name without its width.
- The values agree, including -1.5e-7, 1e300 and day 24000 = 2025-09-16.
- **Bug found and fixed:** `describe()` crashed with `OverflowError` on a column holding 1e300, because the
  standard deviation squared 1e300. `carlegid_data.mean_sd` now tries the plain formula first, so every other
  column keeps exactly the same numbers. When that formula overflows, it scales the values by the largest one. The
  column now prints `mean=3.333e+299 sd=5.774e+299`.
- **Bug found and fixed:** pandas fails with `LookupError: unknown encoding: infer` when the header's encoding
  byte is not in its table. Code 0 ("unspecified") is common. `read_sas` now reads byte 70 first. When the code is
  unknown, it tries UTF-8, then Windows-1252 (SAS's usual wlatin1 default, which ReadStat assumes), then Latin-1,
  and says so in `notes`. `load(path, encoding=...)` overrides this order and now reaches the SAS reader too. With
  the same code-0 UTF-8 file, ReadStat returns mojibake ("CittÃ"); CarlEgid returns "Città".
  `test_sas7bdat_without_a_known_encoding` covers code 0 with UTF-8 text, code 0 with Windows-1252 text, code 62,
  and the override.
- `meta["encoding"]` now gives the encoding used for .sas7bdat, so `describe()` shows it. XPORT is unchanged.

**Not covered.** No file comes from real SAS software, so its RLE / RDC compression, 32-bit and big-endian layouts,
truncated numerics and mixed pages remain untested. pandas has its own tests for those. A public sample would
close the gap, but downloading one needs the owner's OK.

## F100: convert_photo keeps EXIF, ICC profile and orientation

**Problem.** `convert_photo` saved with `image.save(target, fmt)`, which drops all metadata.

**Choice: the pixels are saved upright and EXIF Orientation is set to 1.** `preview_image()` already applies the
orientation for RAW and HEIF, so this is the only consistent choice. A viewer never rotates the image a second
time, and programs that ignore EXIF also show it upright.

**Where the metadata comes from** (`engine/formats/photos/convert.py: output_metadata`):
- The EXIF from the decoded image comes first: the embedded camera JPEG, or the HEIF decoder.
- Then come the tags it lacks:
  - for RAW, from the container (`raw.container_exif`): the IFD0, EXIF and GPS IFDs of TIFF-based RAW files,
    CMT1, CMT2 and CMT4 of CR3, and the JPEG's APP1 for RAF;
  - for PSD, from the 0x0422 resource.
- `tiff.portable_exif` rebuilds one little-endian block:
  - it copies the value bytes exactly, so rationals stay exact, and swaps them from big-endian when needed;
  - from IFD0 it keeps only the descriptive tags (make, model, date, resolution, artist, copyright...);
  - it drops the maker note, thumbnails, XMP and the pointers into the source file;
  - when the source has PixelX/YDimension, it rewrites them with the new size.
- The ICC profile comes from the decoder, or else from the PSD (0x040F). It is kept only when its colour space
  matches the saved pixels: `RGB ` for RGB/RGBA, `GRAY` for L/LA. A CMYK document becomes RGB pixels, so its CMYK
  profile is left out, and the result line says why.
- EXR results carry no metadata. When the source had EXIF or a profile, the result line says it was not written.
- Nothing else is copied. The decoder's XMP packet and comment are free text (an XMP packet can repeat the GPS
  position): they are dropped and the result line says so. Before saving, the image's own `info` is emptied,
  because Pillow writes some of it by default (a JPEG comment, a PNG or TIFF profile that was left out).
- The result line says what was kept.

**Tests** (`tests/unit/formats/photos/test_photo_metadata.py`):
- **RAW with its own EXIF and profile, for jpeg / png / tiff / webp:** the embedded JPEG has EXIF orientation 6
  and an sRGB profile. The output is 64x96 with the blue corner at the top right, has Orientation 1 and the
  profile byte for byte, and keeps:
  - the preview's own tags;
  - the container's lens, ISO and f-number.
- **Other sources:**
  - a RAW with EXIF only in its container;
  - a PSD with a big-endian EXIF (GPS kept exactly, maker note dropped, the PNG eXIf block little-endian);
  - a CMYK PSD (profile left out with a note);
  - an EXR (nothing added).
- **Readers:** CR3 and RAF container EXIF, plus 160 mutated files that may only raise `PhotoError`.
- **HEIC:** a file encoded here with pillow-heif keeps its EXIF and profile.

**Tests per target format** (`tests/unit/formats/photos/test_photo_metadata_targets.py`):
- HEIC (pillow-heif), AVIF (Pillow's own plugin) and RAW sources with orientation 6, a GPS position and an sRGB
  profile, each to jpeg / png / tiff / webp: upright pixels, Orientation 1, the profile byte for byte, no GPS
  unless `keep_gps=true`.
- The results are read by a byte-level reader of the containers (JPEG APP1 / APP2, PNG eXIf / iCCP, TIFF tags,
  WebP EXIF / ICCP chunks), with no Pillow and no engine code, and by Pillow. exiftool is used when installed; it
  is not installed on this machine, so that test is skipped.
- XMP, a comment and a profile for the wrong colour space never reach the result. Before this change, JPEG kept the
  comment and PNG / TIFF kept the wrong profile.
- An EXR result says what it could not hold.

**Cost measured** (5 runs, median, `ConvertPhotoTool._convert` to JPEG):

| file | metadata step | whole conversion |
|---|---|---|
| PSD 3000x2000, 18.2 MB, ICC + EXIF | 0.46 ms | 174.7 ms |
| DNG with a 3000x2000 preview | 0.50 ms | 201.2 ms |

The metadata step costs under 0.3% of a conversion. The result grows by the size of the profile (about 600 bytes
for sRGB) and of the EXIF block (a few hundred bytes).

## F100: subtitles parsed by an external reader

`tests/unit/formats/subtitles/test_personal_subtitles.py::test_ffmpeg_reads_the_written_files_with_the_same_cues`
starts from cues edited by the tool: split, retimed from 25 fps to 23.976 fps, then shifted by -250 ms. They
include a cue past one hour, two-line text, `<b>` tags and a VTT setting. The test writes them as SRT and as VTT,
then:
- `ffprobe` (ffmpeg 8.0.1) reads the same number of cues, with every start and end equal to the millisecond;
- ffmpeg's own SRT writer, read back by CarlEgid, gives the same times and text;
- ffmpeg's ASS output, read by CarlEgid's ASS parser, gives the same cues. Times match within a centisecond:
  ffmpeg truncates the start and the duration separately.

The test is skipped when ffmpeg is missing. pysubs2 and webvtt are not installed and were not needed.

## F100: ASS / SSA declared

`engine/formats/subtitles/ass.py` reads and writes ASS (v4+) and SSA (v4) scripts. `parse_subtitles` and
`write_subtitles` call it for the formats `ass` and `ssa`, and the `subtitles` tool accepts `.ass` / `.ssa` files
and `format: ass | ssa`.
- **Parse.** The `[Events]` Format line names the fields of each Dialogue line. `\N` becomes a new line. The other
  fields (layer or Marked, style, actor, margins, effect) are kept per line. Everything else is kept as the header:
  Script Info, styles, Comment events and fonts.
- **Round trip.** A script written back parses to the same cues and header, and an edit keeps each line's style
  (a split line too). Times are centiseconds.
- **Conversions.** ASS to SRT / VTT: `{\i1}` `{\b1}` `{\u1}` `{\s1}` become `<i>` `<b>` `<u>` `<s>`. `{\an8}` stays
  in SRT. Other overrides are dropped, and `&` `<` `>` are escaped for VTT. SRT / VTT to ASS: the reverse, other
  tags are dropped, VTT entities are decoded, and every line gets the Default style. ASS to SSA: the text stays,
  and the styles and line fields are reset (the two Format lines differ); the result line says so.
- **External parse** (`tests/unit/formats/subtitles/test_ass_subtitles.py`, skipped without ffmpeg). The reference
  is ffmpeg's ASS / SSA demuxer (ffprobe packet times) and its decoder (ffmpeg -i script.ass out.srt). It must
  give the same cues for a script, the script written back, a shifted script, and SRT / VTT files converted to
  ASS and to SSA. pysubs2 is not installed in any environment.
