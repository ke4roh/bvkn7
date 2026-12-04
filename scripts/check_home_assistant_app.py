#!/usr/bin/env python3
"""Check the generated Home Assistant App archive and its packaged assets."""

from hashlib import sha256
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "homeassistant_app/bvkn7_stage_forecast"
ARCHIVE = (ROOT / sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist/bvkn7-stage-forecast-ha-app.zip"
REQUIRED = {
    "bvkn7_stage_forecast/Dockerfile",
    "bvkn7_stage_forecast/INSTALL.md",
    "bvkn7_stage_forecast/INSTALL-UBUNTU.md",
    "bvkn7_stage_forecast/LICENSE.md",
    "bvkn7_stage_forecast/app.py",
    "bvkn7_stage_forecast/compose.yaml",
    "bvkn7_stage_forecast/config.yaml",
    "bvkn7_stage_forecast/requirements.txt",
    "bvkn7_stage_forecast/rest-sensor.yaml",
    "bvkn7_stage_forecast/rest-sensor-linux.yaml",
    "bvkn7_stage_forecast/secrets-linux.example.yaml",
    "bvkn7_stage_forecast/data/processed/bvkn7_live_hybrid.joblib",
    "bvkn7_stage_forecast/data/processed/bvkn7_watershed.geojson",
    "bvkn7_stage_forecast/scripts/extract_hrrr_precip.py",
    "bvkn7_stage_forecast/scripts/stream_stage_forecast.py",
}


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def main() -> int:
    if not ARCHIVE.is_file():
        raise SystemExit(f"Archive not found: {ARCHIVE}")

    with zipfile.ZipFile(ARCHIVE) as bundle:
        bad_member = bundle.testzip()
        if bad_member:
            raise SystemExit(f"Corrupt ZIP member: {bad_member}")
        names = set(bundle.namelist())
        missing = sorted(REQUIRED - names)
        if missing:
            raise SystemExit("Archive is missing required files:\n  " + "\n  ".join(missing))

        for relative, app_relative in (
            ("bvkn7_stage_forecast/data/processed/bvkn7_live_hybrid.joblib", "data/processed/bvkn7_live_hybrid.joblib"),
            ("bvkn7_stage_forecast/data/processed/bvkn7_watershed.geojson", "data/processed/bvkn7_watershed.geojson"),
        ):
            packaged = bundle.read(relative)
            source = (ROOT / app_relative).read_bytes()
            app_copy = (APP_DIR / app_relative).read_bytes()
            if digest(packaged) != digest(source) or digest(packaged) != digest(app_copy):
                raise SystemExit(f"Packaged asset differs from source: {app_relative}")

        install_guide = bundle.read("bvkn7_stage_forecast/INSTALL.md").decode("utf-8")
        if "local_apps" not in install_guide or "rest-sensor.yaml" not in install_guide:
            raise SystemExit("Install guide is missing the local app path or REST sensor setup")
        linux_guide = bundle.read("bvkn7_stage_forecast/INSTALL-UBUNTU.md").decode("utf-8")
        compose = bundle.read("bvkn7_stage_forecast/compose.yaml").decode("utf-8")
        if "docker compose up -d --build" not in linux_guide or "linux/amd64" not in compose:
            raise SystemExit("Ubuntu deployment instructions or amd64 Compose configuration are missing")
        linux_sensors = bundle.read("bvkn7_stage_forecast/rest-sensor-linux.yaml")
        secret_example = bundle.read("bvkn7_stage_forecast/secrets-linux.example.yaml")
        if b"!secret bvkn7_forecast_url" not in linux_sensors or b"YOUR_SERVER_IP_OR_DNS_NAME" not in secret_example:
            raise SystemExit("Linux REST configuration must use generic host settings from the secrets example")

    print(f"Home Assistant forecast archive OK: {ARCHIVE.relative_to(ROOT)} ({len(REQUIRED)} required files checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
