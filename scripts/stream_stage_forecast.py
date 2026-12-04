"""Predict BVKN7 stage from observed history and one HRRR precipitation run.

The two-input API is useful for replay and callers that already fetch data:

    path = predict_stream_stage(history=history, hrrr=run)

Omit either named argument to fetch it from IEM or the public HRRR Zarr archive.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
import pandas as pd
import joblib

ROOT = Path(__file__).resolve().parents[1]
WATERSHED_PATH = ROOT / "data/processed/bvkn7_watershed.geojson"
HYBRID_MODEL_PATH = ROOT / "data/processed/bvkn7_live_hybrid.joblib"
IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/hads.py"

# Calibrated one-reservoir reference from model-initial-results.md.
# A deployment retrain should replace these with a versioned fitted bundle.
DEFAULT_RECESSION = 0.974713
DEFAULT_RUNOFF_FT_PER_MM = 0.052085


def fetch_stage_history(*, days: int = 14, now: datetime | None = None) -> pd.DataFrame:
    """Fetch recent observed BVKN7 stage readings from the IEM HADS archive."""
    end = now or datetime.now(timezone.utc)
    if end.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    start = end - timedelta(days=days)
    query = urlencode({
        "stations": "BVKN7", "network": "NC_DCP",
        "sts": start.strftime("%Y-%m-%dT%H:%MZ"),
        "ets": end.strftime("%Y-%m-%dT%H:%MZ"), "what": "txt", "delim": "comma",
    })
    with urlopen(f"{IEM_URL}?{query}", timeout=30) as response:
        frame = pd.read_csv(response)
    if not {"utc_valid", "HGIRRZZ"}.issubset(frame.columns):
        raise ValueError("IEM response did not include BVKN7 utc_valid and HGIRRZZ")
    frame = frame.rename(columns={"HGIRRZZ": "stage_ft"})
    frame["utc_valid"] = pd.to_datetime(frame["utc_valid"], utc=True, errors="coerce")
    frame["stage_ft"] = pd.to_numeric(frame["stage_ft"], errors="coerce")
    frame = frame.dropna(subset=["utc_valid", "stage_ft"]).sort_values("utc_valid")
    if frame.empty:
        raise ValueError("IEM returned no usable BVKN7 stage readings")
    return frame[["utc_valid", "stage_ft"]].reset_index(drop=True)


def fetch_latest_hrrr(*, now: datetime | None = None, lookback_hours: int = 30) -> pd.DataFrame:
    """Fetch the newest available 00/06/12/18Z HRRR precipitation run.

    Availability is determined from the public Zarr object, not a fixed delay
    after initialization. The returned rows include the run's F48.
    """
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    import s3fs
    fs = s3fs.S3FileSystem(anon=True)
    init = latest_available_hrrr_cycle(fs=fs, now=moment, lookback_hours=lookback_hours)
    if init is None:
        raise RuntimeError(f"No published HRRR run found in the last {lookback_hours} hours")
    return fetch_hrrr_cycle(init, fs=fs)


def latest_available_hrrr_cycle(*, fs=None, now: datetime | None = None,
                                lookback_hours: int = 30) -> datetime | None:
    """Find the newest HRRR cycle whose consolidated forecast archive exists."""
    import s3fs

    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    filesystem = fs or s3fs.S3FileSystem(anon=True)
    candidates = []
    for back in range(lookback_hours + 1):
        stamp = (moment - timedelta(hours=back)).replace(minute=0, second=0, microsecond=0)
        if stamp.hour in (0, 6, 12, 18):
            candidates.append(stamp)
    for init in sorted(set(candidates), reverse=True):
        stamp = init.strftime("%Y%m%d_%Hz")
        metadata = f"hrrrzarr/sfc/{init:%Y%m%d}/{stamp}_fcst.zarr/.zmetadata"
        if filesystem.exists(metadata):
            return init
    return None


def fetch_hrrr_cycle(init: datetime, *, fs=None) -> pd.DataFrame:
    """Extract and validate one basin-weighted HRRR precipitation cycle."""
    import json
    import s3fs
    from shapely.geometry import shape

    from scripts.extract_hrrr_precip import extract_cycle

    if init.tzinfo is None:
        raise ValueError("HRRR initialization must be timezone-aware")
    filesystem = fs or s3fs.S3FileSystem(anon=True)
    watershed = shape(json.loads(WATERSHED_PATH.read_text())["features"][0]["geometry"])
    records = extract_cycle(filesystem, watershed, init.astimezone(timezone.utc))
    if len(records) < 48:
        raise RuntimeError(f"HRRR {init.isoformat()} is not complete through F48")
    run = pd.DataFrame(records)
    run["init_utc"] = pd.to_datetime(run["init_utc"], utc=True)
    run["valid_utc"] = pd.to_datetime(run["valid_utc"], utc=True)
    run["precip_mm"] = pd.to_numeric(run["precip_mm"], errors="coerce")
    run = run.sort_values("valid_utc").reset_index(drop=True)
    if run["precip_mm"].iloc[:48].isna().any():
        raise RuntimeError(f"HRRR {init.isoformat()} contains missing basin rainfall values")
    return run


def predict_stream_stage(
    *,
    history: pd.DataFrame | None = None,
    hrrr: pd.DataFrame | None = None,
    recession: float = DEFAULT_RECESSION,
    runoff_ft_per_mm: float = DEFAULT_RUNOFF_FT_PER_MM,
    base_quantile: float = 0.10,
    history_days: int = 14,
    model_bundle: dict | None = None,
) -> pd.DataFrame:
    """Return a timestamped BVKN7 stage path through the selected HRRR F48.

    `history` must have `utc_valid,stage_ft`; `hrrr` must have
    `init_utc,valid_utc,precip_mm`. Supply either or both to avoid fetching
    inputs. If a fitted residual-tree bundle is present, its corrections are
    applied at the trained 25-45 hour leads; other leads use hydrology alone.
    """
    history_fetched = history is None
    history = history if history is not None else fetch_stage_history(days=history_days)
    hrrr = hrrr if hrrr is not None else fetch_latest_hrrr()
    required_history = {"utc_valid", "stage_ft"}
    required_hrrr = {"init_utc", "valid_utc", "precip_mm"}
    if not required_history.issubset(history.columns):
        raise ValueError(f"history requires columns {sorted(required_history)}")
    if not required_hrrr.issubset(hrrr.columns):
        raise ValueError(f"hrrr requires columns {sorted(required_hrrr)}")

    observed = history[["utc_valid", "stage_ft"]].copy()
    observed["utc_valid"] = pd.to_datetime(observed["utc_valid"], utc=True, errors="coerce")
    observed["stage_ft"] = pd.to_numeric(observed["stage_ft"], errors="coerce")
    observed = observed.dropna().sort_values("utc_valid")
    if observed.empty:
        raise ValueError("history contains no usable stage observations")
    origin = observed.iloc[-1].utc_valid
    stage_now = float(observed.iloc[-1].stage_ft)
    if origin > pd.Timestamp.now(tz="UTC"):
        raise ValueError("stage history contains a future observation")
    if history_fetched and pd.Timestamp.now(tz="UTC") - origin > pd.Timedelta(minutes=30):
        raise RuntimeError("newest fetched BVKN7 stage observation is over 30 minutes old")

    run = hrrr.copy()
    run["init_utc"] = pd.to_datetime(run["init_utc"], utc=True, errors="coerce")
    run["valid_utc"] = pd.to_datetime(run["valid_utc"], utc=True, errors="coerce")
    run["precip_mm"] = pd.to_numeric(run["precip_mm"], errors="coerce")
    run = run.dropna(subset=["init_utc", "valid_utc", "precip_mm"]).sort_values("valid_utc")
    if run["init_utc"].nunique() != 1:
        raise ValueError("hrrr must contain exactly one initialization cycle")
    init = run.iloc[0].init_utc
    f48 = init + pd.Timedelta(hours=48)
    if run.valid_utc.max() < f48:
        raise ValueError("hrrr run does not include its F48 valid time")
    if origin >= f48:
        raise ValueError("latest stage observation is at or beyond this HRRR run's F48")

    past = observed.loc[observed.utc_valid >= origin - pd.Timedelta(days=history_days), "stage_ft"]
    base = float(past.quantile(base_quantile)) if not past.empty else stage_now
    future = run[(run.valid_utc > origin) & (run.valid_utc <= f48)]
    if future.empty or future.valid_utc.iloc[-1] != f48:
        raise ValueError("no complete forecast path from the stage snapshot through F48")
    expected_times = pd.date_range(future.valid_utc.iloc[0], f48, freq="1h")
    if not future.valid_utc.reset_index(drop=True).equals(pd.Series(expected_times)):
        raise ValueError("HRRR forecast has missing hourly valid times before F48")

    if model_bundle is None and HYBRID_MODEL_PATH.exists():
        model_bundle = joblib.load(HYBRID_MODEL_PATH)

    rows: list[dict[str, Any]] = []
    previous_time = origin
    stage = stage_now
    recession = model_bundle.get("recession", recession) if model_bundle else recession
    runoff_ft_per_mm = model_bundle.get("runoff_ft_per_mm", runoff_ft_per_mm) if model_bundle else runoff_ft_per_mm
    for item in future.itertuples(index=False):
        dt_hours = (item.valid_utc - previous_time).total_seconds() / 3600
        if dt_hours <= 0:
            continue
        rain_mm = max(float(item.precip_mm), 0.0)
        interval_start = item.valid_utc - pd.Timedelta(hours=1)
        rain_fraction = min(1.0, max(0.0, (item.valid_utc - max(origin, interval_start)).total_seconds() / 3600))
        rain_applied = rain_mm * rain_fraction
        stage = base + recession**dt_hours * (stage - base) + runoff_ft_per_mm * rain_applied
        forecast_hour = int(round((item.valid_utc - init).total_seconds() / 3600))
        actual_lead = (item.valid_utc - origin).total_seconds() / 3600
        model_lead = int(round(actual_lead))
        correction = 0.0
        tree_available = bool(model_bundle and model_lead in model_bundle.get("models_by_lead", {}))
        if tree_available:
            features = _runtime_features(observed, run, origin, model_lead, item.valid_utc)
            names = model_bundle["features"]
            vector = pd.DataFrame([{name: features.get(name, np.nan) for name in names}])
            correction = float(model_bundle["models_by_lead"][model_lead].predict(vector)[0])
        rows.append({
            "init_utc": init,
            "origin_utc": origin,
            "valid_utc": item.valid_utc,
            "lead_hours": (item.valid_utc - origin).total_seconds() / 3600,
            "hrrr_forecast_hour": forecast_hour,
            "stage_hydrology_ft": stage,
            "stage_hybrid_ft": stage + correction,
            "tree_correction_ft": correction,
            "tree_model_available": tree_available,
            "stage_ft": stage,
            "rain_mm": rain_applied,
            "model": "rainfall_hydrology_reference",
        })
        previous_time = item.valid_utc
    result = pd.DataFrame(rows)
    if result.empty:
        return result
    elapsed = (result.valid_utc.shift(-1) - result.valid_utc.shift(1)).dt.total_seconds() / 3600
    result["hydrology_slope_ft_per_hour"] = (
        result.stage_hydrology_ft.shift(-1) - result.stage_hydrology_ft.shift(1)
    ) / elapsed
    tree_available = result.tree_model_available.astype(bool)
    use_tree = tree_available & (result.hydrology_slope_ft_per_hour.abs() > 0.015)
    result.loc[use_tree, "stage_ft"] = result.loc[use_tree, "stage_hybrid_ft"]
    result.loc[use_tree, "model"] = "hydrology_plus_residual_tree_slope_gated"
    result.loc[tree_available & ~use_tree, "model"] = "hydrology_tree_correction_suppressed_flat_slope"
    result["tree_applied"] = use_tree
    return result


def _runtime_features(history, run, origin, lead, target_valid):
    """Build the predictor fields used by the fitted live-feature correction."""
    series = history.set_index("utc_valid").stage_ft.astype(float).sort_index()

    def nearest(when, tolerance="8min"):
        idx = series.index.get_indexer([when], method="nearest", tolerance=pd.Timedelta(tolerance))[0]
        return np.nan if idx < 0 else float(series.iloc[idx])

    current = nearest(origin, "3min")
    features = {"lead_hours": float(lead), "stage_t0_ft": current}
    for hours in (1, 3, 6, 12, 24):
        features[f"stage_t{hours}_ft"] = nearest(origin - pd.Timedelta(hours=hours))
    for minutes in (5, 15, 30, 60, 180, 360, 720, 1440):
        previous = nearest(origin - pd.Timedelta(minutes=minutes))
        delta = current - previous if np.isfinite(current) and np.isfinite(previous) else np.nan
        features[f"stage_delta_{minutes}m_ft"] = delta
        features[f"stage_slope_{minutes}m_ft_per_hr"] = delta / (minutes / 60) if np.isfinite(delta) else np.nan
    short, mid = features["stage_slope_5m_ft_per_hr"], features["stage_slope_15m_ft_per_hr"]
    features["stage_curvature_5_15m"] = mid - short if np.isfinite(mid) and np.isfinite(short) else np.nan
    features["stage_age_minutes"] = 0.0
    for hours in (3, 6, 12, 24):
        values = series.loc[origin - pd.Timedelta(hours=hours):origin].dropna()
        coverage = len(values) / (hours * 12 + 1)
        features[f"stage_coverage_{hours}h"] = coverage
        features[f"stage_min_{hours}h_ft"] = float(values.min()) if coverage >= 0.8 else np.nan
        features[f"stage_max_{hours}h_ft"] = float(values.max()) if coverage >= 0.8 else np.nan
    doy = origin.dayofyear
    features["season_sin"] = float(np.sin(2 * np.pi * (doy - 1) / 365.25))
    features["season_cos"] = float(np.cos(2 * np.pi * (doy - 1) / 365.25))
    features["hour_sin"] = float(np.sin(2 * np.pi * origin.hour / 24))
    features["hour_cos"] = float(np.cos(2 * np.pi * origin.hour / 24))

    future = run[(run.valid_utc > origin) & (run.valid_utc <= target_valid)].sort_values("valid_utc")
    target_lead = (target_valid - origin).total_seconds() / 3600
    rain_points = []
    for row in future.itertuples(index=False):
        end_lead = (row.valid_utc - origin).total_seconds() / 3600
        interval_start = row.valid_utc - pd.Timedelta(hours=1)
        remaining_fraction = min(1.0, max(0.0, (row.valid_utc - max(origin, interval_start)).total_seconds() / 3600))
        rain_points.append((end_lead, float(row.precip_mm) * remaining_fraction))
    bucket_ranges = {
        "forecast_1_3h_mm": (1, 3), "forecast_4_6h_mm": (4, 6),
        "forecast_7_12h_mm": (7, 12), "forecast_13_24h_mm": (13, 24),
        "forecast_25_36h_mm": (25, 36), "forecast_37_45h_mm": (37, 45),
    }
    for name, (lo, hi) in bucket_ranges.items():
        in_bucket = [amount for point_lead, amount in rain_points if lo <= point_lead <= min(hi, target_lead)]
        features[name] = float(sum(in_bucket)) if in_bucket else 0.0
    amounts = [amount for _, amount in rain_points]
    features["forecast_cumulative_mm"] = float(sum(amounts)) if amounts else 0.0
    features["forecast_max_1h_mm"] = float(max(amounts)) if amounts else 0.0
    features["forecast_wet_hours_gt1mm"] = float(sum(amount > 1.0 for amount in amounts))
    return features


# Camel-case spelling retained for the short API described in the project plan.
predictStreamStage = predict_stream_stage


def predict_latest_stream_stage(**kwargs) -> pd.DataFrame:
    """Convenience wrapper: fetch any missing inputs, then delegate to the core."""
    return predict_stream_stage(**kwargs)
