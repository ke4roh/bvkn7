# BVKN7 Stage Forecast

## What this is

This repository builds a local forecast of water level (gauge stage) at the
Beaver Creek gauge **BVKN7**, near **35.730053, -78.894630**. It combines a
simple rainfall and recession model with a small gradient-boosted tree
correction. The output is an hourly path of predicted stage in feet, suitable
for Home Assistant and other applications.

The forecast is for this gauge point only. It predicts stage, not whether a
crossing is safe or passable. Other conditions affect crossing, so apply your
own crossability formula to the current gauge reading and to each predicted
stage value. The stage forecast is also useful on its own for other apps.

## Scope and limitations

- The forecast uses one gauge and one delineated upstream basin. It does not
  forecast levels at other locations or represent conditions across the
  creek.
- The gauge archive begins in October 2022 and has substantial outages; the
  current data notes report a longest gap of about 291 days. Long gaps reduce
  the amount of usable continuous history for fitting and evaluation.
- Its maximum weather input horizon is HRRR F48. The path ends at that run's
  48-hour valid time, so the time remaining from the latest stage reading is
  usually less than 48 hours. The live service checks for a newer complete
  HRRR run every five minutes and reports the actual start and end times.
- The tree correction is available only at 25–45 hours from the stage
  snapshot; all other leads use the rainfall-hydrology reference. Historical
  training used snapshots 3, 6, 9, and 12 hours after HRRR initialization.
- The output is a point estimate without a calibrated uncertainty range. It
  can miss rapid rises, crests, or unusual runoff responses. Do not treat it as
  an official flood warning or a guarantee of crossing conditions.
