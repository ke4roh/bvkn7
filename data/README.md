# Historical gauge data

## Re-fetch and training commands

From the repository root, `make fetch-training-data` refreshes the IEM gauge
export, regularizes the five-minute gauge series, re-extracts available AORC
precipitation, selects storm/control dates, fetches the corresponding HRRR
cycles, and rebuilds the offset training table. Then `make train-model` fits
the live-feature hydrology residual trees from those prepared files. It does
not fetch data again. The model
artifact is `processed/bvkn7_live_hybrid.joblib`; the script also writes its
metrics JSON, held-out predictions, and prediction CSV.

The rainfall step covers the full AORC archive beginning 2022-10-24 through
the latest date supported by the extraction script, then fetches the selected
HRRR cycles (not every HRRR run). Both steps need internet access and can take
time. These outputs are exploratory: antecedent rain in historical training
rows comes from retrospective AORC, and selected HRRR cycles do not reproduce
complete historical as-issued availability. See [the model plan](../forecast-model-plan.md)
and [initial results](../model-initial-results.md) before interpreting metrics.

## BVKN7

`raw/bvkn7.csv` is the raw Iowa Environmental Mesonet DCP/HADS export for
station BVKN7. It was requested from 2022-10-24 00:00 UTC through
2026-12-04 00:00 UTC using the IEM `hads.py` download service:

```text
https://mesonet.agron.iastate.edu/cgi-bin/request/hads.py?stations=BVKN7&network=NC_DCP&sts=2022-10-24T00:00Z&ets=2026-12-04T00:00Z&what=txt&delim=comma
```

The CSV has 308,011 observations, from 2022-10-24 12:55 UTC through
2026-12-03 14:45 UTC. The only measurement column is `HGIRRZZ`; the export
contains no missing or duplicate timestamps. Most observations are five
minutes apart, though there are 37 gaps longer than one hour, including a
longest gap of about 291 days. Check and handle those gaps before training or
event analysis. The archive did not return observations through the requested
end time; the last returned observation is the end of the available record in
this export.

