#!/usr/bin/env python3
"""Measure how far each predicted stage level is from its nearest observed match."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PREDICTIONS = ROOT / "data/processed/bvkn7_hrrr_model_predictions.csv"
STAGE_PATH = ROOT / "data/raw/bvkn7.csv"
OUTPUT = ROOT / "data/processed/bvkn7_nearest_level_time_metrics.json"
MATCHES = ROOT / "data/processed/bvkn7_nearest_level_time_matches.csv"
MODELS = ("persistence_ft", "dry_recession_ft", "hydrology_ft", "tree_ft", "hybrid_ft")
WINDOW_HOURS = 24
TOLERANCES_FT = (0.02, 0.05, 0.10)
# Reused from the exploratory observed-slope distribution for interpretable bins.
LOW_SLOPE_FT_HR = 0.015
STEEP_SLOPE_FT_HR = 0.285


def summarize(matches, tolerance, slope_column):
    part = matches[matches.tolerance_ft == tolerance]
    report = {}
    for (model, slope_bin), group in part.groupby(["model", slope_column], dropna=False):
        valid = group[group.nearest_match_lead_hours.notna()]
        errors = valid.nearest_match_lead_hours.abs()
        key = f"{model.removesuffix('_ft')}|{slope_bin}"
        report[key] = {
            "predictions": int(len(group)),
            "matched_within_level_tolerance": int(len(valid)),
            "match_rate": round(float(len(valid) / len(group)), 3) if len(group) else None,
            "median_absolute_time_error_hours": round(float(errors.median()), 2) if len(valid) else None,
            "mean_absolute_time_error_hours": round(float(errors.mean()), 2) if len(valid) else None,
            "mean_signed_time_error_hours": round(float(valid.nearest_match_lead_hours.mean()), 2) if len(valid) else None,
            "within_12h_fraction_of_matches": round(float((errors <= 12).mean()), 3) if len(valid) else None,
            "within_12h_fraction_of_all_predictions": round(float((errors <= 12).sum() / len(group)), 3) if len(group) else None,
            "p90_absolute_time_error_hours": round(float(errors.quantile(0.9)), 2) if len(valid) else None,
        }
    return report


def main():
    pred = pd.read_csv(PREDICTIONS, parse_dates=["origin_utc", "target_utc"])
    pred["origin_utc"] = pd.to_datetime(pred.origin_utc, utc=True)
    pred["target_utc"] = pd.to_datetime(pred.target_utc, utc=True)
    stage_df = pd.read_csv(STAGE_PATH, parse_dates=["utc_valid"])
    stage_df["utc_valid"] = stage_df.utc_valid.dt.tz_localize("UTC")
    stage = stage_df.set_index("utc_valid").HGIRRZZ.sort_index()
    actual_hourly = stage.resample("1h").median()
    actual_smooth = actual_hourly.rolling(3, center=True, min_periods=2).median()

    frames = []
    for origin, path in pred.groupby("origin_utc", sort=True):
        path = path.sort_values("lead_hours").set_index("lead_hours")
        # Derive forecast slope from the forecast path, smoothed the same way as
        # the observed path. This only stratifies the score; it is not a predictor.
        for model in MODELS:
            forecast_smooth = path[model].rolling(3, center=True, min_periods=2).median()
            forecast_slope = (forecast_smooth.shift(-1) - forecast_smooth.shift(1)) / 2
            for row in path.itertuples():
                lead = int(row.Index)
                target_time = pd.Timestamp(row.target_utc)
                predicted_level = float(getattr(row, model))
                local = actual_smooth.loc[
                    target_time - pd.Timedelta(hours=WINDOW_HOURS):
                    target_time + pd.Timedelta(hours=WINDOW_HOURS)
                ].dropna()
                local = local[local.index.to_series().diff().le(pd.Timedelta(hours=1.5)).fillna(True)]
                slope = forecast_slope.get(lead, np.nan)
                if not np.isfinite(slope):
                    slope_bin = "edge_unclassified"
                elif abs(slope) <= LOW_SLOPE_FT_HR:
                    slope_bin = "low_slope"
                elif abs(slope) <= STEEP_SLOPE_FT_HR:
                    slope_bin = "moderate_slope"
                else:
                    slope_bin = "steep_slope"
                observed_slope = (
                    actual_smooth.get(target_time + pd.Timedelta(hours=1), np.nan)
                    - actual_smooth.get(target_time - pd.Timedelta(hours=1), np.nan)
                ) / 2
                if not np.isfinite(observed_slope):
                    observed_slope_bin = "edge_unclassified"
                elif abs(observed_slope) <= LOW_SLOPE_FT_HR:
                    observed_slope_bin = "low_slope"
                elif abs(observed_slope) <= STEEP_SLOPE_FT_HR:
                    observed_slope_bin = "moderate_slope"
                else:
                    observed_slope_bin = "steep_slope"
                row_base = {
                    "origin_utc": origin.isoformat(), "target_utc": target_time.isoformat(),
                    "event_block": str(row.event_block), "model": model,
                    "lead_hours": lead, "predicted_stage_ft": predicted_level,
                    "forecast_slope_ft_per_hour": float(slope) if np.isfinite(slope) else np.nan,
                    "predicted_slope_bin": slope_bin,
                    "observed_slope_ft_per_hour": float(observed_slope) if np.isfinite(observed_slope) else np.nan,
                    "observed_slope_bin": observed_slope_bin,
                    "observed_stage_at_target_ft": float(actual_smooth.get(target_time, np.nan)),
                    "same_time_abs_stage_error_ft": abs(float(actual_smooth.get(target_time, np.nan)) - predicted_level)
                        if np.isfinite(actual_smooth.get(target_time, np.nan)) else np.nan,
                    "local_observation_count": int(len(local)),
                }
                value_distance = (local - predicted_level).abs()
                best_level_error = float(value_distance.min()) if not local.empty else np.nan
                for tolerance in TOLERANCES_FT:
                    candidates = local[value_distance <= tolerance]
                    nearest_time = (min(candidates.index, key=lambda t: (abs((t - target_time).total_seconds()), value_distance.loc[t]))
                                    if not candidates.empty else None)
                    signed_time = ((nearest_time - target_time).total_seconds() / 3600
                                   if nearest_time is not None else np.nan)
                    frames.append({
                        **row_base, "tolerance_ft": tolerance,
                        "nearest_observed_time_utc": nearest_time.isoformat() if nearest_time is not None else "",
                        "nearest_observed_stage_ft": float(local.loc[nearest_time]) if nearest_time is not None else np.nan,
                        "nearest_level_error_ft": best_level_error,
                        "nearest_match_lead_hours": signed_time if best_level_error <= tolerance else np.nan,
                    })
    matches = pd.DataFrame(frames)
    matches.to_csv(MATCHES, index=False)
    report = {
        "status": "exploratory_selected_event_backtest",
        "definition": "For each predicted hourly stage, find the closest-in-time observed stage within +/-24h that is within a stated level tolerance. Time error is nearest observed time minus forecast valid time; negative means the observed gauge had already reached that stage, positive means it reached it later.",
        "observed_series": "hourly median followed by centered three-hour median",
        "level_tolerances_ft": list(TOLERANCES_FT),
        "search_window_hours_each_side": WINDOW_HOURS,
        "slope_bins": {"low_slope_max_abs_ft_per_hour": LOW_SLOPE_FT_HR,
                       "moderate_slope_max_abs_ft_per_hour": STEEP_SLOPE_FT_HR,
                       "steep_slope": f"> {STEEP_SLOPE_FT_HR} ft/hour"},
        "forecast_origins": int(matches.origin_utc.nunique()),
        "prediction_values_scored": int(matches.groupby(["origin_utc", "model", "lead_hours"]).ngroups),
        "metrics_by_tolerance_and_forecast_slope": {
            str(tolerance): summarize(matches, tolerance, "predicted_slope_bin") for tolerance in TOLERANCES_FT
        },
        "metrics_by_tolerance_and_observed_slope": {
            str(tolerance): summarize(matches, tolerance, "observed_slope_bin") for tolerance in TOLERANCES_FT
        },
        "matches_csv": str(MATCHES.relative_to(ROOT)),
        "limitations": "Nearest-level timing is ambiguous on a flat stage plateau and can be censored when no similar observed level occurs within 24h. Report the match rate with timing error, and retain same-time stage MAE as a companion metric. Forecast origins overlap and are selected, not a random independent sample.",
    }
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n")
    compact = {}
    for tol, groups in report["metrics_by_tolerance_and_observed_slope"].items():
        compact[tol] = {k: {name: value for name, value in v.items()
                            if name in ("predictions", "match_rate", "median_absolute_time_error_hours", "within_12h_fraction_of_matches")}
                        for k, v in groups.items()}
    print(json.dumps({"forecast_origins": report["forecast_origins"],
                      "level_tolerances_ft": list(TOLERANCES_FT), "metrics": compact,
                      "output": str(OUTPUT.relative_to(ROOT))}, indent=2))


if __name__ == "__main__":
    main()
