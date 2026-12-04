# Install and connect the BVKN7 forecast

Choose the deployment instructions that match the Home Assistant host:

- **Home Assistant OS with Supervisor:** use this App folder under
  `/local_apps/`, as described below.
- **Ubuntu/Linux with Home Assistant Container:** install the service as a
  sibling Docker container using [INSTALL-UBUNTU.md](INSTALL-UBUNTU.md).

Home Assistant Container on plain Linux does not include the Supervisor and
cannot install Supervisor Apps. The same bundled model service can run as a
regular Docker container beside it.

## Install on Home Assistant OS

1. Transfer this ZIP to the Home Assistant machine and extract
   `bvkn7_stage_forecast/` into `/local_apps/`, so the App's `config.yaml` is at
   `/local_apps/bvkn7_stage_forecast/config.yaml`.
2. In Home Assistant, open **Settings → Apps**, open the menu, and select
   **Check for updates**. The **Local apps** section should show **BVKN7 Stage
   Forecast**. Install and start it.
3. Add the REST sensors from `rest-sensor.yaml` to `configuration.yaml`, then
   restart Home Assistant (or reload the REST integration).

Home Assistant Core can reach the API at
`http://local-bvkn7-stage-forecast:8000/forecast`. The App does not publish
port 8000 to the LAN. Its `/health` endpoint reports refresh state and the
last successful model run.

## REST sensor

The `Beaver Creek Stage Forecast` sensor's state is the latest observed stage
in feet. Its `points` attribute contains the forecast trajectory, including
each valid time, selected stage, hydrology baseline, hybrid prediction, and
whether the tree correction was used. The App predicts gauge stage only; apply
your existing crossability formula to the current or forecast stage as needed.

## Behavior and updates

The App checks for a newer complete HRRR cycle through F48 every five minutes,
and refreshes 14 days of gauge history on the same interval. It requires the
latest gauge observation to be no older than the configured limit (30 minutes
by default). If an update fails, it retains the last forecast and exposes the
error in the REST sensor attributes. Initial forecast creation requires the
NWS gauge and HRRR endpoints to be reachable.

After retraining or changing the predictor, rebuild and transfer the App ZIP
so it includes the new model and code.

## Scope

This package targets Home Assistant OS on `amd64` and `aarch64`. The Supervisor
builds its container on the HA host, so installation can take a few minutes,
especially on a Raspberry Pi. The research repository and historical training
data are not required on the HA machine.
