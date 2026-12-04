"""Home Assistant App service: refresh a BVKN7 path and expose forecast JSON."""

from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import threading
import time

import joblib

from scripts.stream_stage_forecast import (
    fetch_hrrr_cycle,
    fetch_stage_history,
    latest_available_hrrr_cycle,
    predict_stream_stage,
)

LOG = logging.getLogger("bvkn7_app")
DATA_DIR = Path("/data")
MODEL_PATH = Path("/app/data/processed/bvkn7_live_hybrid.joblib")
STATE: dict = {"forecast": None, "health": {"status": "starting"}}
STATE_LOCK = threading.Lock()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def load_options() -> dict:
    options_path = DATA_DIR / "options.json"
    try:
        return json.loads(options_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def to_z(value) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def run_forecaster() -> None:
    options = load_options()
    poll_seconds = int(options.get("poll_interval_seconds", 300))
    hrrr_scan_seconds = int(options.get("hrrr_scan_interval_seconds", 300))
    max_stage_age = int(options.get("max_stage_age_minutes", 30))
    model = joblib.load(MODEL_PATH) if MODEL_PATH.exists() else None
    cached_hrrr = None
    cached_init = None
    next_hrrr_scan = 0.0

    while True:
        started = time.monotonic()
        try:
            if cached_hrrr is None or started >= next_hrrr_scan:
                next_hrrr_scan = started + hrrr_scan_seconds
                try:
                    available_init = latest_available_hrrr_cycle()
                    if available_init is not None and (cached_init is None or available_init > cached_init):
                        LOG.info("Found available HRRR cycle %s", available_init.isoformat())
                        candidate = fetch_hrrr_cycle(available_init)
                        cached_hrrr = candidate
                        cached_init = available_init
                        LOG.info("Loaded HRRR through F48 for cycle %s", cached_init.isoformat())
                    elif cached_hrrr is None:
                        raise RuntimeError("No complete HRRR F48 cycle is available yet")
                except Exception:
                    if cached_hrrr is None:
                        raise
                    LOG.exception("HRRR refresh failed; continuing with cached run %s", cached_init)

            history = fetch_stage_history(days=14)
            latest_stage_time = history.utc_valid.max().to_pydatetime()
            stage_age = (utcnow() - latest_stage_time).total_seconds()
            if stage_age > max_stage_age * 60:
                raise RuntimeError(f"latest BVKN7 stage observation is {stage_age / 60:.0f} minutes old")

            path = predict_stream_stage(history=history, hrrr=cached_hrrr, model_bundle=model)
            if path.empty:
                raise RuntimeError("predictor returned an empty path")
            first = path.iloc[0]
            points = []
            for row in path.itertuples(index=False):
                points.append({
                    "valid_at": to_z(row.valid_utc.to_pydatetime()),
                    "lead_hours": round(float(row.lead_hours), 3),
                    "stage_ft": round(float(row.stage_ft), 4),
                    "hydrology_ft": round(float(row.stage_hydrology_ft), 4),
                    "hybrid_ft": round(float(row.stage_hybrid_ft), 4),
                    "tree_applied": bool(row.tree_applied),
                })
            payload = {
                "station": "BVKN7",
                "units": "ft",
                "stage_ft": round(float(history.stage_ft.iloc[-1]), 4),
                "generated_at": to_z(utcnow()),
                "stage_observation_at": to_z(latest_stage_time),
                "model_run": to_z(first.init_utc.to_pydatetime()),
                "valid_from": points[0]["valid_at"],
                "valid_to": points[-1]["valid_at"],
                "model": "hydrology_plus_slope_gated_residual_tree",
                "data_status": "experimental",
                "refresh_status": "ok",
                "points": points,
            }
            with STATE_LOCK:
                STATE["forecast"] = payload
                STATE["health"] = {
                    "status": "ok",
                    "last_success": payload["generated_at"],
                    "stage_observation_age_seconds": int(stage_age),
                    "model_run": payload["model_run"],
                    "valid_to": payload["valid_to"],
                    "forecast_points": len(points),
                }
            LOG.info("Published %d points through %s", len(points), payload["valid_to"])
        except Exception as err:  # keep the server alive and report stale-data status
            LOG.exception("Forecast refresh failed")
            with STATE_LOCK:
                STATE["health"] = {
                    "status": "error",
                    "last_success": STATE["health"].get("last_success"),
                    "last_error": f"{type(err).__name__}: {err}",
                    "stale_forecast_available": STATE["forecast"] is not None,
                }
        elapsed = time.monotonic() - started
        time.sleep(max(5, poll_seconds - elapsed))


class Handler(BaseHTTPRequestHandler):
    """Read-only health and forecast endpoints for Home Assistant."""

    def do_GET(self):
        with STATE_LOCK:
            if self.path == "/health":
                body = json.dumps(STATE["health"]).encode()
                status = 200
            elif self.path == "/forecast":
                if STATE["forecast"] is None:
                    body = json.dumps({"error": "forecast_not_ready", "health": STATE["health"]}).encode()
                    status = 503
                else:
                    payload = dict(STATE["forecast"])
                    payload["refresh_status"] = STATE["health"].get("status", "unknown")
                    if STATE["health"].get("last_error"):
                        payload["last_error"] = STATE["health"]["last_error"]
                    body = json.dumps(payload, separators=(",", ":")).encode()
                    status = 200
            else:
                body = b'{"error":"not_found"}'
                status = 404
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        LOG.info("HTTP %s - %s", self.address_string(), fmt % args)


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    threading.Thread(target=run_forecaster, name="forecast-worker", daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", 8000), Handler)
    LOG.info("BVKN7 forecast API listening on port 8000")
    server.serve_forever()


if __name__ == "__main__":
    main()
