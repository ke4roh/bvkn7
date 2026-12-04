#!/usr/bin/env python3
"""Describe BVKN7 stage and rainfall before/after the August 2025 storm."""

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "data/raw/bvkn7.csv"
RAIN = ROOT / "data/processed/bvkn7_aorc_hourly.csv"
OUT = ROOT / "data/processed/august_2025_change_diagnostics.json"


def main():
    stage = pd.read_csv(STAGE, parse_dates=["utc_valid"])
    stage = stage.set_index("utc_valid")["HGIRRZZ"]
    stage.index = stage.index.tz_localize("UTC")
    stage = stage.resample("1h").agg(["median", "min", "max", "count"])
    rain = pd.read_csv(RAIN, parse_dates=["utc_valid"]).set_index("utc_valid")
    rain["precip_mm"] = pd.to_numeric(rain["precip_mm"], errors="coerce")
    rain = rain["precip_mm"].resample("1h").sum(min_count=1)
    daily = pd.DataFrame({"stage_median_ft": stage["median"].resample("1D").median(),
                          "stage_min_ft": stage["min"].resample("1D").min(),
                          "stage_max_ft": stage["max"].resample("1D").max(),
                          "stage_coverage_hours": stage["count"].resample("1D").count(),
                          "aorc_rain_mm": rain.resample("1D").sum(min_count=1)})

    event_start = pd.Timestamp("2025-08-06", tz="UTC")
    event_end = pd.Timestamp("2025-08-14", tz="UTC")
    windows = {
        "pre_28d": (event_start - pd.Timedelta(days=28), event_start),
        "post_1_7d": (event_end, event_end + pd.Timedelta(days=7)),
        "post_8_28d": (event_end + pd.Timedelta(days=7), event_end + pd.Timedelta(days=28)),
        "post_29_56d": (event_end + pd.Timedelta(days=28), event_end + pd.Timedelta(days=56)),
    }
    stats = {}
    for name, (start, end) in windows.items():
        subset = daily.loc[(daily.index >= start) & (daily.index < end)]
        stats[name] = {
            "start_utc": start.isoformat(), "end_utc_exclusive": end.isoformat(),
            "days": int(subset["stage_median_ft"].notna().sum()),
            "median_daily_stage_ft": round(float(subset["stage_median_ft"].median()), 3),
            "median_daily_min_stage_ft": round(float(subset["stage_min_ft"].median()), 3),
            "median_daily_max_stage_ft": round(float(subset["stage_max_ft"].median()), 3),
            "total_aorc_rain_mm": round(float(subset["aorc_rain_mm"].sum()), 1),
        }
    peak = stage.loc["2025-08-05":"2025-08-14", "max"].idxmax()
    pre_min = stage.loc[peak - pd.Timedelta(days=2):peak, "min"].min()
    following = stage.loc[peak:peak + pd.Timedelta(days=30), "min"]
    near_baseline = following[following <= pre_min + 0.2]
    stats["storm"] = {
        "peak_hour_utc": peak.isoformat(), "peak_stage_ft": round(float(stage.loc[peak, "max"]), 3),
        "minimum_in_previous_48h_ft": round(float(pre_min), 3),
        "first_hour_with_hourly_min_within_0_2ft_of_pre_storm_min_within_30d":
            near_baseline.index[0].isoformat() if len(near_baseline) else None,
        "event_rain_aug06_aug13_mm": round(float(daily.loc["2025-08-06":"2025-08-13", "aorc_rain_mm"].sum()), 1),
    }
    result = {
        "interpretation": "Descriptive screening only. A persistent stage shift is not proof of channel change; gauge datum, reporting, rainfall error, and antecedent wetness remain alternatives.",
        "stage_units": "ft", "rain_product": "AORC retrospective hourly analysis, mm; not an as-issued operational rain input",
        "windows": stats,
    }
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    daily.loc["2025-07-01":"2025-10-10"].to_csv(ROOT / "data/processed/august_2025_daily.csv", index_label="date_utc")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
