"""
Readable charts (RG-1): the colour rules every chart CarlEgid draws is held to, pure (no I/O, no service).

  colour.py    sRGB parsing, WCAG 2.x relative luminance and contrast, OKLab / OKLCH, colour-vision-deficiency
               simulation (Machado, Oliveira, Fernandes 2009, severity 1.0: protanopia, deuteranopia, tritanopia),
               Delta E as OKLab distance x 100
  palette.py   the validated palettes for light and dark, derived from the artifact theme's tokens
               (kinds/theme.py): categorical (--s1..--s8), sequential (one hue), diverging (two hues + a grey middle)
  check.py     the verdicts: marks >= 3:1 and text >= 4.5:1 against the real background, neighbouring (or all) pairs
               distinguishable for normal vision and under the three simulations, at most 8 categories (then
               "Other"), never red against green alone; readable_palette() is what a render path calls: the given
               colours when they pass in both modes, else the theme's palette and the reasons for the note
Used by the dashboard and infographic kinds (their render paths) and by the chart_check tool.
"""
