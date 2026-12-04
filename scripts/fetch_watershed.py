#!/usr/bin/env python3
"""Fetch the USGS StreamStats watershed for the supplied BVKN7 location."""

import json
from pathlib import Path
from urllib.request import urlopen

from pyproj import Geod


ROOT = Path(__file__).resolve().parents[1]
LAT = 35.730053
LON = -78.894630
URL = (
    "https://streamstats.usgs.gov/ss-delineate/v1/delineate/sshydro/NC"
    f"?lat={LAT}&lon={LON}"
)
RAW = ROOT / "data/raw/streamstats_bvkn7.json"
OUTPUT = ROOT / "data/processed/bvkn7_watershed.geojson"


def main():
    with urlopen(URL, timeout=90) as response:
        result = json.load(response)
    RAW.parent.mkdir(parents=True, exist_ok=True)
    RAW.write_text(json.dumps(result, indent=2) + "\n")

    groups = result["bcrequest"]["wsresp"]["featurecollection"][0]
    point_group = next(g for g in groups if g["name"] == "globalwatershedpoint")
    watershed_group = next(g for g in groups if g["name"] == "globalwatershed")
    snapped_point = point_group["feature"]["features"][0]
    watershed = next(
        feature
        for feature in watershed_group["feature"]["features"]
        if feature["properties"].get("GlobalWshd") == 1
    )

    ring = watershed["geometry"]["coordinates"][0]
    area_m2, _ = Geod(ellps="WGS84").polygon_area_perimeter(
        [point[0] for point in ring], [point[1] for point in ring]
    )
    watershed["properties"].update(
        {
            "station": "BVKN7",
            "site": "Beaver Creek at Kelly Rd",
            "source": "USGS StreamStats North Carolina",
            "request_latitude": LAT,
            "request_longitude": LON,
            "snapped_point": snapped_point["geometry"]["coordinates"],
            "huc8": snapped_point["properties"]["HUCID"],
            "area_sq_miles_geodesic": round(abs(area_m2) / 2_589_988.110336, 4),
            "area_sq_km_geodesic": round(abs(area_m2) / 1_000_000, 4),
        }
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(
            {"type": "FeatureCollection", "name": "BVKN7 upstream watershed", "features": [watershed]},
            separators=(",", ":"),
        )
        + "\n"
    )
    print(
        f"Wrote {OUTPUT.relative_to(ROOT)}; "
        f"area={watershed['properties']['area_sq_miles_geodesic']} sq mi; "
        f"HUC8={watershed['properties']['huc8']}"
    )


if __name__ == "__main__":
    main()