Source: [IEM DCP/HADS Data Download](https://mesonet.agron.iastate.edu/request/dcp/fe.phtml)

## Prepared series

Run `python scripts/prepare_bvkn7.py` to create:

- `processed/bvkn7_5min.csv`: regular five-minute timestamps, measured values,
  and `observed`, `imputed`, `segment_id`, and `gap_before_minutes` columns.
- `processed/bvkn7_gaps.csv`: one row for every interval longer than five
  minutes, with the interval, number of absent grid rows, and handling action.
- `processed/bvkn7_off_grid.csv`: the 13 source readings whose timestamps do
  not fall exactly on a five-minute boundary. Their original timestamps and
  values are preserved here rather than rounded onto the regular grid.

Only interior gaps of 10 or 15 minutes are linearly interpolated. Their rows
have `imputed=1` and should be excluded from training and forecast scoring.
Gaps longer than 15 minutes remain blank on the five-minute grid and start a
new `segment_id` at the next observation. Off-grid readings remain in their
own file and are not used for interpolation. This makes it straightforward to
avoid calculating rates, recessions, or events across missing periods. No
values are carried forward. The raw download remains unchanged.

## Catchment and precipitation

The supplied point (`35.730053, -78.894630`) was delineated with USGS
StreamStats. The snapped point is near `35.730072, -78.894639`; the delineated
catchment is approximately 5.65 square miles. The polygon is in
`processed/bvkn7_watershed.geojson`. Confirm the snapped channel and contributing
area against the site before treating the basin weights as final.

`processed/bvkn7_aorc_hourly.csv` contains hourly catchment-weighted AORC
precipitation, 2022-10-24 through 2025-12-31. It is a retrospective analysis,
not an as-issued forecast product. Empty precipitation values flag inadequate
spatial coverage. `scripts/extract_aorc_precip.py` recreates it where the annual
archive is available.

`processed/bvkn7_mrms_hourly.csv` is an initial catchment-weighted extraction
from NOAA PTE MRMS QPE Pass 2. It spans October 2022 to November 2026 but has
only 2,706 hourly rows and 894 missing/low-coverage values. Do not treat absent
hours as dry or use this as a complete antecedent rainfall series until its
sparsity and missing-value semantics are resolved. The extractor is
`scripts/extract_mrms_pte.py`.

`processed/bvkn7_hrrr_hourly.csv` contains a four-cycle extraction for August
6, 2025 (192 hourly lead values) to verify the NOAA HRRR Zarr workflow.
`scripts/extract_hrrr_precip.py` supports the 00/06/12/18 UTC cycles, which
provide F48. This small file is a pipeline check, not training coverage. The
archive's current Zarr publication timestamps cannot establish historical
as-issued availability; the training cutoff must be treated as an assumption
unless publication logs are recovered. Measure actual feed latency in
operation before claiming a 47.5-hour live horizon.

`processed/hrrr_event_dates.csv` and `processed/hrrr_fetch_dates.txt` define a
selected archive sample: major AORC rain-event clusters in 2022–2025 plus
quarterly low-rain controls. `processed/bvkn7_hrrr_selected_cycles.csv` stores
the selected HRRR runs, with extra post-August 2025 cycles listed in
`processed/hrrr_post_august_dates.txt`; `scripts/build_hrrr_training_table.py` aligns them to
observed gauge stages and creates hydrology features. The antecedent features
currently use retrospective AORC, so this table supports exploratory model
development only. `scripts/evaluate_hrrr_models.py` compares persistence, dry
recession, a calibrated one-reservoir rainfall response, and gradient-boosted
trees with 2025 events held out. Its metrics are exploratory and must not be
reported as operational validation.

The evaluation now produces hourly forecast paths for leads 1–45 and scores
errors by observed stage-slope bins and hydrograph phase, plus one-hour change
error and rise/fall direction accuracy. It also records crest
height/timing, six-hour retreat-rate error, post-crest integrated absolute
error, and falling-stage recession-tail MAE. The post-crest integral may include
a renewed rise, so use the phase-conditioned score for drainage alone. Run
`poetry run python scripts/score_hydrograph_phases.py` to recreate
`processed/bvkn7_hydrograph_phase_metrics.json`. Return-to-baseline timing is
currently censored by the 45-hour horizon in this sample.

`poetry run python scripts/score_nearest_level_time.py` scores the time distance
from each predicted stage value to the nearest observed value within ±24 hours,
using ±0.02/0.05/0.10-ft tolerances. It reports match coverage and results by
observed slope so models are compared on the same target points. Outputs are
`processed/bvkn7_nearest_level_time_metrics.json` and
`processed/bvkn7_nearest_level_time_matches.csv`.

The selected archive has 295 HRRR cycles and 219 origins with at least one
observed target; missing origin/lead labels remain where stage gaps occur. The
2025 holdout has ten scored event blocks. Residual trees reduced RMSE in all
lead bands, but direct trees did not beat the rainfall hydrology baseline at
short or medium leads. The long-lead signal needs broader event validation and
event-level uncertainty before it can support a deployment claim. See
`model-initial-results.md` for the metric table and limitations.

## August 2025 event screen

Run `poetry run python scripts/analyze_august_change.py` to recreate
`processed/august_2025_change_diagnostics.json` and
`processed/august_2025_daily.csv`. AORC estimates 199.4 mm of rain on August
6–13, and the gauge peaked at 8.65 ft on August 6 at 17:00 UTC. The hourly
minimum returned within 0.2 ft of the pre-storm 48-hour minimum in the weeks
afterward; by late August it had fallen below the pre-storm level. This shows a
large, prolonged response and subsequent recession, but does not establish a
persistent stage shift or channel change. Compare the same stage-versus-rain
response before and after the event, and check instrument/datum history.
