"""
History: the computations of the History domain agent (engine/domains/humanities/history/agent.py).

Every result is computed here, never made up by the model:
  calendars.py   Julian / Gregorian / Julian Day exactly (integer algorithms), other calendars through convertdate
                 when it is installed, the Gregorian reform of a few states;
  timeline.py    events with dates from deep time (Ga / Ma) to today: TimelineJS JSON / CSV import and export, a PNG
                 chart (one lane per group: comparing countries) and a self-contained HTML page;
  basemaps.py    historical borders from the historical-basemaps GeoJSON snapshots (a folder the user downloads:
                 nothing is downloaded by CarlEgid), the entity at a place and a year, a map preview;
  values.py      past money values: the fixed lira / euro rate and the ISTAT revaluation coefficients (official
                 workbooks the user downloads, read from a folder);
  gedcom.py      GEDCOM 5.5.1 read / write / validate and the Gramps XML reader; family_chart.py draws the trees;
  documents.py   old documents: ALTO / PAGE XML to text, Kraken HTR when installed (Tesseract goes through
                 engine/knowledge/ocr.py);
  kiwix.py       an offline Wikipedia (Kiwix ZIM) reader that works only when a ZIM file and libzim exist;
  sources.py     Wikipedia, Wikidata, Internet Archive and Europeana queries (declared online services).
"""
