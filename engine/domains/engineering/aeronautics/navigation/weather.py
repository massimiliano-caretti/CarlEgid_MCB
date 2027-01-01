"""METAR / SPECI and TAF decoding: wind, visibility, weather, clouds, QNH, trends, flight category."""

from __future__ import annotations

import re
from typing import Any

from engine.domains.engineering.aeronautics import AeroError


WEATHER = {"MI": "shallow", "BC": "patches", "PR": "partial", "DR": "low drifting", "BL": "blowing",
           "SH": "showers", "TS": "thunderstorm", "FZ": "freezing", "DZ": "drizzle", "RA": "rain", "SN": "snow",
           "SG": "snow grains", "IC": "ice crystals", "PL": "ice pellets", "GR": "hail", "GS": "small hail",
           "UP": "unknown precipitation", "BR": "mist", "FG": "fog", "FU": "smoke", "VA": "volcanic ash",
           "DU": "dust", "SA": "sand", "HZ": "haze", "PY": "spray", "PO": "dust whirls", "SQ": "squalls",
           "FC": "funnel cloud", "SS": "sandstorm", "DS": "duststorm"}
COVER = {"FEW": "few (1-2 oktas)", "SCT": "scattered (3-4 oktas)", "BKN": "broken (5-7 oktas)",
         "OVC": "overcast (8 oktas)", "VV": "sky obscured (vertical visibility)"}


# --------------------------------------------------------------------------- #
# METAR / TAF
# --------------------------------------------------------------------------- #

_WIND = re.compile(r"^(VRB|\d{3})(\d{2,3})(?:G(\d{2,3}))?(KT|MPS|KMH)$")
_VAR = re.compile(r"^(\d{3})V(\d{3})$")
_CLOUD = re.compile(r"^(FEW|SCT|BKN|OVC|VV)(\d{3}|///)(CB|TCU|///)?$")
_TEMP = re.compile(r"^(M?\d{2})/(M?\d{2})?$")
_QNH = re.compile(r"^([QA])(\d{4})$")
_RVR = re.compile(r"^R(\d{2}[LCR]?)/([PM]?\d{4})(?:V([PM]?\d{4}))?(FT)?[UDN]?$")
_WX = re.compile(r"^(\+|-|VC)?((?:MI|BC|PR|DR|BL|SH|TS|FZ)?)((?:DZ|RA|SN|SG|IC|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|"
                 r"PY|PO|SQ|FC|SS|DS)+)?$")


def _speed_kt(value: str, unit: str) -> float:
    number = float(value)
    return number if unit == "KT" else number * 3600 / 1852 if unit == "MPS" else number / 1.852


def _temperature(text: str) -> float:
    return -float(text[1:]) if text.startswith("M") else float(text)


def _weather(token: str) -> str | None:
    match = _WX.match(token)
    if not match or not (match.group(2) or match.group(3)):
        return None
    intensity = {"+": "heavy ", "-": "light ", "VC": "in the vicinity: "}.get(match.group(1) or "", "")
    parts = [WEATHER[match.group(2)]] if match.group(2) else []
    codes = match.group(3) or ""
    parts += [WEATHER[codes[i:i + 2]] for i in range(0, len(codes), 2)]
    return (intensity + " ".join(parts)).strip()


