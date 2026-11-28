"""
Public statistics from the Eurostat dissemination API (JSON-stat 2.0, no account, no key) for market sizing:
population, households, enterprises, GDP, prices, e-commerce use, tourism, by country or NUTS region.

data_url() builds the request (dataset code + dimension filters, e.g. geo=IT, sex=T, age=TOTAL, time=2024 or the
last N periods); parse() turns the JSON-stat answer into flat rows with the code and label of every dimension.
The network call is made by the tool after the online use is declared (engine/domains/framework/online.py); the rows
cite the dataset, its label and its update date. ISTAT tables are read as the files the user downloads.
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

from engine.domains.professional.business import BusinessError

BASE_URL = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
BROWSER_URL = "https://ec.europa.eu/eurostat/databrowser/view/{code}/default/table"
DATASET = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,59}$")
DIMENSION = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
CODE = re.compile(r"^[A-Za-z0-9_.\-]{1,40}$")
MAX_ROWS = 500
MAX_BYTES = 8 * 1024 * 1024
USER_AGENT = "CarlEgid/1.0 (local assistant; business agent statistics)"
# A few datasets useful for market sizing (the full catalogue is in the Eurostat data browser)
KNOWN = {
    "demo_pjan": "population on 1 January by age and sex (countries)",
    "demo_r_pjanaggr3": "population on 1 January by broad age group and sex (NUTS regions)",
    "nama_10_gdp": "GDP and main components (countries)",
    "prc_hicp_manr": "HICP inflation, monthly annual rate of change",
    "isoc_ec_ibuy": "internet purchases by individuals",
    "tour_occ_nim": "nights spent at tourist accommodation, monthly",
}


def data_url(dataset: str, filters: dict | None = None, last_periods: int | None = None, language: str = "EN") -> str:
    code = str(dataset or "").strip()
    if not DATASET.match(code):
        raise BusinessError(f"dataset {dataset!r}: a Eurostat dataset code such as demo_pjan")
    params: list[tuple[str, str]] = [("format", "JSON"), ("lang", language if language in ("EN", "FR", "DE") else "EN")]
    for dimension, values in (filters or {}).items():
        if not DIMENSION.match(str(dimension)):
            raise BusinessError(f"filter {dimension!r}: a dimension name such as geo, time, sex, age, unit")
        for value in values if isinstance(values, list) else [values]:
            if not CODE.match(str(value)):
                raise BusinessError(f"filter {dimension}={value!r}: a code such as IT, ITI1, T, TOTAL, 2024")
            params.append((str(dimension), str(value)))
    if last_periods:
        count = int(last_periods)
        if not 1 <= count <= 50:
            raise BusinessError("last_periods must be between 1 and 50")
        params.append(("lastTimePeriod", str(count)))
    return BASE_URL + code + "?" + urlencode(params)


def parse(data: dict, dataset: str = "") -> dict:
    """JSON-stat 2.0 -> {label, updated, dimensions, rows [{<dim>: code, <dim>_label: label, value}], source}."""
    if not isinstance(data, dict):
        raise BusinessError("the answer is not a JSON-stat dataset")
    if data.get("error"):
        error = data["error"]
        text = error.get("label") if isinstance(error, dict) else error
        if isinstance(error, list) and error:
            text = error[0].get("label") if isinstance(error[0], dict) else error[0]
        raise BusinessError(f"Eurostat answered: {text}")
    ids, sizes, dimensions = data.get("id"), data.get("size"), data.get("dimension")
    if not isinstance(ids, list) or not isinstance(sizes, list) or not isinstance(dimensions, dict) or \
            len(ids) != len(sizes):
        raise BusinessError("the answer is not a JSON-stat 2.0 dataset")
    codes = []
    for dim in ids:
        category = (dimensions.get(dim) or {}).get("category") or {}
        index = category.get("index") or {}
        if isinstance(index, list):
            ordered = list(index)
        else:
            ordered = [code for code, _ in sorted(index.items(), key=lambda item: item[1])]
        labels = category.get("label") or {}
        codes.append([(code, str(labels.get(code, code))) for code in ordered])
    values = data.get("value")
    if isinstance(values, list):
        cells = [(i, v) for i, v in enumerate(values) if v is not None]
    elif isinstance(values, dict):
        cells = sorted((int(k), v) for k, v in values.items() if v is not None)
    else:
        cells = []
    strides = [1] * len(sizes)
    for position in range(len(sizes) - 2, -1, -1):
        strides[position] = strides[position + 1] * int(sizes[position + 1])
    status = data.get("status") if isinstance(data.get("status"), dict) else {}
    rows = []
    for flat, value in cells[:MAX_ROWS]:
        row: dict = {}
        for position, dim in enumerate(ids):
            offset = (flat // strides[position]) % int(sizes[position])
            code, label = codes[position][offset] if offset < len(codes[position]) else (str(offset), str(offset))
            row[dim] = code
            if label != code:
                row[f"{dim}_label"] = label
        row["value"] = value
        if str(flat) in status:
            row["flag"] = status[str(flat)]
        rows.append(row)
    return {"dataset": dataset, "label": data.get("label", ""), "updated": data.get("updated", ""),
            "dimensions": {dim: len(codes[i]) for i, dim in enumerate(ids)}, "rows": rows,
            "truncated": len(cells) > MAX_ROWS,
            "source": f"Eurostat, {dataset} ({BROWSER_URL.format(code=dataset)})"}
