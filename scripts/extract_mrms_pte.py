#!/usr/bin/env python3
"""Extract catchment-weighted hourly MRMS QPE from NOAA's PTE parquet archive."""

import argparse
import csv
import json
from datetime import date, datetime, time
from pathlib import Path

import polars as pl
from pyproj import Transformer
from shapely import transform as shapely_transform
from shapely.geometry import box, shape


ROOT = Path(__file__).resolve().parents[1]
WATERSHED = ROOT / "data/processed/bvkn7_watershed.geojson"
OUTPUT = ROOT / "data/processed/bvkn7_mrms_hourly.csv"
BUCKET = "s3://noaa-mrms-parquet-pds/v2/compacted/MultiSensor_QPE_01H_Pass2_00.00"
GRID_DEGREES = 0.01
TRANSFORMER = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)


def project_coordinates(coordinates):
    x, y = TRANSFORMER.transform(coordinates[:, 0], coordinates[:, 1])
    import numpy as np

    return np.column_stack((x, y))


def weighted_cells(watershed, coordinates):
    projected_watershed = shapely_transform(watershed, project_coordinates)
    weights = []
    for latitude, longitude in coordinates:
        cell = box(
            longitude - GRID_DEGREES / 2,
            latitude - GRID_DEGREES / 2,
            longitude + GRID_DEGREES / 2,
            latitude + GRID_DEGREES / 2,
        )
        area_m2 = shapely_transform(cell, project_coordinates).intersection(
            projected_watershed
        ).area
        if area_m2 > 0:
            weights.append(
                {"latitude": latitude, "longitude": longitude, "area_weight": area_m2}
            )
    if not weights:
        raise ValueError("No MRMS PTE grid cells intersect the watershed")
    return weights


def year_frame(year, start, end, bounds):
    min_lon, min_lat, max_lon, max_lat = bounds
    path = f"{BUCKET}/state=North Carolina/year={year}/*.parquet"
    source = pl.scan_parquet(
        path,
        storage_options={"skip_signature": "true", "region": "us-east-1"},
        hive_partitioning=True,
    )
    start_dt = datetime.combine(start, time.min)
    end_dt = datetime.combine(end, time.max)
    return (
        source.filter(
            pl.col("datetime").is_between(start_dt, end_dt)
            & pl.col("latitude").is_between(min_lat - GRID_DEGREES, max_lat + GRID_DEGREES)
            & pl.col("longitude").is_between(min_lon - GRID_DEGREES, max_lon + GRID_DEGREES)
        )
        .select("datetime", "latitude", "longitude", "observation")
        .collect(engine="streaming")
    )


def extract(start, end):
    watershed_geojson = json.loads(WATERSHED.read_text())
    watershed = shape(watershed_geojson["features"][0]["geometry"])
    rows = []
    for year in range(start.year, end.year + 1):
        year_start = max(start, date(year, 1, 1))
        year_end = min(end, date(year, 12, 31))
        frame = year_frame(year, year_start, year_end, watershed.bounds)
        if frame.is_empty():
            print(f"No MRMS PTE rows found for {year}")
            continue

        coordinates = frame.select("latitude", "longitude").unique().sort(
            "latitude", "longitude"
        ).iter_rows()
        weights = weighted_cells(watershed, list(coordinates))
        weight_frame = pl.DataFrame(weights)
        joined = frame.join(weight_frame, on=["latitude", "longitude"], how="inner")
        hourly = (
            joined.group_by("datetime")
            .agg(
                (pl.col("observation") * pl.col("area_weight")).sum().alias("weighted_inches"),
                pl.col("area_weight").sum().alias("valid_area"),
            )
            .sort("datetime")
            .with_columns(
                (pl.col("weighted_inches") / pl.col("valid_area") * 25.4).alias("precip_mm"),
                (pl.col("valid_area") / weights_total(weights)).alias("area_coverage"),
            )
        )
        for row in hourly.iter_rows(named=True):
            coverage = float(row["area_coverage"] or 0)
            value = row["precip_mm"]
            rows.append(
                {
                    "utc_valid": row["datetime"].isoformat(timespec="seconds") + "Z",
                    "precip_mm": "" if coverage < 0.8 or value is None else f"{value:.4f}",
                    "area_coverage": f"{coverage:.5f}",
                    "source": "NOAA PTE MRMS QPE Pass 2 v2 (hour ending at valid time)",
                }
            )
        print(f"Extracted {year}: {len(rows):,} cumulative catchment-hour rows")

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
    print(f"Missing or low-coverage hours: {sum(not row['precip_mm'] for row in rows):,}")


def weights_total(weights):
    return sum(row["area_weight"] for row in weights)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2022-10-24")
    parser.add_argument("--end", default="2026-12-03")
    args = parser.parse_args()
    extract(date.fromisoformat(args.start), date.fromisoformat(args.end))


if __name__ == "__main__":
    main()
