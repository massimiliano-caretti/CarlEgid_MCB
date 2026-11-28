"""
The Travel & Shopping agent's own logic (engine/domains/everyday/travel), offline, on small fixtures with values computed by hand:

  - Wallet passes: write -> read round trip, labels from pass.strings, integrity (a changed file is detected);
  - IATA boarding-pass strings parsed field by field (date resolved from the day of the year);
  - booking e-mails: schema.org reservations (flight, hotel, train) and text hints; attachments read in memory;
  - trips: segments, duplicates skipped, archive keeps the file, .ics export round trip;
  - GTFS: calendar + calendar_dates, a journey with one transfer and its minimum change time, after-midnight trips;
  - prices: number formats, verification against the pages shown, ranking with shipping / unit prices;
  - passport rules and the packing list.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from engine.domains.everyday.travel import barcodes, bookings, documents, gtfs, pkpass, prices
from engine.domains.everyday.travel.trips import TravelStore, to_ics_events


# --------------------------------------------------------------------------- #
# Wallet passes
# --------------------------------------------------------------------------- #

SPEC = {"kind": "boardingPass", "transit": "train", "description": "Frecciarossa 9512", "organization": "Trenitalia",
        "serial": "ABC123", "relevant_date": "2026-11-03T08:10:00+01:00",
        "fields": {"primary": [{"key": "from", "label": "From", "value": "Firenze SMN"},
                               {"key": "to", "label": "To", "value": "Milano C.le"}],
                   "secondary": [{"key": "seat", "label": "Seat", "value": "7A"},
                                 {"key": "pnr", "label": "PNR", "value": "XK9P2Q"}]},
        "barcode": {"message": "XK9P2Q-9512-7A", "format": "Aztec"},
        "locations": [{"latitude": 43.7765, "longitude": 11.2479, "text": "Firenze SMN"}]}


def test_pass_round_trip():
    data = pkpass.write_pass(SPEC, now=datetime(2026, 10, 11, 12, 0))
    info = pkpass.read_pass(data)
    assert info["kind"] == "boarding pass" and info["transit"] == "train"
    assert info["organization"] == "Trenitalia" and info["serial"] == "ABC123"
    assert info["fields"]["primary"][0] == {"key": "from", "label": "From", "value": "Firenze SMN"}
    assert info["barcodes"] == [{"message": "XK9P2Q-9512-7A", "format": "Aztec", "alt_text": ""}]
    assert info["locations"][0]["latitude"] == 43.7765
    assert info["integrity"] == {"manifest": True, "signature": False, "ok": True, "problems": []}
    text = pkpass.describe_pass(info)
    assert "Barcode Aztec: XK9P2Q-9512-7A" in text and "signature file absent" in text


def test_pass_labels_translated_and_tampering_detected():
    info = {"formatVersion": 1, "description": "Concert", "organizationName": "Arena",
            "eventTicket": {"primaryFields": [{"key": "e", "label": "event_label", "value": "event_value"}]},
            "barcode": {"message": "T-1", "format": "PKBarcodeFormatQR"}}
    raw = json.dumps(info).encode()
    strings = '"event_label" = "Evento";\n"event_value" = "Opera all\'Arena";\n'.encode("utf-16")
    manifest = {"pass.json": hashlib.sha1(raw).hexdigest(), "it.lproj/pass.strings": hashlib.sha1(strings).hexdigest()}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("pass.json", raw.replace(b"Concert", b"Concerto"))     # changed after signing
        archive.writestr("it.lproj/pass.strings", strings)
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("signature", b"x")
    read = pkpass.read_pass(buffer.getvalue())
    assert read["kind"] == "event ticket"
    assert read["fields"]["primary"][0] == {"key": "e", "label": "Evento", "value": "Opera all'Arena"}
    assert not read["integrity"]["ok"] and "pass.json was changed" in read["integrity"]["problems"][0]
    with pytest.raises(pkpass.PassError):
        pkpass.read_pass(b"not a zip")
    with pytest.raises(pkpass.PassError):
        pkpass.write_pass({"kind": "boardingPass"})                               # no description


# --------------------------------------------------------------------------- #
# Boarding passes (IATA BCBP)
# --------------------------------------------------------------------------- #

BCBP = ("M1" + "DESMARAIS/LUC".ljust(20) + "E" + "ABC123 " + "YUL" + "FRA" + "AC " + "0834 " + "326" + "J" + "001A"
        + "0025 " + "1" + "00")


def test_bcbp_parsed_field_by_field():
    assert len(BCBP) == 60 and barcodes.looks_like_bcbp(BCBP)
    info = barcodes.parse_bcbp(BCBP, reference=date(2026, 11, 1))
    assert info["passenger"] == {"surname": "DESMARAIS", "given_name": "LUC", "raw": "DESMARAIS/LUC"}
    leg = info["legs"][0]
    assert (leg["booking_reference"], leg["from"], leg["to"], leg["carrier"], leg["flight"]) == \
        ("ABC123", "YUL", "FRA", "AC", "834")
    assert leg["date"] == "2026-11-22" and leg["day_of_year"] == 326      # 2026 is not a leap year: day 326 = 22 Nov
    assert leg["seat"] == "1A" and leg["cabin"] == "business" and leg["sequence"] == "25"
    assert barcodes.parse_bcbp(BCBP, reference=date(2027, 1, 5))["legs"][0]["date"] == "2026-11-22"   # nearest
    with pytest.raises(ValueError):
        barcodes.parse_bcbp("HELLO")


def test_decoder_choice_follows_what_is_installed(monkeypatch):
    monkeypatch.setattr(barcodes, "has_zxing", lambda: False)
    monkeypatch.setattr(barcodes, "which", lambda name: None)
    assert barcodes.decoder() == ""
    monkeypatch.setattr(barcodes, "which", lambda name: "/usr/bin/zbarimg" if name == "zbarimg" else None)
    assert barcodes.decoder() == "zbarimg"
    monkeypatch.setattr(barcodes, "has_zxing", lambda: True)
    assert barcodes.decoder() == "zxing-cpp"


# --------------------------------------------------------------------------- #
# Booking e-mails
# --------------------------------------------------------------------------- #

JSON_LD = [
    {"@context": "http://schema.org", "@type": "FlightReservation", "reservationNumber": "RXJ34P",
     "underName": {"@type": "Person", "name": "Mario Rossi"},
     "reservationFor": {"@type": "Flight", "flightNumber": "110", "airline": {"name": "ITA Airways", "iataCode": "AZ"},
                        "departureAirport": {"name": "Pisa", "iataCode": "PSA"},
                        "arrivalAirport": {"name": "London Heathrow", "iataCode": "LHR"},
                        "departureTime": "2026-12-03T07:10:00+01:00", "arrivalTime": "2026-12-03T08:40:00+00:00"}},
    {"@context": "http://schema.org", "@type": "LodgingReservation", "reservationNumber": "H-99812",
     "reservationFor": {"@type": "LodgingBusiness", "name": "Hotel Bloom",
                        "address": {"streetAddress": "1 Strand", "addressLocality": "London"}},
     "checkinDate": "2026-12-03", "checkoutDate": "2026-12-06"},
]


def _mail(markup: str, text: str = "", attachment: tuple[str, bytes, str] | None = None) -> bytes:
    from email.message import EmailMessage

    message = EmailMessage()
    message["Subject"], message["From"], message["Date"] = "La tua prenotazione", "noreply@example.com", \
        "Sun, 11 Oct 2026 10:00:00 +0200"
    message.set_content(text or "Booking confirmed")
    message.add_alternative(markup, subtype="html")
    if attachment:
        name, payload, kind = attachment
        main, sub = kind.split("/")
        message.add_attachment(payload, maintype=main, subtype=sub, filename=name)
    return message.as_bytes()


def test_eml_reservations_hints_and_attachments():
    markup = (f'<html><head><script type="application/ld+json">{json.dumps(JSON_LD)}</script></head>'
              "<body>Codice prenotazione: RXJ34P, volo AZ 110 il 03/12/2026 alle 07:10</body></html>")
    mail = bookings.read_eml(_mail(markup, "Codice prenotazione: RXJ34P, volo AZ 110 il 03/12/2026 alle 07:10",
                                   ("pass.pkpass", pkpass.write_pass(SPEC), "application/vnd.apple.pkpass")))
    flight, hotel = mail["segments"]
    assert flight["kind"] == "flight" and flight["title"] == "Flight AZ110" and flight["reference"] == "RXJ34P"
    assert flight["origin"].startswith("PSA") and flight["destination"].startswith("LHR")
    assert flight["start"] == "2026-12-03T07:10:00+01:00" and flight["passenger"] == "Mario Rossi"
    assert hotel["kind"] == "hotel" and hotel["start"] == "2026-12-03" and "London" in hotel["place"]
    assert mail["hints"]["references"] == ["RXJ34P"] and mail["hints"]["flights"] == ["AZ110"]
    assert "03/12/2026" in mail["hints"]["dates"] and "07:10" in mail["hints"]["times"]
    assert mail["attachments"][0]["parsed"]["pass"]["serial"] == "ABC123"


# --------------------------------------------------------------------------- #
# Trips and the calendar
# --------------------------------------------------------------------------- #

def test_trip_store_segments_archive_and_ics_round_trip(tmp_path):
    from engine.formats.pim.ics import parse_calendar, write_calendar

    store = TravelStore(tmp_path, None)
    store.new_trip("London December", "2026-12-03", "2026-12-06", ["Mario"])
    with pytest.raises(ValueError):
        store.new_trip("London December")                                         # never replaced
    trip, added, skipped = store.add_segments("London December", [
        {"kind": "flight", "title": "Flight AZ110", "start": "2026-12-03T07:10:00+01:00",
         "end": "2026-12-03T08:40:00+00:00", "origin": "PSA", "destination": "LHR", "reference": "RXJ34P"},
        {"kind": "hotel", "title": "Hotel Bloom", "start": "2026-12-03", "end": "2026-12-06", "reference": "H-99812"},
        {"kind": "flight", "title": "Flight AZ110", "start": "2026-12-03T07:10:00+01:00", "reference": "RXJ34P"}])
    assert (added, skipped) == (2, 1) and [s["kind"] for s in trip["segments"]] == ["hotel", "flight"]
    events = to_ics_events(trip)
    items, _ = parse_calendar(write_calendar(events, name=trip["name"]))
    by_title = {item.summary: item for item in items}
    hotel = by_title["Hotel Bloom"]
    assert hotel.start == date(2026, 12, 3) and hotel.end == date(2026, 12, 6)
    flight = by_title["Flight AZ110 PSA → LHR"]
    # 07:10+01:00 is 06:10 UTC: the offset is kept as the instant (dropping it moved the flight in other zones)
    assert flight.start == datetime(2026, 12, 3, 6, 10, tzinfo=timezone.utc)
    assert flight.end == datetime(2026, 12, 3, 8, 40, tzinfo=timezone.utc)      # 2 h 30, not 1 h 30
    assert "Booking reference: RXJ34P" in flight.description
    path = store.trip_path("London December")
    store.archive_trip("London December")
    assert path.exists() and store.trips() == [] and store.trips(archived=True)[0]["name"] == "London December"


# --------------------------------------------------------------------------- #
# GTFS
# --------------------------------------------------------------------------- #

def _feed(tmp_path):
    files = {
        "agency.txt": "agency_id,agency_name,agency_url,agency_timezone\nA,Test Transit,https://t.example,Europe/Rome\n",
        "stops.txt": ("stop_id,stop_name,stop_lat,stop_lon,parent_station,location_type\n"
                      "LU,Bologna Stazione,43.837,10.506,,0\n"
                      "PI,Pisa Centrale,43.708,10.398,PIS,0\n"
                      "PI2,Pisa Centrale Binario 2,43.708,10.398,PIS,0\n"
                      "PIS,Pisa Centrale (station),43.708,10.398,,1\n"
                      "AP,Pisa Aeroporto,43.699,10.400,,0\n"),
        "routes.txt": ("route_id,route_short_name,route_long_name,route_type\n"
                       "R1,R,Bologna - Pisa,2\nPM,PisaMover,Pisa - Aeroporto,12\nN,N1,Night bus,3\n"),
        "calendar.txt": ("service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                         "WK,1,1,1,1,1,0,0,20260101,20261231\nALL,1,1,1,1,1,1,1,20260101,20261231\n"),
        "calendar_dates.txt": "service_id,date,exception_type\nWK,20261208,2\n",          # 8 Dec: holiday, no trains
        "trips.txt": ("route_id,service_id,trip_id,trip_headsign\n"
                      "R1,WK,T1,Pisa Centrale\nR1,WK,T2,Pisa Centrale\nPM,ALL,M1,Aeroporto\nPM,ALL,M2,Aeroporto\n"
                      "N,ALL,NB,Aeroporto\n"),
        "stop_times.txt": ("trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                           "T1,08:00:00,08:00:00,LU,1\nT1,08:30:00,08:30:00,PI,2\n"
                           "T2,09:00:00,09:00:00,LU,1\nT2,09:30:00,09:30:00,PI,2\n"
                           "M1,08:31:00,08:31:00,PI2,1\nM1,08:36:00,08:36:00,AP,2\n"
                           "M2,08:40:00,08:40:00,PI2,1\nM2,08:45:00,08:45:00,AP,2\n"
                           "NB,23:50:00,23:50:00,LU,1\nNB,24:40:00,24:40:00,AP,2\n"),
    }
    path = tmp_path / "gtfs_test.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def test_gtfs_journey_with_transfer_and_minimum_change(tmp_path):
    path = _feed(tmp_path)
    feed = gtfs.load(path, date(2026, 12, 7))                                     # a Monday
    assert feed.timezone == "Europe/Rome" and feed.agencies == ["Test Transit"]
    found, info = gtfs.journeys(feed, "Bologna", "Aeroporto", 7 * 3600 + 50 * 60, count=2, min_transfer_s=120)
    first = found[0]
    # 08:30 at Pisa: the 08:31 PisaMover leaves only 1 minute (< 2), so the 08:40 one: arrival 08:45
    assert (first["departure"], first["arrival"], first["transfers"], first["duration_min"]) == ("08:00", "08:45", 1, 45)
    assert [leg["line"] for leg in first["legs"]] == ["train R → Pisa Centrale", "monorail PisaMover → Aeroporto"]
    assert first["legs"][1]["from"] == "Pisa Centrale Binario 2"                 # same station, another platform
    assert found[1]["departure"] == "23:50" and found[1]["arrival"] == "00:40 (+1)"
    relaxed, _ = gtfs.journeys(feed, "Bologna", "Aeroporto", 7 * 3600, count=1, min_transfer_s=0)
    assert relaxed[0]["arrival"] == "08:36"


def test_gtfs_calendar_exceptions_and_after_midnight(tmp_path):
    path = _feed(tmp_path)
    holiday = gtfs.load(path, date(2026, 12, 8))                                  # a Tuesday removed for WK
    assert {"T1", "T2"}.isdisjoint(holiday.stop_times) and "M1" in holiday.stop_times
    saturday = gtfs.load(path, date(2026, 12, 12))
    assert "T1" not in saturday.stop_times
    # The night bus of the day before arrives at 00:40 of this day
    rows = gtfs.departures(gtfs.load(path, date(2026, 12, 8)), "Bologna", 0)
    assert rows[0]["clock"] == "23:50"
    feed = gtfs.load(path, date(2026, 12, 8))
    assert feed.stop_times["NB@prev"][-1][1] == 40 * 60
    assert [stop["name"] for _, stop in gtfs.find_stops(feed, "pisa centrale")][0] == "Pisa Centrale"
    with pytest.raises(gtfs.FeedError):
        bad = tmp_path / "bad.zip"
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("stops.txt", "stop_id\n")
        gtfs.load(bad, date(2026, 12, 8))


# --------------------------------------------------------------------------- #
# Prices
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, amount, currency", [
    ("1.234,56 €", "1234.56", "EUR"), ("€1,234.56", "1234.56", "EUR"), ("EUR 12", "12", "EUR"),
    ("12,99€", "12.99", "EUR"), ("CHF 9.90", "9.90", "CHF"), ("£7", "7", "GBP"), ("29,- €", "29", "EUR"),
    ("1 299,00 €", "1299.00", "EUR"), ("$ 5.5", "5.5", "USD")])
def test_price_formats(text, amount, currency):
    found = prices.parse_prices(f"Prezzo {text} iva inclusa")
    assert [(p.amount, p.currency) for p in found] == [(Decimal(amount), currency)]


def test_compare_confirms_only_prices_written_on_the_pages():
    log = prices.PageLog()
    log.record("c", "https://www.shop-a.example/p/vac", "Vacuum A", "Aspirapolvere X 189,90 € spedizione 4,90 €",
               when=datetime(2026, 10, 11, 9, 30))
    log.record("c", "https://shop-b.example/item?id=7", "Vacuum B", "Price: 179,00 €", when=datetime(2026, 10, 11, 9, 40))
    result = prices.compare("c", [
        {"name": "Shop A", "url": "https://shop-a.example/p/vac", "price": "189,90", "currency": "EUR",
         "shipping": "4,90"},
        {"name": "Shop B", "url": "https://shop-b.example/item?id=7", "price": "175", "currency": "EUR"},
        {"name": "Shop C", "url": "https://shop-c.example/x", "price": "199.00", "currency": "EUR"}], log)
    ranked = result["groups"]["EUR"]
    assert [r["name"] for r in ranked] == ["Shop B", "Shop A", "Shop C"]
    assert ranked[1]["total"] == Decimal("194.80") and ranked[1]["check"]["confirmed"]
    assert ranked[1]["check"]["seen_at"] == "2026-10-11T09:30"
    assert not ranked[0]["check"]["confirmed"] and "not written on the page" in ranked[0]["check"]["reason"]
    assert "not opened in the browser" in ranked[2]["check"]["reason"]
    text = prices.describe_comparison(result)
    assert "The lowest offer is NOT confirmed" in text and "lowest confirmed one is Shop A (194.80 EUR)" in text


def test_unit_prices_and_currencies_not_mixed():
    log = prices.PageLog()
    result = prices.compare("c", [
        {"name": "Big", "price": "10", "currency": "EUR", "quantity": "2", "unit": "kg"},
        {"name": "Small", "price": "6", "currency": "EUR", "quantity": "1", "unit": "kg"},
        {"name": "UK", "price": "5", "currency": "GBP"}], log)
    assert [r["name"] for r in result["groups"]["EUR"]] == ["Big", "Small"]           # 5.00 < 6.00 per kg
    assert result["groups"]["EUR"][0]["unit_price"] == Decimal("5.0000")
    assert "not compared with each other" in prices.describe_comparison(result)
    with pytest.raises(ValueError):
        prices.compare("c", [{"name": "x", "price": "abc"}], log)


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #

def test_passport_rules():
    ok = documents.passport_check(date(2027, 3, 15), date(2026, 12, 3), date(2026, 12, 10), "schengen",
                                  issued=date(2020, 1, 1))
    assert ok["ok"] is True and ok["valid_until_needed"] == "2027-03-10" and ok["margin_days"] == 5
    short = documents.passport_check(date(2027, 3, 1), date(2026, 12, 3), date(2026, 12, 10), "schengen",
                                     issued=date(2016, 11, 1))
    assert short["ok"] is False and len(short["problems"]) == 2
    assert short["issued_after_needed"] == "2016-12-03"
    six = documents.passport_check(date(2027, 5, 31), date(2026, 11, 30), date(2026, 12, 10), "six_months_entry")
    assert six["valid_until_needed"] == "2027-05-30" and six["ok"]
    custom = documents.passport_check(date(2027, 1, 1), date(2026, 8, 31), date(2026, 8, 31), "custom", 6, "entry")
    assert custom["valid_until_needed"] == "2027-02-28" and not custom["ok"]          # month end clamped
    unknown = documents.passport_check(date(2030, 1, 1), date(2026, 12, 3), date(2026, 12, 10), "schengen")
    assert unknown["ok"] is None
    with pytest.raises(ValueError):
        documents.passport_check(date(2030, 1, 1), date(2026, 12, 10), date(2026, 12, 3))
    assert documents.is_official_host("esta.cbp.dhs.gov") and documents.is_official_host("travel-europe.europa.eu")
    assert not documents.is_official_host("esta-application-online.com")
    assert all(documents.is_official_host(url.split("/")[2]) for _, url in documents.OFFICIAL_SOURCES.values())


def test_packing_list_from_numbers():
    result = documents.packing_list(10, min_temp_c=2, max_temp_c=12, rain_days=3, activities=["hiking", "surf"],
                                    luggage="carry_on", laundry=True, eu_trip=True)
    clothes = result["groups"]["clothes"]
    assert "underwear ×8" in clothes and "warm coat" in clothes and "umbrella or rain jacket" in clothes
    assert "hiking boots" in result["groups"]["hiking"]
    assert any("not in the list" in rule for rule in result["rules"])
    assert "European Health Insurance Card (EHIC / TEAM)" in result["groups"]["documents"]
    assert any("liquids" in item for item in result["groups"]["hand luggage"])
    with pytest.raises(ValueError):
        documents.packing_list(0)