def _groups(tokens: list[str], report: dict) -> list[str]:
    """Wind, visibility, RVR, weather, clouds, temperature, pressure from tokens; returns the unknown ones."""
    unknown = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if (m := _WIND.match(token)):
            report["wind"] = {"direction_deg": None if m.group(1) == "VRB" else int(m.group(1)),
                              "variable": m.group(1) == "VRB", "speed_kt": _speed_kt(m.group(2), m.group(4))}
            if m.group(3):
                report["wind"]["gust_kt"] = _speed_kt(m.group(3), m.group(4))
        elif (m := _VAR.match(token)) and "wind" in report:
            report["wind"]["varying_between_deg"] = [int(m.group(1)), int(m.group(2))]
        elif token == "CAVOK":
            report["visibility_m"] = 10000
            report["cavok"] = True
        elif re.fullmatch(r"\d{4}", token) and "visibility_m" not in report:
            report["visibility_m"] = 10000 if token == "9999" else int(token)
        elif re.fullmatch(r"\d{4}(?:N|NE|E|SE|S|SW|W|NW)", token):
            report.setdefault("minimum_visibility", []).append(token)
        elif re.fullmatch(r"(?:\d+ )?\d+(?:/\d+)?SM|P6SM|M1/4SM", token) or re.fullmatch(r"\d+/\d+SM", token):
            text = token.replace("SM", "").lstrip("PM")
            miles = float(eval_fraction(text))
            report["visibility_m"] = round(miles * 1609.344)
        elif re.fullmatch(r"\d", token) and i + 1 < len(tokens) and re.fullmatch(r"\d/\dSM", tokens[i + 1]):
            report["visibility_m"] = round((int(token) + float(eval_fraction(tokens[i + 1][:-2]))) * 1609.344)
            i += 1
        elif (m := _RVR.match(token)):
            report.setdefault("runway_visual_range", []).append({"runway": m.group(1), "value": m.group(2),
                                                                 "unit": "ft" if m.group(4) else "m"})
        elif (m := _CLOUD.match(token)):
            height = None if m.group(2) == "///" else int(m.group(2)) * 100
            report.setdefault("clouds", []).append({"cover": COVER[m.group(1)], "code": m.group(1),
                                                    "base_ft": height, "type": m.group(3) or ""})
        elif token in ("NSC", "NCD", "SKC", "CLR", "NSW"):
            report.setdefault("sky", []).append({"NSC": "no significant cloud", "NCD": "no cloud detected",
                                                 "SKC": "sky clear", "CLR": "clear below 12,000 ft",
                                                 "NSW": "no significant weather"}[token])
        elif (m := _TEMP.match(token)):
            report["temperature_c"] = _temperature(m.group(1))
            if m.group(2):
                report["dew_point_c"] = _temperature(m.group(2))
        elif (m := _QNH.match(token)):
            report["qnh_hpa"] = (int(m.group(2)) if m.group(1) == "Q" else round(int(m.group(2)) / 100 * 33.8639, 1))
        elif (text := _weather(token)):
            report.setdefault("weather", []).append(text)
        else:
            unknown.append(token)
        i += 1
    return unknown


def eval_fraction(text: str) -> float:
    if "/" in text:
        a, b = text.split("/", 1)
        return float(a) / float(b)
    return float(text)


def _derived(report: dict) -> None:
    ceilings = [c["base_ft"] for c in report.get("clouds", []) if c["code"] in ("BKN", "OVC", "VV")
                and c["base_ft"] is not None]
    if ceilings:
        report["ceiling_ft"] = min(ceilings)
    vis = report.get("visibility_m")
    if vis is not None:
        ceiling = report.get("ceiling_ft", 99_999)
        miles = vis / 1609.344
        if ceiling < 500 or miles < 1:
            category = "LIFR"
        elif ceiling < 1000 or miles < 3:
            category = "IFR"
        elif ceiling <= 3000 or miles <= 5:
            category = "MVFR"
        else:
            category = "VFR"
        report["flight_category_faa"] = category
    if "temperature_c" in report and "dew_point_c" in report:
        from engine.domains.humanities.geography.meteo import relative_humidity

        report["relative_humidity_pct"] = round(relative_humidity(report["temperature_c"], report["dew_point_c"]))
        spread = report["temperature_c"] - report["dew_point_c"]
        if spread <= 2:
            report["note"] = "temperature / dew point spread 2 °C or less: fog or low cloud likely"
        if report["temperature_c"] <= 5 and report.get("weather") and any("freezing" in w or "rain" in w
                                                                            for w in report["weather"]):
            report["icing_note"] = "precipitation near freezing: icing risk"


