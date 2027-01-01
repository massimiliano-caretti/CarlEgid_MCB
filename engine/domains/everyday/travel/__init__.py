"""
The "Travel & Shopping" agent's own logic (engine/domains/everyday/travel/agent.py, the tools in
engine/domains/everyday/travel/tools/). Everything here is computed by code, offline:

  pkpass.py     Wallet passes (.pkpass): read (fields, barcode, integrity of the manifest) and write (unsigned)
  barcodes.py   ticket barcodes (QR / Aztec / PDF417 / Data Matrix) decoded locally from pictures and PDF tickets
                (zxing-cpp, else zbarimg for QR), and the IATA boarding-pass string (BCBP) parsed field by field
  bookings.py   bookings read from e-mails (.eml: schema.org reservations, references) and PDF tickets (text)
  trips.py      the trip file per user (segments, references, documents, checklist) and its .ics export
  gtfs.py       public-transport timetables from a GTFS .zip: stops, departures, journeys (connection scan)
  documents.py  passport validity against the entry rule chosen from the official page, official links, packing list
  prices.py     prices parsed from pages, checked against the pages the browser really showed (source + time),
                comparisons and price watches

The network is never used here: pages are read by the browser tool (with the user's OK per site) and handed over.
"""
