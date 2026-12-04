#!/usr/bin/env python3
"""Extract catchment-mean HRRR hourly precipitation for 00/06/12/18Z cycles."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import s3fs
import xarray as xr
from pyproj import CRS, Transformer
from shapely import transform as shapely_transform
from shapely.geometry import box, shape

ROOT = Path(__file__).resolve().parents[1]
WATERSHED = ROOT / "data/processed/bvkn7_watershed.geojson"
OUTPUT = ROOT / "data/processed/bvkn7_hrrr_hourly.csv"
BUCKET = "s3://hrrrzarr/sfc"
CRS_HRRR = CRS.from_proj4(
    "+proj=lcc +lat_0=38.5 +lon_0=-97.5 +lat_1=38.5 +lat_2=38.5 "
    "+a=6371229 +b=6371229 +units=m +no_defs"
)
TO_HRRR = Transformer.from_crs("EPSG:4326", CRS_HRRR, always_xy=True)


def projected(coords):
    x, y = TO_HRRR.transform(coords[:, 0], coords[:, 1])
    return np.column_stack((x, y))


def extract_cycle(fs, watershed, init):
    stamp = init.strftime("%Y%m%d_%Hz")
    store = f"{BUCKET}/{init:%Y%m%d}/{stamp}_fcst.zarr"
    if not fs.exists(store.removeprefix("s3://") + "/.zmetadata"):
        return []
    group = "surface/APCP_1hr_acc_fcst"
    try:
        axes = xr.open_zarr(store, group=group, storage_options={"anon": True}, consolidated=True, chunks=None)
        x = axes["projection_x_coordinate"].values
        y = axes["projection_y_coordinate"].values
        poly = shapely_transform(watershed, projected)
        xmin, ymin, xmax, ymax = poly.bounds
        dx, dy = float(np.median(np.diff(x))), float(np.median(np.diff(y)))
        ix0 = max(0, int(np.searchsorted(x, xmin) - 2))
        ix1 = min(len(x), int(np.searchsorted(x, xmax) + 2))
        iy0 = max(0, int(np.searchsorted(y, ymin) - 2))
        iy1 = min(len(y), int(np.searchsorted(y, ymax) + 2))
        weights = np.zeros((iy1 - iy0, ix1 - ix0), dtype="float64")
        for iy, cy in enumerate(y[iy0:iy1]):
            for ix, cx in enumerate(x[ix0:ix1]):
                weights[iy, ix] = box(cx-dx/2, cy-dy/2, cx+dx/2, cy+dy/2).intersection(poly).area
        axes.close()
        if weights.sum() <= 0:
            return []
        data = xr.open_zarr(
            store, group=f"{group}/surface", storage_options={"anon": True},
            consolidated=True, chunks=None,
        )
        var = data["APCP_1hr_acc_fcst"]
        dims = var.dims
        ydim = next(d for d in dims if "y" in d.lower())
        xdim = next(d for d in dims if "x" in d.lower())
        subset = var.isel({ydim: slice(iy0, iy1), xdim: slice(ix0, ix1)})
        vals = np.asarray(subset.values, dtype="float64")
        data.close()
        if vals.ndim != 3 or vals.shape[0] < 48:
            return []
        valid = np.isfinite(vals)
        area = np.where(valid, weights[None, :, :], 0)
        mm = np.divide(
            np.nansum(vals * weights[None, :, :], axis=(1, 2)),
            area.sum(axis=(1, 2)), out=np.full(vals.shape[0], np.nan),
            where=area.sum(axis=(1, 2)) > 0,
        )
        return [
            {"init_utc": init.isoformat(), "forecast_hour": f"F{i+1:02d}",
             "valid_utc": (init + timedelta(hours=i+1)).isoformat(),
             "precip_mm": "" if not np.isfinite(v) else f"{v:.4f}",
             "source": "NOAA HRRR APCP_1hr_acc_fcst"}
            for i, v in enumerate(mm[:48])
        ]
    except Exception as exc:
        print(f"Skip {init:%Y-%m-%dT%H}: {type(exc).__name__}: {exc}")
        return []


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2025-01-01")
    parser.add_argument("--end", default="2025-12-31")
    parser.add_argument("--events-only", action="store_true", help="extract Aug 2025 storm window only")
    parser.add_argument("--dates-file", type=Path, help="newline-separated dates; fetches selected cycle dates only")
    parser.add_argument("--output", default=str(OUTPUT), help="CSV output path")
    args = parser.parse_args()
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    watershed = shape(json.loads(WATERSHED.read_text())["features"][0]["geometry"])
    fs = s3fs.S3FileSystem(anon=True)
    if args.dates_file:
        dates = sorted({date.fromisoformat(line.strip()) for line in args.dates_file.read_text().splitlines() if line.strip()})
    else:
        dates = []
        day = start
        while day <= end:
            if not args.events_only or day.month == 8 and 1 <= day.day <= 15:
                dates.append(day)
            day += timedelta(days=1)
    cycles = [datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc)
              for d in dates for hour in (0, 6, 12, 18)]
    rows = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(extract_cycle, fs, watershed, init): init for init in cycles}
        for count, future in enumerate(as_completed(futures), 1):
            rows.extend(future.result())
            if count % 20 == 0 or count == len(futures):
                print(f"Fetched {count}/{len(futures)} cycles: {len(rows):,} forecast-hour rows", flush=True)
    rows.sort(key=lambda row: (row["init_utc"], row["forecast_hour"]))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    output = Path(args.output)
    with output.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["init_utc", "forecast_hour", "valid_utc", "precip_mm", "source"])
        writer.writeheader(); writer.writerows(rows)
    try:
        label = output.relative_to(ROOT)
    except ValueError:
        label = output
    print(f"Wrote {label}: {len(rows):,} rows", flush=True)


if __name__ == "__main__":
    main()