def decode_metar(text: str) -> dict:
    tokens = str(text).replace("=", " ").split()
    if not tokens:
        raise AeroError("empty METAR")
    report: dict[str, Any] = {"raw": " ".join(tokens)}
    if tokens[0] in ("METAR", "SPECI"):
        report["type"] = tokens.pop(0)
    if tokens and re.fullmatch(r"[A-Z][A-Z0-9]{3}", tokens[0]):
        report["station"] = tokens.pop(0)
    else:
        raise AeroError("METAR: the 4-letter ICAO station code is missing")
    if tokens and re.fullmatch(r"\d{6}Z", tokens[0]):
        stamp = tokens.pop(0)
        report["observed"] = {"day": int(stamp[:2]), "time_utc": f"{stamp[2:4]}:{stamp[4:6]}"}
    body, trend, remarks = [], [], []
    target = body
    for token in tokens:
        if token == "RMK":
            target = remarks
        elif token in ("NOSIG", "BECMG", "TEMPO") and target is body:
            target = trend
            trend.append(token)
        elif token in ("AUTO", "COR", "NIL"):
            report.setdefault("flags", []).append(token)
        else:
            target.append(token)
    unknown = _groups(body, report)
    if trend:
        report["trend"] = " ".join(trend)
    if remarks:
        report["remarks"] = " ".join(remarks)
    if unknown:
        report["not_decoded"] = unknown
    _derived(report)
    return report


def decode_taf(text: str) -> dict:
    tokens = str(text).replace("=", " ").split()
    if tokens and tokens[0] == "TAF":
        tokens.pop(0)
    report: dict[str, Any] = {"raw": " ".join(tokens)}
    while tokens and tokens[0] in ("AMD", "COR"):
        report.setdefault("flags", []).append(tokens.pop(0))
    if not tokens or not re.fullmatch(r"[A-Z][A-Z0-9]{3}", tokens[0]):
        raise AeroError("TAF: the 4-letter ICAO station code is missing")
    report["station"] = tokens.pop(0)
    if tokens and re.fullmatch(r"\d{6}Z", tokens[0]):
        stamp = tokens.pop(0)
        report["issued"] = {"day": int(stamp[:2]), "time_utc": f"{stamp[2:4]}:{stamp[4:6]}"}
    if tokens and re.fullmatch(r"\d{4}/\d{4}", tokens[0]):
        valid = tokens.pop(0)
        report["valid"] = {"from_day_hour": valid[:4], "to_day_hour": valid[5:]}
    periods: list[dict] = [{"change": "base", "tokens": []}]
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if re.fullmatch(r"FM\d{6}", token):
            periods.append({"change": "from", "time": token[2:], "tokens": []})
        elif token in ("BECMG", "TEMPO"):
            periods.append({"change": token.lower(), "tokens": []})
        elif re.fullmatch(r"PROB\d{2}", token):
            probability = int(token[4:])
            if i + 1 < len(tokens) and tokens[i + 1] == "TEMPO":
                i += 1
                periods.append({"change": "tempo", "probability_pct": probability, "tokens": []})
            else:
                periods.append({"change": "probable", "probability_pct": probability, "tokens": []})
        elif re.fullmatch(r"\d{4}/\d{4}", token) and periods[-1]["change"] != "base" and "period" not in periods[-1]:
            periods[-1]["period"] = token
        elif token == "RMK":
            break
        elif re.fullmatch(r"T[XN]M?\d{2}/\d{4}Z", token):
            report.setdefault("temperature_extremes", []).append(token)
        else:
            periods[-1]["tokens"].append(token)
        i += 1
    decoded = []
    for period in periods:
        group: dict[str, Any] = {k: v for k, v in period.items() if k != "tokens"}
        unknown = _groups(period["tokens"], group)
        _derived(group)
        if unknown:
            group["not_decoded"] = unknown
        decoded.append(group)
    report["periods"] = decoded
    return report
