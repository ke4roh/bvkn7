#!/usr/bin/env python3
"""Extract catchment-weighted hourly AORC precipitation for BVKN7."""

import argparse
import csv
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import s3fs
import xarray as xr
from pyproj import Transformer
from shapely import transform as shapely_transform
from shapely.geometry import box, shape


ROOT = Path(__file__).resolve().parents[1]
WATERSHED = ROOT / "data/processed/bvkn7_watershed.geojson"
OUTPUT = ROOT / "data/processed/bvkn7_aorc_hourly.csv"
BASE_URL = "s3://noaa-nws-aorc-v1-1-1km"
TRANSFORMER = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)


def project_coordinates(coordinates):
    x, y = TRANSFORMER.transform(coordinates[:, 0], coordinates[:, 1])
    return np.column_stack((x, y))


def cell_weights(ds, watershed):
    min_lon, min_lat, max_lon, max_lat = watershed.bounds
    latitudes = ds.latitude.values
    longitudes = ds.longitude.values
    dy = float(np.median(np.diff(latitudes)))
    dx = float(np.median(np.diff(longitudes)))
    pad = max(abs(dx), abs(dy)) / 2
    regional = ds.sel(
        latitude=slice(min_lat - pad, max_lat + pad),
        longitude=slice(min_lon - pad, max_lon + pad),
    )
    latitudes = regional.latitude.values
    longitudes = regional.longitude.values
    projected_watershed = shapely_transform(watershed, project_coordinates)
    weights = np.zeros((len(latitudes), len(longitudes)), dtype=np.float64)
    for i, lat in enumerate(latitudes):
        for j, lon in enumerate(longitudes):
            cell = box(lon - dx / 2, lat - dy / 2, lon + dx / 2, lat + dy / 2)
            area = shapely_transform(cell, project_coordinates).intersection(projected_watershed).area
            if area > 0:
                weights[i, j] = area
    return regional, weights


def load_watershed():
    data = json.loads(WATERSHED.read_text())
    return shape(data["features"][0]["geometry"])


def extract(start, end):
    watershed = load_watershed()
    rows = []
    fs = s3fs.S3FileSystem(anon=True)
    year = start.year
    while year <= end.year:
        metadata_key = f"noaa-nws-aorc-v1-1-1km/{year}.zarr/.zmetadata"
        if not fs.exists(metadata_key):
            print(f"AORC {year} store is not published; stopping at {year - 1}")
            break
        url = f"{BASE_URL}/{year}.zarr"
        with xr.open_zarr(
            url, storage_options={"anon": True}, consolidated=True, chunks=None
        ) as ds:
            regional, weights = cell_weights(ds, watershed)
            times = regional.time
            year_start = np.datetime64(max(start, date(year, 1, 1)))
            year_end = np.datetime64(min(end, date(year, 12, 31))) + np.timedelta64(23, "h")
            precip = regional["APCP_surface"].sel(time=slice(year_start, year_end))
            values = precip.values
            timestamps = precip.time.values
            valid_area = np.isfinite(values)
            weighted_area = np.where(valid_area, weights[None, :, :], 0)
            covered = weighted_area.sum(axis=(1, 2))
            totals = np.nansum(values * weights[None, :, :], axis=(1, 2))
            basin_mean = np.divide(
                totals,
                covered,
                out=np.full_like(totals, np.nan, dtype=np.float64),
                where=covered > 0,
            )
            area_fraction = covered / weights.sum()
            rows.extend(
                {
                    "utc_valid": np.datetime_as_string(stamp, unit="m") + ":00Z",
                    "precip_mm": (
                        "" if fraction < 0.8 or not np.isfinite(value) else f"{value:.4f}"
                    ),
                    "area_coverage": f"{fraction:.5f}",
                    "source": "AORC v1.1 APCP_surface (hour ending at valid time)",
                }
                for stamp, value, fraction in zip(timestamps, basin_mean, area_fraction)
            )
        print(f"Extracted {year}: {len(rows):,} cumulative hourly rows")
        year += 1

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=["utc_valid", "precip_mm", "area_coverage", "source"]
        )
        writer.writeheader()
        writer.writerows(rows)
    first = rows[0]["utc_valid"] if rows else "none"
    last = rows[-1]["utc_valid"] if rows else "none"
    print(f"Wrote {OUTPUT.relative_to(ROOT)} ({len(rows):,} hours; {first} through {last})")
    print(f"Missing or low-coverage precipitation hours: {sum(not row['precip_mm'] for row in rows):,}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2022-10-24")
    parser.add_argument("--end", default=None, help="defaults to ten days before today UTC")
    args = parser.parse_args()
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end) if args.end else datetime.now(timezone.utc).date() - timedelta(days=10)
    extract(start, end)


if __name__ == "__main__":
    main()
