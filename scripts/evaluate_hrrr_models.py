#!/usr/bin/env python3
"""Evaluate exploratory rainfall-aware stage models on selected HRRR events."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import least_squares
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / "data/processed/bvkn7_hrrr_training_rows_selected.csv"
FORECAST = ROOT / "data/processed/bvkn7_hrrr_selected_cycles.csv"
EVENTS = ROOT / "data/processed/hrrr_event_dates.csv"
STAGE = ROOT / "data/raw/bvkn7.csv"
RAIN = ROOT / "data/processed/bvkn7_aorc_hourly.csv"
PREDICTIONS = ROOT / "data/processed/bvkn7_hrrr_model_predictions.csv"
SUMMARY = ROOT / "data/processed/bvkn7_hrrr_model_metrics.json"
LEADS = tuple(range(1, 46))


def hydrology_parameters(stage, rain):
    hourly = stage.resample("1h").agg(["median", "count"])
    h = hourly["median"].where(hourly["count"] >= 9)
    base = h.rolling(24 * 14, min_periods=24).quantile(0.1).shift(1)
    aligned_rain = rain.reindex(h.index)
    y, x, b, p = h.shift(-1), h, base, aligned_rain.shift(-1)
    mask = x.notna() & y.notna() & b.notna() & p.notna()
    mask &= (y.index.to_series().diff().dt.total_seconds().div(3600).fillna(1).values == 1)
    # Fit only through 2024; the validation year is not used for parameter selection.
    mask &= (x.index.year <= 2024)
    x, y, b, p = [arr[mask].to_numpy(float) for arr in (x, y, b, p)]
    def residual(theta):
        recession, runoff = theta
        return b + recession * (x - b) + runoff * p - y
    result = least_squares(residual, x0=(0.99, 0.03), bounds=((0.7, 0), (0.9999, 0.5)))
    return float(result.x[0]), float(result.x[1]), int(mask.sum())


def hydrology_path(row, stage, rain_fcst, recession, runoff):
    init = row.init_utc
    origin = row.origin_utc
    start_stage = float(row.stage_t0_ft)
    past = stage.loc[origin - pd.Timedelta(days=14):origin].dropna()
    base = float(past.quantile(0.1)) if len(past) else start_stage
    path = rain_fcst.get(init, np.full(48, np.nan))
    h = start_stage
    values = {}
    for lead, p in enumerate(path[3:48], 1):
        if not np.isfinite(p):
            break
        h = base + recession * (h - base) + runoff * max(float(p), 0)
        values[lead] = h
    return values


def main():
    rows = pd.read_csv(TABLE)
    rows["origin_utc"] = pd.to_datetime(rows["origin_utc"], utc=True)
    rows["init_utc"] = pd.to_datetime(rows["init_utc"], utc=True)
    rows["target_utc"] = pd.to_datetime(rows["target_utc"], utc=True)
    rows["year"] = rows.origin_utc.dt.year
    event_frame = pd.read_csv(EVENTS)
    event_frame["date"] = pd.to_datetime(event_frame["date"]).dt.date
    event_map = dict(zip(event_frame.date, event_frame.reason))
    rows["event_block"] = rows.origin_utc.dt.date.map(event_map).fillna("unclassified")

    stage_df = pd.read_csv(STAGE, parse_dates=["utc_valid"])
    stage_df["utc_valid"] = stage_df.utc_valid.dt.tz_localize("UTC")
    stage = stage_df.set_index("utc_valid").HGIRRZZ.sort_index()
    rain_df = pd.read_csv(RAIN, parse_dates=["utc_valid"])
    rain_df["utc_valid"] = pd.to_datetime(rain_df.utc_valid, utc=True)
    rain_df["precip_mm"] = pd.to_numeric(rain_df.precip_mm, errors="coerce")
    rain = rain_df.set_index("utc_valid").precip_mm.asfreq("1h")
    recession, runoff, calibration_n = hydrology_parameters(stage, rain)

    forecast = pd.read_csv(FORECAST)
    forecast["init_utc"] = pd.to_datetime(forecast.init_utc, utc=True)
    forecast["precip_mm"] = pd.to_numeric(forecast.precip_mm, errors="coerce")
    rain_fcst = {init: group.sort_values("forecast_hour").precip_mm.to_numpy(float)
                 for init, group in forecast.groupby("init_utc")}
    path_by_init = {}
    for init, group in rows.groupby("init_utc", sort=False):
        first = group.iloc[0]
        path_by_init[init] = hydrology_path(first, stage, rain_fcst, recession, runoff)
    rows["hydrology_ft"] = [path_by_init.get(init, {}).get(int(lead), np.nan)
                            for init, lead in zip(rows.init_utc, rows.lead_hours)]
    feature_cols = [c for c in rows.select_dtypes(include=[np.number]).columns
                    if c not in {"target_stage_ft", "year", "hydrology_ft"}]
    hybrid_cols = feature_cols + ["hydrology_ft"]
    predictions = []
    for lead in LEADS:
        train = rows[(rows.year <= 2024) & (rows.lead_hours == lead)].dropna(subset=["target_stage_ft", "stage_t0_ft"])
        test = rows[(rows.year == 2025) & (rows.lead_hours == lead)].dropna(subset=["target_stage_ft", "stage_t0_ft"])
        if len(train) < 100 or test.empty:
            continue
        model = HistGradientBoostingRegressor(
            max_iter=160, max_leaf_nodes=15, min_samples_leaf=15,
            learning_rate=0.05, l2_regularization=2.0, random_state=41,
        )
        model.fit(train[feature_cols], train.target_stage_ft)
        tree = model.predict(test[feature_cols])
        residual_train = train.dropna(subset=["hydrology_ft"])
        hybrid_model = HistGradientBoostingRegressor(
            max_iter=120, max_leaf_nodes=7, min_samples_leaf=20,
            learning_rate=0.04, l2_regularization=4.0, random_state=43,
        )
        hybrid_model.fit(
            residual_train[hybrid_cols],
            residual_train.target_stage_ft - residual_train.hydrology_ft,
        )
        hybrid_residual = hybrid_model.predict(test[hybrid_cols])
        for index, row in test.iterrows():
            init = row.init_utc
            start_stage = float(row.stage_t0_ft)
            origin = row.origin_utc
            hyd = float(row.hydrology_ft) if np.isfinite(row.hydrology_ft) else np.nan
            dry = np.nan
            past = stage.loc[origin - pd.Timedelta(days=14):origin].dropna()
            base = float(past.quantile(0.1)) if len(past) else start_stage
            dry = base + recession ** lead * (start_stage - base)
            predictions.append({
                "init_utc": init.isoformat(), "origin_utc": origin.isoformat(),
                "target_utc": row.target_utc.isoformat(),
                "lead_hours": lead, "event_block": row.event_block,
                "actual_ft": float(row.target_stage_ft), "tree_ft": float(tree[test.index.get_loc(index)]),
                "hybrid_ft": hyd + float(hybrid_residual[test.index.get_loc(index)]) if np.isfinite(hyd) else np.nan,
                "hydrology_ft": hyd, "dry_recession_ft": dry,
                "persistence_ft": start_stage,
            })
    pred = pd.DataFrame(predictions)
    pred.to_csv(PREDICTIONS, index=False)
    if pred.empty:
        raise RuntimeError("No held-out 2025 forecast origins were available")

    def scores(frame):
        result = {"n": int(len(frame))}
        for name in ("persistence_ft", "dry_recession_ft", "hydrology_ft", "tree_ft", "hybrid_ft"):
            valid = frame[["actual_ft", name]].dropna()
            result[name.removesuffix("_ft")] = {
                "mae_ft": round(float(mean_absolute_error(valid.actual_ft, valid[name])), 4) if len(valid) else None,
                "rmse_ft": round(float(np.sqrt(mean_squared_error(valid.actual_ft, valid[name]))), 4) if len(valid) else None,
                "n": int(len(valid)),
            }
        return result

    lead_bands = {"1-6h": (1, 6), "7-24h": (7, 24), "25-45h": (25, 45)}
    band_scores = {name: scores(pred[pred.lead_hours.between(lo, hi)]) for name, (lo, hi) in lead_bands.items()}
    event_scores = {str(event): scores(group) for event, group in pred.groupby("event_block")}
    report = {
        "status": "exploratory_selected_event_backtest",
        "validation": "held-out 2025 selected storm and dry-control dates; prior years train",
        "lead_hours": list(LEADS), "recession_factor_per_hour": round(recession, 6),
        "runoff_coefficient_ft_per_mm": round(runoff, 6),
        "hydrology_calibration_hourly_pairs_through_2024": calibration_n,
        "rain_inputs": {
            "future": "HRRR archived forecast; historical publication cutoff assumed init+3h",
            "antecedent_features": "AORC retrospective analysis; unavailable in this form at forecast time",
        },
        "metrics_by_lead_band": band_scores,
        "event_count_scored": int(pred.event_block.nunique()),
        "event_scores": event_scores,
        "warning": "This is not an operationally faithful comparison because antecedent rain uses retrospective AORC and archived HRRR issue availability is assumed. Event sample is intentionally selected and sparse; do not claim generalization or deployment skill from these metrics.",
    }
    SUMMARY.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({
        "status": report["status"],
        "hourly_leads_evaluated": len(report["lead_hours"]),
        "metrics_by_lead_band": report["metrics_by_lead_band"],
        "event_count_scored": report["event_count_scored"],
        "warning": report["warning"],
    }, indent=2))
    print(f"Wrote {PREDICTIONS.relative_to(ROOT)} and {SUMMARY.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
