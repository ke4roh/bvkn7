#!/usr/bin/env python3
"""Build operationally aligned examples at several HRRR availability delays."""

from pathlib import Path

import numpy as np
import pandas as pd

from build_hrrr_training_table import nearest, observation_age_minutes, observed_window

ROOT = Path(__file__).resolve().parents[1]
STAGE_PATH = ROOT / "data/raw/bvkn7.csv"
FORECAST_PATH = ROOT / "data/processed/bvkn7_hrrr_selected_cycles.csv"
OUTPUT_PATH = ROOT / "data/processed/bvkn7_hrrr_training_rows_offsets.csv"
SNAPSHOT_OFFSETS = (3, 6, 9, 12)


def main():
    stage_df = pd.read_csv(STAGE_PATH, parse_dates=["utc_valid"])
    stage_df["utc_valid"] = pd.to_datetime(stage_df.utc_valid, utc=True)
    stage = stage_df.set_index("utc_valid").HGIRRZZ.sort_index()
    forecast = pd.read_csv(FORECAST_PATH)
    forecast["init_utc"] = pd.to_datetime(forecast.init_utc, utc=True)
    forecast["valid_utc"] = pd.to_datetime(forecast.valid_utc, utc=True)
    forecast["precip_mm"] = pd.to_numeric(forecast.precip_mm, errors="coerce")
    rows = []
    for init, cycle in forecast.groupby("init_utc", sort=True):
        cycle = cycle.assign(fh=cycle.forecast_hour.str.extract(r"(\d+)")[0].astype(int))
        rain_by_hour = cycle.set_index("fh").precip_mm
        for offset in SNAPSHOT_OFFSETS:
            origin = init + pd.Timedelta(hours=offset)
            stage_lags = {
                m: nearest(stage, origin - pd.Timedelta(minutes=m),
                           tolerance="3min" if m in (0, 5, 15, 30) else "8min")
                for m in (0, 5, 15, 30, 60, 180, 360, 720, 1440)
            }
            lags = {h: stage_lags[h * 60] for h in (0, 1, 3, 6, 12, 24)}
            stage_features = {}
            for minutes in (5, 15, 30, 60, 180, 360, 720, 1440):
                prev = stage_lags[minutes]
                delta = lags[0] - prev if np.isfinite(lags[0]) and np.isfinite(prev) else np.nan
                stage_features[f"stage_delta_{minutes}m_ft"] = delta
                stage_features[f"stage_slope_{minutes}m_ft_per_hr"] = delta / (minutes / 60) if np.isfinite(delta) else np.nan
            short, middle = stage_features["stage_slope_5m_ft_per_hr"], stage_features["stage_slope_15m_ft_per_hr"]
            stage_features["stage_curvature_5_15m"] = middle - short if np.isfinite(middle) and np.isfinite(short) else np.nan
            stage_features["stage_age_minutes"] = observation_age_minutes(stage, origin)
            for hours in (3, 6, 12, 24):
                lo, hi, coverage = observed_window(stage, origin, hours)
                stage_features[f"stage_min_{hours}h_ft"] = lo
                stage_features[f"stage_max_{hours}h_ft"] = hi
                stage_features[f"stage_coverage_{hours}h"] = coverage
            doy = origin.day_of_year
            common = {
                "stage_t0_ft": lags[0], "stage_t1_ft": lags[1], "stage_t3_ft": lags[3],
                "stage_t6_ft": lags[6], "stage_t12_ft": lags[12], "stage_t24_ft": lags[24],
                **stage_features,
                "season_sin": np.sin(2 * np.pi * (doy - 1) / 365.25),
                "season_cos": np.cos(2 * np.pi * (doy - 1) / 365.25),
                "hour_sin": np.sin(2 * np.pi * origin.hour / 24),
                "hour_cos": np.cos(2 * np.pi * origin.hour / 24),
            }
            buckets = (("forecast_1_3h_mm", 1, 3), ("forecast_4_6h_mm", 4, 6),
                       ("forecast_7_12h_mm", 7, 12), ("forecast_13_24h_mm", 13, 24),
                       ("forecast_25_36h_mm", 25, 36), ("forecast_37_45h_mm", 37, 45))
            max_lead = 48 - offset
            for lead in range(1, max_lead + 1):
                future_hours = list(range(offset + 1, offset + lead + 1))
                amounts = np.array([rain_by_hour.get(hour, np.nan) for hour in future_hours], dtype=float)
                rain_features = {}
                for name, lo, hi in buckets:
                    selected = [rain_by_hour.get(offset + hour, np.nan)
                                for hour in range(lo, min(hi, lead) + 1)] if lead >= lo else []
                    rain_features[name] = float(np.sum(selected)) if selected and np.isfinite(selected).all() else 0.0 if not selected else np.nan
                rain_features["forecast_cumulative_mm"] = float(np.sum(amounts)) if np.isfinite(amounts).all() else np.nan
                rain_features["forecast_max_1h_mm"] = float(np.max(amounts)) if np.isfinite(amounts).all() else np.nan
                rain_features["forecast_wet_hours_gt1mm"] = float(np.sum(amounts > 1.0)) if np.isfinite(amounts).all() else np.nan
                target_time = origin + pd.Timedelta(hours=lead)
                target = nearest(stage, target_time)
                if not np.isfinite(target):
                    continue
                rows.append({
                    "init_utc": init.isoformat(), "origin_utc": origin.isoformat(),
                    "target_utc": target_time.isoformat(), "snapshot_offset_hours": offset,
                    "lead_hours": lead, "target_stage_ft": target,
                    **common, **rain_features,
                })
    result = pd.DataFrame(rows)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(OUTPUT_PATH, index=False)
    print(f"Wrote {len(result):,} rows across {len(SNAPSHOT_OFFSETS)} snapshot delays to {OUTPUT_PATH.relative_to(ROOT)}")
    print(f"Unique origins: {result.origin_utc.nunique():,}; lead range: {result.lead_hours.min()}–{result.lead_hours.max()} h")


if __name__ == "__main__":
    main()