- Validation is exploratory: it uses selected storm/control dates, overlapping
  forecast origins, and an assumed historical HRRR availability time. The
  number of scored hourly predictions is much larger than the number of
  independent storms. See [how it was evaluated](#how-the-model-was-tested).

## Quick start

### Fetch data and train

Use Python 3.12–3.14 with Poetry. From the repository root, refresh the gauge
and rainfall data and construct the training rows:

```sh
make fetch-training-data
```

This downloads the IEM gauge archive, prepares its five-minute series,
extracts available catchment-weighted AORC precipitation, chooses storm and
dry-control dates, fetches the corresponding HRRR runs, and builds the
offset-based training table. The rainfall fetch can take a while and needs
internet access.

Fit the model from those prepared files:

```sh
make train-model
```

The trained bundle is written to
`data/processed/bvkn7_live_hybrid.joblib`. Metrics, held-out predictions, and
the report are written alongside it. `train-model` does not fetch data; run
`make fetch-training-data` first when you want to refresh the inputs. See
[data notes](data/README.md) for data coverage and gaps.

### Package for Home Assistant

Build the transfer package after training:

```sh
make package-ha-app
```

The ZIP is `dist/bvkn7-stage-forecast-ha-app.zip`. Check its contents and that
it includes the current model with:

```sh
make test-ha-app
```

The bundle includes both a Supervisor App for Home Assistant OS and a Docker
Compose service for regular Linux hosts such as Ubuntu. Use the
[deployment guide](homeassistant_app/README.md) to choose the right route, and
the [Ubuntu install guide](homeassistant_app/bvkn7_stage_forecast/INSTALL-UBUNTU.md)
for the Linux host. Plain Home Assistant Container installations do not have
the Supervisor needed to install Supervisor Apps.

## How the model is set up

### Data and features

The gauge history comes from Iowa Environmental Mesonet (IEM). The gauge point
was delineated to an approximately 5.65-square-mile catchment using USGS
StreamStats; the polygon is stored at
`data/processed/bvkn7_watershed.geojson`. Hourly rainfall is averaged over
that basin instead of sampled at a single grid cell.

The model uses two layers:

1. **Rainfall-hydrology reference.** A one-reservoir stage-response equation
   combines recent low-flow stage with forecast rainfall and recession:

   ```text
   h_next = base + a * (h_now - base) + beta * rain_next
   ```

   `base` is the 10th percentile of recent stage, and the recession and runoff
   parameters are calibrated from hourly gauge and AORC rainfall data through
   2024. This is a stage-response model, not a discharge model; no validated
   rating curve is assumed.
2. **Residual tree correction.** A scikit-learn histogram gradient-boosted
   regressor learns the difference between observed future stage and the
   hydrology reference at leads 25–45 hours. Runtime applies this correction
   only when the hydrology path's local absolute slope is greater than
   0.015 ft/hour. Flatter segments keep the hydrology estimate, because the
   unrestricted tree performed poorly at finding the nearest realization
   time for low-slope stage values. The fitted trees use 100 boosting
   iterations, at most 7 leaves, a 15-row minimum leaf size, and a 0.035
   learning rate. The held-out evaluation fits tree examples through 2024;
   the deployed trees are refit through the available 2025 examples.

The tree features include current stage and its 1, 3, 6, 12, and 24-hour lags;
stage changes, slopes, and curvature over windows from 5 minutes to 24 hours;
recent stage minima, maxima, data age, and coverage; time of day and season;
and HRRR forecast-rain totals and intensity summaries through the target lead.
The model does not use retrospective AORC rainfall as a tree feature.

### Training rainfall versus live rainfall

For historical training, archived HRRR forecast cycles supply future-rain
features. Training examples use stage snapshots at HRRR initialization +3, +6,
+9, and +12 hours, reflecting different possible feed delays. The archived
HRRR files do not establish exactly when each old run became available; the
historical replay assumes those snapshots could use the selected run. This
availability assumption limits how operationally faithful the backtest is.

At runtime, the service selects the newest HRRR cycle whose basin rainfall is
complete through F48. It combines that forecast with the most recent IEM stage
history, prorates the first hourly rainfall accumulation to the portion after
the stage snapshot, and predicts through the run's F48 valid time. A stale
gauge observation or an incomplete HRRR cycle prevents a new forecast; the
service keeps its last good result and reports refresh status and errors.

AORC is a retrospective precipitation analysis. It is used to calibrate the
hydrology reference, not as information supplied to the live tree features.
MRMS rainfall coverage in the current archive is too sparse to use as a
complete antecedent series. These source differences should be kept in mind
when interpreting validation results.

### Forecast API

The reusable Python entry point is `predict_stream_stage` in
[`scripts/stream_stage_forecast.py`](scripts/stream_stage_forecast.py). It
returns a dataframe with valid time, lead, rainfall, hydrology stage, hybrid
stage, selected stage, and whether the tree correction was used.

```python
from scripts.stream_stage_forecast import predict_stream_stage

# Fetch recent gauge history and the latest complete HRRR cycle automatically.
path = predict_stream_stage()

# Or provide either or both inputs by name for replay or another caller.
path = predict_stream_stage(history=stage_history, hrrr=hrrr_run)
```

`history` must contain `utc_valid` and `stage_ft`; `hrrr` must contain
`init_utc`, `valid_utc`, and `precip_mm`. Leaving either argument out fetches
only that input. The HA service exposes current stage and the forecast path as
JSON at `/forecast`, with service status at `/health`.

## How the model was tested

Evaluation fits trees on origins through 2024 and holds out selected 2025
events. The deployed trees are then refit using examples through 2025; the
hydrology calibration remains fit through 2024. The current held-out sample
contains **5,145 overlapping long-lead predictions from 11 selected event
blocks**:

| Lead from stage snapshot | Model | MAE (ft) | RMSE (ft) |
| --- | --- | ---: | ---: |
| 25–45 h | Rainfall hydrology | 0.699 | 1.244 |
| 25–45 h | Gated hydrology + tree | 0.583 | 1.142 |

The gated hybrid reduced both MAE and RMSE in this long-lead band. This does
not establish a general improvement: forecast origins overlap, the events
were selected, and the sample is small in independent storms. Use the
hydrology-only output as a meaningful comparison.

The project also measures when a predicted stage value is next seen in the
observations. For each forecast value, it searches the smoothed observed stage
within ±24 hours for a value within ±0.05 ft. This is done for **all predicted
levels**, not just 1.5 ft. Match rates for low, moderate, and steep observed
slopes were:

| Observed slope | Hydrology match rate | Gated hybrid match rate | All forecasts matched within 12 h: hydrology / hybrid |
| --- | ---: | ---: | ---: |
| Low (≤0.015 ft/h) | 66.4% | 69.7% | 43.6% / 46.9% |
| Moderate (>0.015–0.285 ft/h) | 53.9% | 60.0% | 36.1% / 45.6% |
| Steep (>0.285 ft/h) | 40.6% | 41.1% | 28.2% / 28.4% |

This nearest-level metric better reflects timing usefulness than a stage error
alone, but the tolerance and search window are chosen settings. Other scores
show that steep rises and crest periods remain difficult, and the hydrology
reference can be preferable on flatter sections. The gate is a practical
heuristic based on the tested low-slope boundary, not a separately optimized
or independently validated threshold.

Full metrics and per-prediction comparisons are in
[`data/processed/bvkn7_live_hybrid_metrics.json`](data/processed/bvkn7_live_hybrid_metrics.json),
[`data/processed/bvkn7_live_hybrid_nearest_level_metrics.json`](data/processed/bvkn7_live_hybrid_nearest_level_metrics.json),
and [`model-initial-results.md`](model-initial-results.md). Rebuild training
inputs and model metrics with `make fetch-training-data` followed by
`make train-model`. Recreate the nearest-level timing metrics with:

```sh
poetry run python scripts/score_live_hybrid_nearest_level.py
```

## Important files

- `scripts/stream_stage_forecast.py` — forecast API and runtime model logic.
- `scripts/build_offset_training_table.py` — examples at multiple HRRR availability offsets.
- `scripts/train_hybrid_correction.py` — fit, held-out evaluation, and model bundle.
- `homeassistant_app/bvkn7_stage_forecast/` — HAOS and standalone Linux deployment files.
- `forecast-model-plan.md` — full modeling assumptions, feature plan, and data caveats.
- `data/README.md` — raw and processed data descriptions, gaps, and provenance.
- `LICENSE.md` — CC0 terms for original project material and bundled-data sources.
