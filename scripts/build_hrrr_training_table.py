#!/usr/bin/env python3
"""Join archived HRRR rainfall, observed antecedent rain, and BVKN7 stage."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
STAGE_PATH = ROOT / "data/raw/bvkn7.csv"
RAIN_PATH = ROOT / "data/processed/bvkn7_aorc_hourly.csv"
FORECAST_PATH = ROOT / "data/processed/bvkn7_hrrr_selected_cycles.csv"
OUTPUT_PATH = ROOT / "data/processed/bvkn7_hrrr_training_rows_selected.csv"


def nearest(series, when, tolerance="8min"):
    series = series.dropna()
    if series.empty:
        return np.nan
    idx = series.index.get_indexer([when], method="nearest", tolerance=pd.Timedelta(tolerance))[0]
    return np.nan if idx < 0 else float(series.iloc[idx])


def observation_age_minutes(series, when, tolerance="8min"):
    idx = series.index.get_indexer([when], method="nearest", tolerance=pd.Timedelta(tolerance))[0]
    return np.nan if idx < 0 else abs((series.index[idx] - when).total_seconds()) / 60


def observed_window(series, end, hours):
    start = end - pd.Timedelta(hours=hours)
    values = series.loc[start:end].dropna()
    expected = hours * 12 + 1
    coverage = len(values) / expected
    if coverage < 0.8:
        return np.nan, np.nan, coverage
    return float(values.min()), float(values.max()), coverage


def rain_sum(rain, end, hours):
    values = rain.loc[(rain.index > end - pd.Timedelta(hours=hours)) & (rain.index <= end)]
    if len(values) < hours or values.isna().any():
        return np.nan
    return float(values.sum())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--forecast", type=Path, default=FORECAST_PATH)
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args()

    stage_df = pd.read_csv(STAGE_PATH, parse_dates=["utc_valid"])
    stage_df["utc_valid"] = stage_df["utc_valid"].dt.tz_localize("UTC")
    stage = stage_df.set_index("utc_valid")["HGIRRZZ"].sort_index()
    rain_df = pd.read_csv(RAIN_PATH, parse_dates=["utc_valid"])
    rain_df["utc_valid"] = pd.to_datetime(rain_df["utc_valid"], utc=True)
    rain_df["precip_mm"] = pd.to_numeric(rain_df["precip_mm"], errors="coerce")
    rain = rain_df.set_index("utc_valid")["precip_mm"].sort_index().asfreq("1h")
    forecast = pd.read_csv(args.forecast)
    forecast["init_utc"] = pd.to_datetime(forecast["init_utc"], utc=True)
    forecast["valid_utc"] = pd.to_datetime(forecast["valid_utc"], utc=True)
    forecast["precip_mm"] = pd.to_numeric(forecast["precip_mm"], errors="coerce")
    rows = []
    for init, cycle in forecast.groupby("init_utc", sort=True):
        origin = init + pd.Timedelta(hours=3)
        values = cycle.set_index("forecast_hour")["precip_mm"]
        history = {h: rain_sum(rain, origin, h) for h in (1, 3, 6, 12, 24, 72)}
        lag_mins = (0, 5, 15, 30, 60, 180, 360, 720, 1440)
        stage_lags = {m: nearest(stage, origin - pd.Timedelta(minutes=m),
                                 tolerance="3min" if m in (0, 5, 15, 30) else "8min")
                      for m in lag_mins}
        lags = {h: stage_lags[h * 60] for h in (0, 1, 3, 6, 12, 24)}
        rain_api = {}
        for tau in (6, 24, 72):
            accum = 0.0
            complete = True
            for h in range(1, 73):
                v = rain.get(origin - pd.Timedelta(hours=h), np.nan)
                if pd.isna(v):
                    complete = False
                    break
                accum += float(v) * np.exp(-h / tau)
            rain_api[f"api_tau{tau}_mm"] = accum if complete else np.nan
        stage_features = {}
        for minutes in (5, 15, 30, 60, 180, 360, 720, 1440):
            previous = stage_lags[minutes]
            delta = lags[0] - previous if np.isfinite(lags[0]) and np.isfinite(previous) else np.nan
            stage_features[f"stage_delta_{minutes}m_ft"] = delta
            stage_features[f"stage_slope_{minutes}m_ft_per_hr"] = delta / (minutes / 60) if np.isfinite(delta) else np.nan
        short_slope = stage_features["stage_slope_5m_ft_per_hr"]
        mid_slope = stage_features["stage_slope_15m_ft_per_hr"]
        stage_features["stage_curvature_5_15m"] = mid_slope - short_slope if np.isfinite(mid_slope) and np.isfinite(short_slope) else np.nan
        stage_features["stage_age_minutes"] = observation_age_minutes(stage, origin)
        for hours in (3, 6, 12, 24):
            lo, hi, coverage = observed_window(stage, origin, hours)
            stage_features[f"stage_min_{hours}h_ft"] = lo
            stage_features[f"stage_max_{hours}h_ft"] = hi
            stage_features[f"stage_coverage_{hours}h"] = coverage
        buckets = {"forecast_1_3h_mm": (4, 6), "forecast_4_6h_mm": (7, 9),
                   "forecast_7_12h_mm": (10, 15), "forecast_13_24h_mm": (16, 27),
                   "forecast_25_36h_mm": (28, 39), "forecast_37_45h_mm": (40, 48)}
        doy = origin.day_of_year
        month_phase = 2 * np.pi * (doy - 1) / 365.25
        hour_phase = 2 * np.pi * origin.hour / 24
        for lead in range(1, 46):
            forecast_end_hour = lead + 3  # init+3 snapshot; target is HRRR F(lead+3)
            future_sums = {}
            for name, (window_start, window_end) in buckets.items():
                hi = min(window_end, forecast_end_hour)
                if window_start > hi:
                    future_sums[name] = 0.0
                    continue
                bucket = [values.get(f"F{i:02d}", np.nan) for i in range(window_start, hi + 1)]
                future_sums[name] = float(np.sum(bucket)) if np.all(np.isfinite(bucket)) else np.nan
            through_target = np.array([values.get(f"F{i:02d}", np.nan)
                                       for i in range(4, forecast_end_hour + 1)], dtype=float)
            future_sums["forecast_cumulative_mm"] = float(np.sum(through_target)) if np.isfinite(through_target).all() else np.nan
            future_sums["forecast_max_1h_mm"] = float(np.max(through_target)) if np.isfinite(through_target).all() else np.nan
            future_sums["forecast_wet_hours_gt1mm"] = float(np.sum(through_target > 1.0)) if np.isfinite(through_target).all() else np.nan
            target_time = origin + pd.Timedelta(hours=lead)
            target = nearest(stage, target_time)
            if not np.isfinite(target):
                continue
            row = {
                "init_utc": init.isoformat(), "origin_utc": origin.isoformat(),
                "target_utc": target_time.isoformat(), "lead_hours": lead,
                "target_stage_ft": target, "stage_t0_ft": lags[0],
                "stage_t1_ft": lags[1], "stage_t3_ft": lags[3],
                "stage_t6_ft": lags[6], "stage_t12_ft": lags[12],
                "stage_t24_ft": lags[24], **stage_features,
                "season_sin": np.sin(month_phase), "season_cos": np.cos(month_phase),
                "hour_sin": np.sin(hour_phase), "hour_cos": np.cos(hour_phase),
                **{f"antecedent_{h}h_mm": value for h, value in history.items()},
                **rain_api, **future_sums,
                "antecedent_rain_source": "AORC retrospective analysis (not as-issued at origin)",
                "future_rain_source": "archived HRRR; publication cutoff assumed init+3h",
            }
            rows.append(row)
    out = pd.DataFrame(rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(args.output, index=False)
    print(f"Wrote {args.output.relative_to(ROOT)}: {len(out):,} origin-lead rows")
    print(f"Forecast origins: {out.origin_utc.nunique() if len(out) else 0}; observed target coverage: {out.target_stage_ft.notna().mean() if len(out) else 0:.1%}")
    print("Antecedent rainfall uses retrospective AORC; these rows are exploratory and are not yet an operationally faithful training set.")


if __name__ == "__main__":
    main()
