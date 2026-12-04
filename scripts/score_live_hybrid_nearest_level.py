#!/usr/bin/env python3
"""Compare hydrology and live-feature hybrid nearest-level timing."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PREDICTIONS = ROOT / "data/processed/bvkn7_live_hybrid_predictions.csv"
STAGE = ROOT / "data/raw/bvkn7.csv"
OUTPUT = ROOT / "data/processed/bvkn7_live_hybrid_nearest_level_metrics.json"
TOLERANCE_FT = 0.05
SEARCH_HOURS = 24


def main():
    pred = pd.read_csv(PREDICTIONS, parse_dates=["origin_utc", "target_utc"])
    for col in ("origin_utc", "target_utc"):
        pred[col] = pd.to_datetime(pred[col], utc=True)
    obs = pd.read_csv(STAGE, parse_dates=["utc_valid"])
    obs["utc_valid"] = pd.to_datetime(obs.utc_valid, utc=True)
    obs["HGIRRZZ"] = pd.to_numeric(obs.HGIRRZZ, errors="coerce")
    series = obs.set_index("utc_valid").HGIRRZZ.sort_index().resample("1h").median()
    smooth = series.rolling(3, center=True, min_periods=2).median()

    rows = []
    pred["gate_slope"] = np.nan
    pred["gated_015_ft"] = np.nan
    pred["gated_005_ft"] = np.nan
    for _, group in pred.groupby("origin_utc"):
        group = group.sort_values("lead_hours")
        hydro = group.set_index("lead_hours").hydrology_ft
        slope = (hydro.shift(-1) - hydro.shift(1)) / 2
        pred.loc[group.index, "gate_slope"] = slope.reindex(group.lead_hours).to_numpy()
        for threshold, column in ((0.015, "gated_015_ft"), (0.05, "gated_005_ft")):
            use_tree = slope.abs() > threshold
            selected = np.where(use_tree, group.set_index("lead_hours").hybrid_ft, hydro)
            pred.loc[group.index, column] = selected

    rows = []
    for row in pred.itertuples(index=False):
        target = pd.Timestamp(row.target_utc)
        window = smooth.loc[target - pd.Timedelta(hours=SEARCH_HOURS):target + pd.Timedelta(hours=SEARCH_HOURS)].dropna()
        # Exclude temporal discontinuities from matching across data gaps.
        window = window[window.index.to_series().diff().le(pd.Timedelta(hours=1.5)).fillna(True)]
        slope = (smooth.get(target + pd.Timedelta(hours=1), np.nan) - smooth.get(target - pd.Timedelta(hours=1), np.nan)) / 2
        slope_bin = "unclassified" if not np.isfinite(slope) else "low" if abs(slope) <= 0.015 else "moderate" if abs(slope) <= 0.285 else "steep"
        for model in ("hydrology_ft", "hybrid_ft", "gated_015_ft", "gated_005_ft"):
            estimate = float(getattr(row, model))
            distances = (window - estimate).abs()
            candidates = window[distances <= TOLERANCE_FT]
            matched = None if candidates.empty else min(candidates.index, key=lambda t: (abs((t-target).total_seconds()), distances.loc[t]))
            rows.append({
                "model": model.removesuffix("_ft"), "lead_hours": row.lead_hours,
                "event_block": row.event_block, "slope_bin": slope_bin,
                "matched": matched is not None,
                "abs_time_error_hours": abs((matched-target).total_seconds())/3600 if matched is not None else np.nan,
                "within_12h": matched is not None and abs((matched-target).total_seconds()) <= 12*3600,
                "stage_abs_error_ft": abs(estimate - float(row.actual_ft)),
                "stage_sq_error_ft2": (estimate - float(row.actual_ft)) ** 2,
            })
    matches = pd.DataFrame(rows)
    report = {"status": "exploratory_event_holdout", "level_tolerance_ft": TOLERANCE_FT,
              "search_window_hours_each_side": SEARCH_HOURS, "predictions": int(len(pred)),
              "scored_event_blocks": int(pred.event_block.nunique()),
              "stage_metrics_by_model": {}, "metrics_by_model_and_observed_slope": {}}
    for model, group in matches.groupby("model"):
        report["stage_metrics_by_model"][model] = {
            "mae_ft": round(float(group.stage_abs_error_ft.mean()), 4),
            "rmse_ft": round(float(np.sqrt(group.stage_sq_error_ft2.mean())), 4),
        }
    for (model, slope_bin), group in matches.groupby(["model", "slope_bin"]):
        matched = group[group.matched]
        report["metrics_by_model_and_observed_slope"][f"{model}|{slope_bin}"] = {
            "predictions": int(len(group)), "match_rate": round(float(group.matched.mean()), 3),
            "median_abs_time_error_hours_when_matched": round(float(matched.abs_time_error_hours.median()), 2) if len(matched) else None,
            "within_12h_fraction_of_all_predictions": round(float(group.within_12h.mean()), 3),
        }
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
