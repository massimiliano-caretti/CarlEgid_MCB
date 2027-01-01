# xcf -> kra / ora: GIMP's blend modes the way Krita draws them (T44, 2026-12-01)

## Question

convert_graphic writes a GIMP file as a Krita (.kra) or OpenRaster (.ora) file. Does Krita then show the picture
the way GIMP does?

## Method

- Sources: the three GIMP fixtures in `tests/fixtures/realfiles/gimp` (made by GIMP 3.2.8), with GIMP's own export
  of each (`*.gimp.png`): `blend_modes` (8 modes in their 2.10+ version and the same 8 in their legacy version, each
  at 80 % opacity over two colours), `half_float_mask` (a half-float linear image, an overlay layer with a mask, a
  hidden layer), `group_offsets` (a group with an offset child, a multiply layer).
- Each one converted the way convert_graphic does, then exported by Krita 5.2.11 (snap) with
  `krita --nosplash --export --export-filename out.png in.kra` on a copy in a visible folder of the home (a snap
  cannot see hidden folders or /tmp). Krita's PNG compared with GIMP's export, channel by channel, in levels (0-255).
- Before: the code of main at 3015f4cae. After: this change. Krita runs on the CPU; nothing else was used.

## Numbers (largest difference from GIMP's export, levels)

| File | Before .kra | After .kra | Before .ora | After .ora |
|---|---:|---:|---:|---:|
| blend_modes, whole image | 41 | 41 | 41 | 41 |
| blend_modes, legacy overlay column | 21 | 0 | 20 | 0 |
| half_float_mask | 3 | 3 | 3 | 3 |
| group_offsets | 61 | 1 | 60 | 60 |

Per mode in blend_modes (before, .kra): the eight legacy modes were 0-1 levels from GIMP except the legacy overlay
(21: GIMP draws it as its legacy soft light, the Pegtop formula, and Krita's `overlay` / `soft_light` are other
formulas; Krita's `soft_light_pegtop_delphi` is exactly GIMP's: 0). The eight 2.10+ modes were 10-41 levels away:
GIMP composites them in linear light, Krita in the document's colour space (8-bit sRGB).

A 16-bit linear-light document (`RGBA16`, Krita's `sRGB-elle-V2-g10.icc`) makes Krita composite in linear light: the
2.10+ normal, multiply, darken, lighten fall to 0-1 levels, addition 6 (GIMP does not clip it), screen 12, overlay
50, difference 70 (GIMP blends those three in perceptual values before compositing in linear light), and every
legacy mode gets worse (19-89). No single document space fits a file that mixes the two, and OpenRaster has no colour
space at all.

## What changed

- The legacy overlay / soft light is written as Krita's Pegtop soft light (`soft_light_pegtop_delphi`; in an .ora
  `krita:soft_light_pegtop_delphi`, which Krita reads and other OpenRaster readers draw as normal: the conversion says
  so). CarlEgid reads both names back as GIMP's legacy soft light.
- A .kra from an XCF is written in 8-bit sRGB or in 16-bit linear light, whichever CarlEgid's compositor (equal to
  GIMP's export within 2 levels, and to Krita's own export within 1) predicts closer to GIMP; legacy-only files stay
  sRGB without the comparison, files whose layers all blend in linear light go linear without it
  (`engine/formats/graphics/xcf_krita.py`, 4-19 ms on the fixtures).
- The merged image stored in the .kra / .ora is GIMP's rendering (it was CarlEgid's perceptual composite, which also
  counted a group's opacity twice).
- What Krita still draws differently (more than 2 levels) is named in the conversion's answer and in the .kra's
  description, with the predicted difference (blend_modes: 8 layers, 41 levels; group_offsets.ora: 3 layers, 60).
- CarlEgid reads a linear-light Krita document (a `g10` / linear profile) gamma-encoded and composites it in linear
  light (before, its 16-bit values were shown as if they were sRGB, too dark).

Prediction against Krita: CarlEgid's predicted difference was 41 / 2 / 0 for blend_modes / half_float_mask /
group_offsets.kra against Krita's measured 41 / 3 / 1; a converted file read back by CarlEgid differs from Krita's
export by at most 1 level.

## Left

Guitar Pro, Reaper and LMMS round trips: not installed on this machine (T44's other half stays blocked). Krita
cannot draw GIMP's per-layer spaces in one document, so a file mixing legacy and 2.10+ modes keeps the difference
above; GIMP 2.10 modes CarlEgid does not composite (hue, colour dodge, the LCH modes...) are listed as not compared.

Tests: `tests/integration/test_realfile_graphics.py` (`test_xcf_to_kra_and_ora_keep_gimps_modes_for_krita` offline,
`test_krita_draws_the_converted_xcf_like_gimp` with Krita installed).
