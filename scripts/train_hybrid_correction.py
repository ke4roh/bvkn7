#!/usr/bin/env python3
"""Fit and evaluate live-feature hydrology residual trees for BVKN7."""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

from evaluate_hrrr_models import hydrology_parameters

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / "data/processed/bvkn7_hrrr_training_rows_offsets.csv"
FORECAST = ROOT / "data/processed/bvkn7_hrrr_selected_cycles.csv"
STAGE = ROOT / "data/raw/bvkn7.csv"
RAIN = ROOT / "data/processed/bvkn7_aorc_hourly.csv"
EVENTS = ROOT / "data/processed/hrrr_event_dates.csv"
MODEL_PATH = ROOT / "data/processed/bvkn7_live_hybrid.joblib"
REPORT_PATH = ROOT / "data/processed/bvkn7_live_hybrid_metrics.json"
PREDICTIONS_PATH = ROOT / "data/processed/bvkn7_live_hybrid_predictions.csv"
HYBRID_LEADS = range(25, 46)


def forecast_feature_columns(frame):
    """Keep stage and forecast-rain predictors; exclude retrospective rain."""
    allowed_prefixes = (
        "stage_", "forecast_", "season_", "hour_",
    )
    excluded = {"stage_ft", "target_stage_ft"}
    return [
        c for c in frame.select_dtypes(include=[np.number]).columns
        if c not in excluded and c.startswith(allowed_prefixes)
    ]


def hydrology_predictions(rows, stage, forecasts, recession, runoff):
    """Recreate the reservoir baseline for each archived origin and lead."""
    fc = forecasts.copy()
    fc["init_utc"] = pd.to_datetime(fc.init_utc, utc=True)
    fc["precip_mm"] = pd.to_numeric(fc.precip_mm, errors="coerce")
    rain_by_init = {
        init: group.assign(fh=group.forecast_hour.str.extract(r"(\d+)")[0].astype(int))
        .set_index("fh").precip_mm.to_dict()
        for init, group in fc.groupby("init_utc")
    }
    results = {}
    for (init, origin), group in rows.groupby(["init_utc", "origin_utc"]):
        first = group.iloc[0]
        snapshot_offset = int(round((origin - init).total_seconds() / 3600))
        start = float(first.stage_t0_ft)
        recent = stage.loc[origin - pd.Timedelta(days=14):origin].dropna()
        base = float(recent.quantile(0.1)) if len(recent) else start
        rain_path = rain_by_init.get(init, {})
        level = start
        values = {}
        for lead in group.lead_hours.astype(int).unique():
            amount = rain_path.get(snapshot_offset + lead, np.nan)
            if not np.isfinite(amount):
                continue
            level = base + recession * (level - base) + runoff * max(float(amount), 0.0)
            values[lead] = level
        for row in group.itertuples():
            results[row.Index] = values.get(int(row.lead_hours), np.nan)
    return pd.Series(results)


