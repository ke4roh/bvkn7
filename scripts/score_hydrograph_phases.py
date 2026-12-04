#!/usr/bin/env python3
"""Score stage forecasts by observed hydrograph slope, phase, crest, and tail."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import find_peaks
from sklearn.metrics import mean_absolute_error, mean_squared_error

ROOT = Path(__file__).resolve().parents[1]
PREDICTIONS = ROOT / "data/processed/bvkn7_hrrr_model_predictions.csv"
STAGE_PATH = ROOT / "data/raw/bvkn7.csv"
OUTPUT = ROOT / "data/processed/bvkn7_hydrograph_phase_metrics.json"
MODELS = ("persistence_ft", "dry_recession_ft", "hydrology_ft", "tree_ft", "hybrid_ft")


def peak_times(hourly):
    valid = hourly.dropna()
    if valid.empty:
        return []
    breaks = valid.index.to_series().diff().gt(pd.Timedelta(hours=1.5)).cumsum()
    peaks = []
    for _, segment in valid.groupby(breaks):
        smooth = segment.rolling(3, center=True, min_periods=2).median()
        locations, _ = find_peaks(smooth.to_numpy(), prominence=0.5, distance=12)
        peaks.extend(segment.index[locations])
    return sorted(peaks)


def error_summary(frame):
    result = {"n": int(len(frame))}
    for model in MODELS:
        valid = frame[["actual_ft", model]].dropna()
        result[model.removesuffix("_ft")] = {
            "mae_ft": round(float(mean_absolute_error(valid.actual_ft, valid[model])), 4) if len(valid) else None,
            "rmse_ft": round(float(np.sqrt(mean_squared_error(valid.actual_ft, valid[model]))), 4) if len(valid) else None,
            "n": int(len(valid)),
        }
    return result


def path_shape_scores(frame, peaks, stage):
    crest_errors, timing_errors, retreat_rate_errors = [], [], []
    peak_detections = {model: 0 for model in MODELS}
    tail_abs, tail_integral, terminal_errors, return_time_errors = [], [], [], []
    peak_path_count = 0
    for origin, path in frame.groupby("origin_utc"):
        path = path.sort_values("lead_hours").set_index("lead_hours")
        actual = path.actual_ft
        origin_stage = stage.loc[:origin].dropna()
        if origin_stage.empty or actual.notna().sum() < 40:
            continue
        start_level = float(origin_stage.iloc[-1])
        valid_actual = actual.dropna()
        peak_lead = int(valid_actual.idxmax())
        peak_stage = float(valid_actual.loc[peak_lead])
        if peak_stage < start_level + 0.5:
            continue
        peak_path_count += 1
        lead_index = path.index
        for model in MODELS:
            predicted_peak_lead = int(path.loc[path[model].notna(), model].idxmax())
            pred_peak = float(path.loc[predicted_peak_lead, model])
            crest_errors.append((model, abs(pred_peak - peak_stage)))
            if pred_peak >= start_level + 0.1:
                peak_detections[model] += 1
                timing_errors.append((model, abs(predicted_peak_lead - peak_lead)))
            # Compare initial retreat rates over six hours after the observed crest.
            if (peak_lead + 6 in lead_index and pd.notna(path.loc[peak_lead + 6, model])
                    and pd.notna(actual.get(peak_lead + 6, np.nan))):
                actual_drop = peak_stage - float(actual.loc[peak_lead + 6])
                predicted_drop = float(path.loc[peak_lead, model] - path.loc[peak_lead + 6, model])
                retreat_rate_errors.append((model, abs(predicted_drop - actual_drop) / 6))
            tail = path.loc[path.index >= peak_lead + 12, ["actual_ft", model]].dropna()
            contiguous = len(tail) >= 6 and np.all(np.diff(tail.index.to_numpy(dtype=int)) == 1)
            if contiguous:
                errors = (tail[model] - tail.actual_ft).abs().to_numpy()
                tail_abs.append((model, float(errors.mean())))
                tail_integral.append((model, float(errors.sum())))  # hourly samples: ft-hours
            if 45 in lead_index and pd.notna(path.loc[45, model]):
                terminal_errors.append((model, abs(float(path.loc[45, model] - actual.loc[45]))))

        # Time to return within 0.2 ft of antecedent low-flow stage, conditional on
        # both observed and forecast paths crossing the threshold after the crest.
        base_window = origin_stage.loc[origin - pd.Timedelta(days=14):origin]
        if len(base_window) >= 24:
            threshold = float(base_window.quantile(0.1)) + 0.2
            after = path.loc[path.index >= peak_lead]
            actual_cross = after.index[after.actual_ft <= threshold]
            if len(actual_cross):
                actual_return = int(actual_cross[0] - peak_lead)
                for model in MODELS:
                    forecast_cross = after.index[after[model] <= threshold]
                    if len(forecast_cross):
                        return_time_errors.append((model, abs(int(forecast_cross[0] - peak_lead) - actual_return)))

    def paired(values, units):
        output = {}
        for model in MODELS:
            vals = [value for name, value in values if name == model]
            output[model.removesuffix("_ft")] = {
                "mean": round(float(np.mean(vals)), 3) if vals else None,
                "n": len(vals), "units": units,
            }
        return output

    return {
        "qualifying_rising_event_paths": peak_path_count,
        "predicted_peak_detection_count": {model.removesuffix("_ft"): n for model, n in peak_detections.items()},
        "peak_value_error": paired(crest_errors, "ft; predicted maximum vs observed maximum"),
        "peak_timing_error": paired(timing_errors, "hours"),
        "prompt_retreat_rate_error": paired(retreat_rate_errors, "ft/hour over 6h after observed crest"),
        "late_tail_mae": paired(tail_abs, "ft; from 12h after observed crest to forecast end"),
        "late_tail_integrated_absolute_error": paired(tail_integral, "ft-hours; hourly tail samples summed"),
        "horizon_end_error": paired(terminal_errors, "ft at lead 45h"),
        "time_to_within_0_2ft_of_antecedent_lowflow": paired(return_time_errors, "hours; only paths where both actual and forecast return"),
    }


def trajectory_rate_scores(frame, flat_slope_threshold):
    rows = []
    for origin, path in frame.groupby("origin_utc"):
        path = path.sort_values("lead_hours").set_index("lead_hours")
        actual = path.actual_ft.rolling(3, center=True, min_periods=2).median()
        for model in MODELS:
            predicted = path[model].rolling(3, center=True, min_periods=2).median()
            da = actual.diff()
            dp = predicted.diff()
            adjacent = path.index.to_series().diff().eq(1)
            valid = da.notna() & dp.notna() & adjacent
            for lead in path.index[valid]:
                rows.append({"model": model, "actual_rate": float(da.loc[lead]),
                             "predicted_rate": float(dp.loc[lead])})
    frame = pd.DataFrame(rows)
    result = {}
    for model, group in frame.groupby("model"):
        actual = group.actual_rate.to_numpy()
        predicted = group.predicted_rate.to_numpy()
        active = np.abs(actual) > flat_slope_threshold
        result[model.removesuffix("_ft")] = {
            "smoothed_1h_stage_change_mae_ft_per_hour": round(float(np.mean(np.abs(predicted - actual))), 4),
            "smoothed_1h_stage_change_bias_ft_per_hour": round(float(np.mean(predicted - actual)), 4),
            "rise_fall_direction_accuracy_active_changes": round(float(np.mean(np.sign(predicted[active]) == np.sign(actual[active]))), 4) if active.any() else None,
            "n_hourly_changes": int(len(group)), "n_active_changes": int(active.sum()),
        }
    return result


def main():
    predictions = pd.read_csv(PREDICTIONS, parse_dates=["origin_utc", "target_utc"])
    predictions["origin_utc"] = pd.to_datetime(predictions.origin_utc, utc=True)
    predictions["target_utc"] = pd.to_datetime(predictions.target_utc, utc=True)
    stage_df = pd.read_csv(STAGE_PATH, parse_dates=["utc_valid"])
    stage_df["utc_valid"] = stage_df.utc_valid.dt.tz_localize("UTC")
    stage = stage_df.set_index("utc_valid").HGIRRZZ.sort_index()
    hourly = stage.resample("1h").median()
    smooth = hourly.rolling(3, center=True, min_periods=2).median()
    slope = (smooth.shift(-1) - smooth.shift(1)) / 2.0
    peaks = peak_times(hourly)

    observations = []
    for row in predictions.itertuples(index=False):
        t = row.target_utc
        value = float(row.actual_ft)
        rate = float(slope.get(t, np.nan))
        prior = [p for p in peaks if p <= t]
        next_peaks = [p for p in peaks if p > t]
        previous_peak = prior[-1] if prior else None
        hours_after = (t - previous_peak).total_seconds() / 3600 if previous_peak is not None else np.inf
        next_peak = next_peaks[0] if next_peaks else None
        hours_to_peak = (next_peak - t).total_seconds() / 3600 if next_peak is not None else np.inf
        if previous_peak is not None and hours_after <= 3:
            phase = "crest"
        elif previous_peak is not None and 3 < hours_after <= 12 and rate < 0:
            phase = "prompt_retreat"
        elif previous_peak is not None and 12 < hours_after <= 168 and rate < 0:
            phase = "drainage_tail"
        elif rate > 0:
            phase = "rising_limb"
        else:
            phase = "base_or_other"
        observations.append({**row._asdict(), "observed_slope_ft_per_hour": rate, "phase": phase})
    scored = pd.DataFrame(observations)
    abs_slope = scored.observed_slope_ft_per_hour.abs().dropna()
    q50, q90 = float(abs_slope.quantile(0.5)), float(abs_slope.quantile(0.9))
    scored["slope_bin"] = pd.cut(
        scored.observed_slope_ft_per_hour.abs(),
        bins=[-np.inf, q50, q90, np.inf], labels=["flat_lower_half", "moderate_50_90pct", "steep_top_10pct"],
        include_lowest=True,
    )

    phase_scores = {str(name): error_summary(group) for name, group in scored.groupby("phase", observed=False)}
    slope_scores = {str(name): error_summary(group) for name, group in scored.groupby("slope_bin", observed=False)}
    # Optional secondary score: capped, normalized weights emphasize steep changes
    # without allowing one short spike to dominate the entire forecast evaluation.
    raw_weight = 1 + (scored.observed_slope_ft_per_hour.abs() / max(q90, 1e-9)).clip(upper=2)
    weights = raw_weight / raw_weight.mean()
    weighted = {}
    for model in MODELS:
        mask = scored[["actual_ft", model, "observed_slope_ft_per_hour"]].notna().all(axis=1)
        weighted[model.removesuffix("_ft")] = {
            "slope_weighted_mae_ft": round(float(np.average((scored.loc[mask, model] - scored.loc[mask, "actual_ft"]).abs(), weights=weights[mask])), 4),
            "mean_weight": round(float(weights[mask].mean()), 3), "n": int(mask.sum()),
        }
    report = {
        "status": "exploratory_selected_event_backtest",
        "definition": "Observed stage slope uses centered 3-hour-median smoothing. Peaks require 0.5-ft prominence and 12-hour separation. Phase labels are for scoring only, never model inputs.",
        "scored_rows": len(scored), "forecast_origins": int(scored.origin_utc.nunique()),
        "observed_absolute_slope_ft_per_hour_quantiles": {"q50": round(q50, 5), "q90": round(q90, 5)},
        "metrics_by_phase": phase_scores, "metrics_by_absolute_slope_bin": slope_scores,
        "slope_weighted_mae": weighted,
        "trajectory_rate_metrics": trajectory_rate_scores(scored, q50),
        "forecast_path_shape_metrics": path_shape_scores(scored, peaks, stage),
        "interpretation_note": "Keep ordinary MAE/RMSE, but also report phase, slope-bin, peak, prompt-retreat, and late-tail metrics. The slope-weighted score is secondary and should be calibrated to application cost, not substituted blindly for the standard scores.",
        "limitations": "Selected origins and 2025 holdout are sparse. Tail statistics are conditional on a prominent observed rise in the forecast window; return-time counts include only cases where both paths cross within the horizon.",
    }
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({
        "scored_rows": report["scored_rows"], "forecast_origins": report["forecast_origins"],
        "slope_quantiles": report["observed_absolute_slope_ft_per_hour_quantiles"],
        "phase_counts": {k: v["n"] for k, v in report["metrics_by_phase"].items()},
        "slope_bin_counts": {k: v["n"] for k, v in report["metrics_by_absolute_slope_bin"].items()},
        "trajectory_rate_metrics": report["trajectory_rate_metrics"],
        "tail_metrics": report["forecast_path_shape_metrics"], "output": str(OUTPUT.relative_to(ROOT)),
    }, indent=2))


if __name__ == "__main__":
    main()
