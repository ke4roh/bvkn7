# BVKN7 Stage Forecast App

This is a small, self-contained forecast service bundle. It supports both
Home Assistant OS with Supervisor and a regular Linux host running Home
Assistant Container. For a regular Linux host, extract the folder, run
`docker compose up -d --build`, and configure the REST integration from
`bvkn7_stage_forecast/rest-sensor-linux.yaml`. The Supervisor
App route is documented in `bvkn7_stage_forecast/INSTALL.md` and uses
`bvkn7_stage_forecast/rest-sensor.yaml`.

The bundle carries only the inference code, model artifact, and watershed
file, not the research data. The Ubuntu route builds the container locally on
the host; the HAOS route builds it through Supervisor.

The App checks for a newer consolidated HRRR run every five minutes, uses the
newest complete cycle through F48, refreshes gauge history every five minutes,
and serves the current stage plus its timestamped forecast at `/forecast`.
It preserves the previous forecast if a refresh fails and reports the failure
from `/health`. The API is reachable to Home Assistant Core by the internal
App hostname `local-bvkn7-stage-forecast:8000`; it is not published to the LAN
by default. Home Assistant Apps communicate over the Supervisor's internal
network using the App hostname and port. See [Apps networking](https://developers.home-assistant.io/docs/apps/guides/communication/).

The REST sensor configuration is included in the App folder as
`rest-sensor.yaml`:

```yaml
rest:
  - resource: http://local-bvkn7-stage-forecast:8000/forecast
    scan_interval: 300
    timeout: 15
    sensor:
      - name: Beaver Creek Stage Forecast
        unique_id: bvkn7_stage_forecast
        unit_of_measurement: ft
        value_template: "{{ value_json.stage_ft }}"
        json_attributes:
          - generated_at
          - stage_observation_at
          - model_run
          - valid_from
          - valid_to
          - model
          - data_status
          - points

  - resource: http://local-bvkn7-stage-forecast:8000/health
    scan_interval: 300
    timeout: 10
    sensor:
      - name: Beaver Creek Forecast Service
        unique_id: bvkn7_forecast_service
        value_template: "{{ value_json.status }}"
        json_attributes:
          - last_success
          - last_error
          - stale_forecast_available
          - model_run
          - valid_to
          - forecast_points
```

The full stage trajectory is available in the forecast sensor's `points`
attribute. Each point includes its valid time, lead, selected `stage_ft`,
hydrology baseline, raw hybrid value, and whether the tree correction was
applied. The service predicts stage only; use your separate crossability
formula in HA if desired.

## Refresh and transfer

From the repository root, rebuild the self-contained App folder and ZIP with:

```sh
make package-ha-app
```

Build and verify the App bundle with `make test-ha-app`. Transfer
`dist/bvkn7-stage-forecast-ha-app.zip` to the HA machine, extract it into
`/local_apps/`, and install it as above. Re-run the packaging command after
retraining so the App bundle receives the updated model artifact.

The HAOS App route targets `amd64` or `aarch64`; the standalone Ubuntu Compose
route targets `amd64` (`x86_64`). Its dependency versions match the fitted
model's Python environment; the first image build may take several minutes.