def main():
    rows = pd.read_csv(TABLE)
    for col in ("init_utc", "origin_utc", "target_utc"):
        rows[col] = pd.to_datetime(rows[col], utc=True)
    rows["year"] = rows.origin_utc.dt.year
    event_frame = pd.read_csv(EVENTS)
    event_frame["date"] = pd.to_datetime(event_frame.date).dt.date
    event_map = dict(zip(event_frame.date, event_frame.reason))
    rows["event_block"] = rows.origin_utc.dt.date.map(event_map).fillna("unclassified")

    stage_frame = pd.read_csv(STAGE, parse_dates=["utc_valid"])
    stage_frame["utc_valid"] = pd.to_datetime(stage_frame.utc_valid, utc=True)
    stage_frame["HGIRRZZ"] = pd.to_numeric(stage_frame.HGIRRZZ, errors="coerce")
    stage = stage_frame.set_index("utc_valid").HGIRRZZ.sort_index()
    rain_frame = pd.read_csv(RAIN, parse_dates=["utc_valid"])
    rain_frame["utc_valid"] = pd.to_datetime(rain_frame.utc_valid, utc=True)
    rain_frame["precip_mm"] = pd.to_numeric(rain_frame.precip_mm, errors="coerce")
    rain = rain_frame.set_index("utc_valid").precip_mm.asfreq("1h")
    recession, runoff, calibration_count = hydrology_parameters(stage, rain)
    forecasts = pd.read_csv(FORECAST)
    rows["hydrology_ft"] = hydrology_predictions(rows, stage, forecasts, recession, runoff)

    feature_cols = forecast_feature_columns(rows)
    models = {}
    predictions = []
    for lead in HYBRID_LEADS:
        train = rows[(rows.year <= 2024) & (rows.lead_hours == lead)].dropna(
            subset=["target_stage_ft", "hydrology_ft"]
        )
        test = rows[(rows.year == 2025) & (rows.lead_hours == lead)].dropna(
            subset=["target_stage_ft", "hydrology_ft"]
        )
        if len(train) < 40 or test.empty:
            continue
        model = HistGradientBoostingRegressor(
            max_iter=100, max_leaf_nodes=7, min_samples_leaf=15,
            learning_rate=0.035, l2_regularization=5.0, random_state=43,
        )
        model.fit(train[feature_cols], train.target_stage_ft - train.hydrology_ft)
        models[int(lead)] = model
        correction = model.predict(test[feature_cols])
        for idx, row in enumerate(test.itertuples()):
            predictions.append({
                "init_utc": row.init_utc.isoformat(),
                "origin_utc": row.origin_utc.isoformat(),
                "target_utc": row.target_utc.isoformat(),
                "lead_hours": int(lead),
                "event_block": row.event_block,
                "actual_ft": float(row.target_stage_ft),
                "hydrology_ft": float(row.hydrology_ft),
                "hybrid_ft": float(row.hydrology_ft + correction[idx]),
            })

    pred = pd.DataFrame(predictions)
    if pred.empty or set(models) != set(HYBRID_LEADS):
        raise RuntimeError(f"Incomplete fit/evaluation: trained leads {sorted(models)}")
    production_models = {}
    production_year = int(rows.year.max())
    for lead in HYBRID_LEADS:
        fit = rows[(rows.year <= production_year) & (rows.lead_hours == lead)].dropna(
            subset=["target_stage_ft", "hydrology_ft"]
        )
        if len(fit) < 40:
            raise RuntimeError(f"Not enough production training rows at lead {lead}: {len(fit)}")
        model = HistGradientBoostingRegressor(
            max_iter=100, max_leaf_nodes=7, min_samples_leaf=15,
            learning_rate=0.035, l2_regularization=5.0, random_state=43,
        )
        model.fit(fit[feature_cols], fit.target_stage_ft - fit.hydrology_ft)
        production_models[int(lead)] = model
    bundle = {
        "version": 1,
        "features": feature_cols,
        "models_by_lead": production_models,
        "hybrid_leads": list(HYBRID_LEADS),
        "recession": recession,
        "runoff_ft_per_mm": runoff,
        "evaluation_training_cutoff_year": 2024,
        "training_cutoff_year": production_year,
        "feature_policy": "observed stage history and archived HRRR only; retrospective AORC predictors excluded",
    }
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, MODEL_PATH)
    pred.to_csv(PREDICTIONS_PATH, index=False)

    scores = {}
    for name, group in {
        "25-45h": pred,
        "25-36h": pred[pred.lead_hours.between(25, 36)],
        "37-45h": pred[pred.lead_hours.between(37, 45)],
    }.items():
        scores[name] = {}
        for col in ("hydrology_ft", "hybrid_ft"):
            scores[name][col.removesuffix("_ft")] = {
                "mae_ft": round(float(mean_absolute_error(group.actual_ft, group[col])), 4),
                "rmse_ft": round(float(np.sqrt(mean_squared_error(group.actual_ft, group[col]))), 4),
                "n": int(len(group)),
            }
    report = {
        "status": "exploratory_event_holdout",
        "training": "origins through 2024; 2025 selected events held out",
        "deployment_bundle_training_cutoff_year": production_year,
        "features": feature_cols,
        "feature_policy": bundle["feature_policy"],
        "calibrated_recession": recession,
        "calibrated_runoff_ft_per_mm": runoff,
        "hydrology_calibration_pairs": calibration_count,
        "scored_event_blocks": int(pred.event_block.nunique()),
        "metrics": scores,
        "warning": "Selected event sample with overlapping origins; exploratory only. Compare against the existing hybrid and inspect timing/slope strata before deployment.",
        "model_artifact": str(MODEL_PATH.relative_to(ROOT)),
        "predictions": str(PREDICTIONS_PATH.relative_to(ROOT)),
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
