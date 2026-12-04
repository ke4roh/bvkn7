# Run beside Home Assistant on Ubuntu

This package supports two deployment routes. Use this guide when the target is
a regular Linux host with Home Assistant Container or another
Home Assistant installation that does not have the Supervisor. That type of
installation cannot install Supervisor Apps; run this forecast service as a
separate Docker container instead.

## Requirements

- Ubuntu x86_64 (`amd64`) and Docker Engine with the Compose plugin.
- Outbound HTTPS access to the IEM gauge feed and NOAA HRRR archive.
- Port 8000 available on the host and reachable from Home Assistant Core.

## Start the service

1. Transfer the ZIP to the Linux host and extract it.
2. In the extracted `bvkn7_stage_forecast/` directory, run:

   ```sh
   docker compose up -d --build
   ```

   The Compose file builds the bundled Python 3.12 image for `linux/amd64`,
   starts the service after host restarts, and publishes TCP port 8000.
3. Check service startup and its health endpoint:

   ```sh
   docker compose logs -f
   curl http://127.0.0.1:8000/health
   ```

   Initial forecast generation waits for a complete HRRR F48 cycle and fresh
   BVKN7 observations. Later data refresh errors preserve the last forecast
   and appear in the response's `refresh_status` and `last_error` fields.

## Connect Home Assistant

Copy the entries in `secrets-linux.example.yaml` into Home Assistant's
`secrets.yaml`. Replace `YOUR_SERVER_IP_OR_DNS_NAME` with the Linux host
address or DNS name that Home Assistant Core can resolve and reach. Then add
`rest-sensor-linux.yaml` to Home Assistant's configuration. The REST resources
use the secrets `bvkn7_forecast_url` and `bvkn7_health_url`, so the host is set
in one place per endpoint rather than embedded in the sensor configuration.
Home Assistant supports `!secret` references in YAML configuration; see
[storing secrets](https://www.home-assistant.io/docs/configuration/secrets/).
If Core runs in a bridged container, use the host's LAN address rather than
`127.0.0.1`.

Port 8000 is published on the host interfaces by default. To limit the bind
address, create a `.env` beside `compose.yaml` and set an address reachable by
Home Assistant, for example:

```dotenv
BVKN7_BIND_ADDRESS=192.168.1.20
```

Replace the example with the address you chose. Apply a changed bind address
with `docker compose up -d`.

The forecast API serves gauge stage only. The forecast sensor's `points`
attribute contains the timestamped path; apply your existing crossability
formula to the live stage or forecast values as needed.

## Update the service

After transferring a refreshed package, run `docker compose up -d --build` in
the extracted folder. To stop it, run `docker compose down`.
