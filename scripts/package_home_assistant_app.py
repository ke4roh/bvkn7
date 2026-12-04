#!/usr/bin/env python3
"""Create a portable, self-contained Home Assistant App folder and ZIP."""

from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "homeassistant_app/bvkn7_stage_forecast"
DIST = ROOT / "dist"


def copy_file(source: Path, relative_target: str) -> None:
    target = APP / relative_target
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def main() -> None:
    required = {
        "license": ROOT / "LICENSE.md",
        "predictor": ROOT / "scripts/stream_stage_forecast.py",
        "HRRR extractor": ROOT / "scripts/extract_hrrr_precip.py",
        "trained model": ROOT / "data/processed/bvkn7_live_hybrid.joblib",
        "watershed": ROOT / "data/processed/bvkn7_watershed.geojson",
    }
    missing = [name for name, path in required.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Cannot package HA App; missing: {', '.join(missing)}")
    copy_file(required["license"], "LICENSE.md")
    copy_file(required["predictor"], "scripts/stream_stage_forecast.py")
    copy_file(required["HRRR extractor"], "scripts/extract_hrrr_precip.py")
    copy_file(required["trained model"], "data/processed/bvkn7_live_hybrid.joblib")
    copy_file(required["watershed"], "data/processed/bvkn7_watershed.geojson")

    DIST.mkdir(parents=True, exist_ok=True)
    archive = DIST / "bvkn7-stage-forecast-ha-app.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(APP.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                bundle.write(path, path.relative_to(APP.parent))
    print(f"Packaged {APP.relative_to(ROOT)} and wrote {archive.relative_to(ROOT)} ({archive.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
