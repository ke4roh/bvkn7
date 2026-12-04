#!/usr/bin/env python3
"""Download the complete BVKN7 IEM stage archive as a normalized CSV."""

import csv
from datetime import datetime, timezone
from io import StringIO
import os
from pathlib import Path
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/raw/bvkn7.csv"
START = "2022-10-24T00:00Z"
ENDPOINT = "https://mesonet.agron.iastate.edu/cgi-bin/request/hads.py"


def fetch_csv() -> list[dict[str, str]]:
    today = datetime.now(timezone.utc).date()
    params = {
        "stations": "BVKN7",
        "network": "NC_DCP",
        "sts": START,
        "ets": f"{today.isoformat()}T23:59Z",
        "what": "txt",
        "delim": "comma",
    }
    request = Request(
        f"{ENDPOINT}?{urlencode(params)}",
        headers={"User-Agent": "creek-level-training-data/1.0"},
    )
    with urlopen(request, timeout=120) as response:
        payload = response.read().decode("utf-8-sig")
    reader = csv.DictReader(StringIO(payload))
    required = {"station", "utc_valid", "HGIRRZZ"}
    if not reader.fieldnames or not required.issubset(reader.fieldnames):
        raise RuntimeError(f"Unexpected IEM CSV columns: {reader.fieldnames!r}")
    rows = [row for row in reader if row.get("station", "").strip().upper() == "BVKN7"]
    if not rows:
        raise RuntimeError("IEM returned no BVKN7 observations; existing archive was not changed")
    for row in rows:
        datetime.fromisoformat(row["utc_valid"])
        float(row["HGIRRZZ"])
    return rows


def main() -> None:
    rows = fetch_csv()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="bvkn7-", suffix=".csv", dir=OUTPUT.parent)
    try:
        with os.fdopen(fd, "w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["station", "utc_valid", "HGIRRZZ"])
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp_name, OUTPUT)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    print(
        f"Wrote {OUTPUT.relative_to(ROOT)}: {len(rows):,} observations, "
        f"{rows[0]['utc_valid']} through {rows[-1]['utc_valid']}"
    )


if __name__ == "__main__":
    main()
