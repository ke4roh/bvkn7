# BVKN7 Gauge Height Forecast Model Plan

## Objective and scope

Build a site-specific forecast of BVKN7 gauge height at hourly valid times through the end of the available HRRR 48-hour cycle. The forecast predicts stage only. Crossing suitability remains a separate calculation: apply the same crossability formula to the live gauge value and to each forecast stage. This keeps the stage forecast useful for other applications and avoids treating unmeasured crossing factors as if they were observed training labels.

The modeling hypothesis is that gradient-boosted trees can improve a simple rainfall-runoff and recession forecast by learning nonlinear, site-specific corrections. That improvement must be demonstrated on held-out storms; it is not guaranteed by the method or by the amount of five-minute data.

## Forecast timing aligned to HRRR

Use the HRRR cycles that provide forecasts through forecast hour 48: 00, 06, 12, and 18 UTC. Schedule one model run for each cycle after the needed HRRR fields have actually become available. The forecast path ends at the HRRR F48 valid time.

The lead available from the live stage snapshot therefore depends on when the HRRR run is published. If the model runs 30 minutes after initialization, the forecast covers 47.5 hours from that snapshot through F48. If publication takes longer, use the actual remaining time to F48 and record it; do not label a shorter window as 47.5 hours. HRRR availability can lag initialization, especially in processed archives, so the operational data path must be measured before setting the run delay. NOAA describes HRRR as extending to 48 hours on the 00/06/12/18 UTC cycles; the archive documentation reports that processed Zarr files may appear several hours after initialization. [NCEP HRRR description](https://emc.ncep.noaa.gov/emc/pages/numerical_forecast_systems/hrrr.php), [HRRR archive details](https://mesowest.utah.edu/html/hrrr/)

The archived Zarr files can support retrospective precipitation extraction, but their present-day object timestamps do not establish when an old forecast was actually published. The historical backtest must therefore label the availability cutoff as an assumption unless an as-issued publication log is recovered. An initial archive check showed a forecast-data availability delay of about three hours; that leaves roughly 45 hours to F48. A live 47.5-hour horizon is a scheduling target only if the chosen operational HRRR feed publishes within 30 minutes. Until measured, report the actual remaining valid hours and test an operationally conservative cutoff.

Store the HRRR initialization time, data publication/arrival time, live-stage snapshot time, forecast valid time, and lead time for every forecast. Start the stage forecast at the first hourly valid time after the live snapshot and continue through F48. This produces an initial partial-hour lead followed by hourly forecasts, ending approximately 47.5 hours after a snapshot taken 30 minutes after initialization. Align the first rainfall interval explicitly: use available recent rain through the snapshot, then the HRRR hourly accumulation intervals; do not silently treat a full forecast-hour accumulation as if it began at the snapshot.

## Site and data readiness

The supplied gauge location is **35.730053, -78.894630** (latitude, longitude). Use this point to verify the BVKN7 station metadata and snap the gauge to the correct stream reach. Then verify the gauge datum and units, drainage area, and upstream catchment. Delineate that catchment from suitable elevation and hydrography data, checking that the gauge point lies on the expected channel. Area-average rainfall over the contributing catchment rather than relying on one grid cell. If the catchment or relevant upstream subareas are uncertain, retain a small set of defensible spatial aggregations and compare them in event-based validation.

The current IEM export contains 308,011 raw readings from October 2022 to December 2026. The prepared five-minute grid flags 26,994 short-gap interpolations, leaves 97,319 timestamps missing, and separates 13 off-grid observations. Use observed stage for target labels and evaluation. Exclude imputed stage from those labels. Interpolated values can be used cautiously for plots or selected derivatives, with their flags retained. Split analysis at gaps; never calculate recession rates or event response across missing periods.

Build an event inventory before fitting a complex model: independent rain events, observed stage peaks, recession limbs, seasonal coverage, usable origin times, and the amount of valid stage coverage at each forecast lead. A long record of highly correlated five-minute samples is not equivalent to many independent storms.

## Rainfall inputs: training versus operation

Keep historical rainfall analysis, as-issued rain forecasts, and realized future rainfall as distinct data products.

### Antecedent rainfall at each historical forecast origin

For model predictors, use rainfall that would have been available at that origin if a sufficiently faithful archive exists. MRMS is a candidate for recent operational precipitation, subject to verifying its historical availability, product latency, and revision behavior. AORC provides hourly, 1-km precipitation for retrospective analysis, but NOAA describes a roughly 10-day production lag to incorporate corrections. AORC is therefore useful for historical rainfall characterization and verification, but is not by itself proof of what was available to a live forecast at that time. [NOAA AORC dataset](https://registry.opendata.aws/noaa-nws-aorc/), [MRMS overview](https://www.drought.gov/data-maps-tools/multi-radar-multi-sensor-mrms)

An initial extract of the NOAA PTE MRMS Pass 2 archive produced only 2,706 catchment-hour rows from October 2022 through November 2026, including 894 missing or low-coverage hours. This sparsity must be resolved before those rows are used as antecedent totals: missing archived rows cannot be silently interpreted as zero rainfall. The current extract is retained for diagnosis, not yet approved as a complete rain series.

At runtime, antecedent rain comes from the current operational source, with product time and arrival time recorded. Prefer a historical replay of that same source and its as-of availability. If that replay cannot be reconstructed, use AORC-based antecedent features as a separate experimental track and measure the train-to-live input mismatch; do not describe it as a fully operationally faithful backtest.

### Forecast rainfall for historical training origins

For future rain predictors at each historical origin, extract the archived HRRR forecast issued before the origin, keeping its run time, lead, valid interval, and availability cutoff. Reproduce the operational rule for selecting cycles and fields. For the first partial hour after the live snapshot, use the observed-rain product through the snapshot and a documented treatment of the remaining interval; subsequent forecast accumulations must be aligned to their valid periods.

Do not substitute realized future precipitation into the operational training rows. That would teach the stage model with weather information that was unknowable at prediction time. If HRRR archive coverage or as-issued availability is incomplete for an origin or lead, mark it unavailable and exclude it from the primary operational comparison or handle it using the same fallback that will run live.

Use realized future rain from AORC or another verified analysis only for two separate purposes: evaluate HRRR precipitation errors, and run a clearly labeled perfect-rain diagnostic. The latter estimates how well the stage model might perform with perfect future precipitation; it is not a deployable forecast and is not a fair operational baseline.

### Live forecast rainfall

At each scheduled run, use the latest eligible HRRR fields that are actually available under the run-selection rule replayed during training. The 00/06/12/18 cycles cover F48; other HRRR cycles do not provide the same 48-hour coverage. If any lead is missing in the chosen product, either apply a preselected archived-and-live fallback forecast source or expose that lead as unavailable. Do not silently replace a missing forecast with observed rain or a different product used only in training. Record rain source, run ID, lead, and valid time alongside each stage forecast. NOAA's public HRRR archive starts in 2014, but forecast duration and fields vary across HRRR versions, so archive coverage must be audited over the BVKN7 period. [NOAA HRRR archive](https://registry.opendata.aws/noaa-hrrr-pds/), [HRRR archive/version notes](https://mesowest.utah.edu/html/hrrr/)

## Feature construction

Create hourly forecast origins and hourly future-stage targets. Rainfall predictors are hourly or aggregates of hourly values. Retain the original five-minute stage series to calculate recent dynamics, but align each origin and future target to a documented hourly timestamp. Use the last observed stage at the origin; do not use future stage readings in features.

### Gauge dynamics

- Current observed stage and lagged values at roughly 5 minutes, 15 minutes, 30 minutes, 1, 3, 6, 12, and 24 hours where coverage permits.
- Recent rise/fall slopes and curvature over multiple windows, calculated only within contiguous observed segments.
- Recent minima, maxima, time since a local peak, and a rising/receding indicator.
- Data age and recent-gap indicators, so a stale live observation is not treated like a fresh one.

### Antecedent wetness and rainfall-runoff response

- Catchment-average rainfall totals over the preceding 1, 3, 6, 12, 24, 72 hours, and longer wetness windows where supported.
- Antecedent precipitation index (API) features with several candidate decay time scales: prior wetness decays over time while new rain adds to it.
- A simple storage/infiltration bucket that estimates effective rainfall after losses; estimate its parameters from training folds only.
- Rainfall convolved with one or more unit-hydrograph-like response curves to represent delayed runoff and travel time from the catchment.
- Rainfall summaries by upstream subarea or travel-time band if catchment delineation supports them.
- Temperature/seasonal context if it improves winter performance or helps identify frozen-ground or snow-related runoff regimes.

These are site-calibrated hydrologic response features, not a claim to derive discharge from stage. Do not apply a discharge rating curve unless one is available and validated for this gauge.

### Forecast rainfall

For lead windows such as 0–3, 3–6, 6–12, 12–24, and 24–48 hours, include basin-total precipitation, maximum hourly intensity, number of wet hours, and timing of the main forecast rain period. If multiple forecast cycles are used within one stage forecast, retain the cycle identity and lead time as features. A calibrated precipitation correction can be tested, but it must be fitted on training events only and replayed the same way in validation and operation.

### Recession and hydrology summaries

Estimate a dry-weather exponential recession rate from observed falling limbs, for example by fitting `h(t+Δ) = h_base + (h(t) - h_base) exp(-Δ/τ)` within training data. Include the projected dry-recession stage, the estimated recession time scale, and the rainfall-driven reservoir/unit-hydrograph response. Refit or select these parameters inside each training fold; never estimate them using held-out storms.

## Models and fair comparisons

Fit and score all operational candidates on the same origins, with the same as-issued rainfall inputs and valid stage targets.

1. **Persistence:** hold the current stage constant through the horizon.
2. **Dry recession:** project stage using the fitted recession model and no future runoff.
3. **Rainfall-driven hydrology baseline:** combine antecedent wetness, effective forecast rainfall, and a simple reservoir or unit-hydrograph response, calibrated directly to stage.
4. **Gradient-boosted regression trees:** directly predict future stage from gauge dynamics, hydrology features, forecast rainfall, season, and lead time.
5. **Hybrid residual trees:** first produce the rainfall-driven hydrology forecast, then use boosted trees to predict and correct its remaining stage error.

The hybrid residual model is the preferred candidate because it preserves a useful hydrology forecast and gives the trees a narrower, site-specific correction problem. Keep the baseline and correction inspectable. Persistence and dry recession show whether rain and response features add value. A hydrology model supplied with realized future rain may be run as a perfect-rain upper-bound diagnostic, but not as the main operational competitor.

Optionally test National Water Model streamflow only after matching BVKN7 to an appropriate reach and confirming that the corresponding operational forecast is available and can be replayed as issued. NWM retrospective output is a different product and should not be passed off as an archived operational forecast; NOAA notes that retrospective simulations do not assimilate streamflow observations. [NOAA NWM retrospective dataset](https://registry.opendata.aws/nwm-archive/)

## Training and validation

For each hourly origin, train against observed future stage at each valid horizon. A missing target at one lead excludes that origin-lead pair, not necessarily every other observed lead. Keep imputed stage out of the target. Publish usable sample counts by lead and event.

Define rain events and associated recession periods from the basin rain and observed stage, then keep each entire event together in validation. Use an expanding, forward-in-time evaluation where models train on earlier events and predict later ones. Add event-blocked folds for robustness. Do not randomly split individual hours: overlapping forecast origins from the same storm are strongly dependent and would leak event behavior between training and test.

The August 6–7, 2025 event is a prespecified structural-response diagnostic. Compare pre-event, storm, and post-event stage response using consistent rainfall fields, while checking for gauge datum/reporting changes and antecedent wetness. Do not infer a channel change from one event or use a post-event indicator as a feature until independent evidence and event-held-out validation support a lasting regime shift. Keep pre/post-event scores visible even if the main model pools the record.

Tune tree depth, learning rate, number of leaves/trees, minimum leaf size, and feature selection only inside training folds. Limit model complexity to the amount of independent event data. Test both direct stage prediction and residual correction. Save fold membership, model configuration, data-source versions, and forecast-origin metadata for reproducibility.

## Evaluation and evidence of improvement

Compare each model with the baselines on the same held-out storms and leads. Report:

- Mean absolute error and root mean squared error by lead bands (1–6, 7–24, and 25–48 hours), season, storm, and rising/receding condition.
- Peak stage error and peak timing error for each fully observed event.
- Error by hydrograph phase and by observed stage-slope bins. Use a smoothed gauge slope and report at least rising limb, crest, prompt retreat, drainage tail, and flatter periods so sharp-event errors are not averaged away by quiet hours.
- One-hour stage-change error and rise/fall direction accuracy, computed on a lightly smoothed observed and forecast path. This measures timing and shape errors that can remain hidden when stage-level MAE is low.
- For every predicted stage value, find the nearest observed realization within a bounded time window (for the exploratory score: ±24 hours) and report temporal distance, stage tolerance sensitivity, and match coverage. Stratify by observed slope for fair model comparison; low-slope plateaus can make an exact crossing time non-unique.
- For each qualifying event path, report peak-height and peak-time errors, retreat-rate error, late-tail MAE, and the integrated absolute stage error over the recession tail in ft-hours. Report horizon-end stage error. A time-to-return-to-baseline score is useful only when both observed and forecast paths cross the chosen baseline during the forecast; otherwise treat it as right-censored, not as a zero error or a failed model.
- Keep ordinary MAE/RMSE as the overall reference. A slope-weighted MAE can be a secondary score after the steep-slope weighting is agreed; do not replace the ordinary score with an arbitrary weight formula.
- Coverage: number of valid origins, event count, and stage-target coverage at every lead.
- The results after applying the existing crossability formula to live and forecast stage: favorable-window timing, minutes incorrectly forecast as crossable, and missed favorable minutes. Keep these as derived decision metrics, not the model target.
- Event-level uncertainty intervals for differences against the rainfall-driven baseline, using resampling by whole event rather than by hour.

Claim improvement only if the boosted or hybrid model reduces error on held-out events at useful leads, behaves sensibly around peaks and recessions, and does not materially worsen the crossability error measure. If gains are within event-to-event uncertainty or depend on a few storms, retain the simpler baseline and describe the evidence as inconclusive.

## Forecast uncertainty

Start with a central stage forecast and calibrated lower/upper stage bands. Calibrate uncertainty on held-out events, by lead if data supports it. Apply the same crossability formula to the central and band forecasts so users can distinguish a robust favorable window from one sensitive to stage uncertainty. Assess HRRR rainfall errors separately; forecast-rain uncertainty is a source of stage uncertainty.

## Delivery sequence

1. Confirm gauge metadata, datum/units, catchment, usable observed-stage periods, and independent-event count.
2. Build a rain/stage event inventory and audit MRMS/AORC history and HRRR archive completeness, publication latency, forecast cycle selection, and lead coverage.
3. Create time-aligned, as-of historical forecast-origin rows; preserve raw inputs, product versions, timestamps, and missingness flags.
4. Implement persistence, recession, and rainfall-driven hydrology baselines.
5. Run event-blocked and forward-in-time validation for direct gradient boosting and hydrology-residual correction.
6. Assess stage accuracy, crossability-derived errors, uncertainty, and data coverage. Keep the simplest model that produces a repeatable held-out improvement.
7. Deploy on the 00/06/12/18 UTC HRRR schedule, trigger only after required forecast fields arrive, publish the stage path through F48, and log the exact remaining lead from the live-stage snapshot.

## Alternative if the data do not support boosted trees

If the record has too few independent storms, archive reconstruction is not faithful, or trees fail to beat the rainfall-driven baseline, use the site-calibrated recession plus effective-rainfall reservoir/unit-hydrograph model by itself. A small residual correction can be reconsidered as more observed seasons accumulate. Do not force a complex model or claim improvement without event-held-out evidence.

## Initial execution findings (2026-12-03)

The first selected-event backtest used 295 retrieved HRRR cycles, 219 origins with at least one observed target, and ten held-out 2025 event blocks. It found no consistent MAE advantage for direct gradient-boosted trees over the rainfall-driven stage baseline. Hydrology-plus-residual trees reduced RMSE across the tested lead bands and showed a lower long-lead MAE, but this remains exploratory because antecedent predictors use retrospective AORC and the historical HRRR publication cutoff is assumed. Shape-aware scoring found larger errors at steeper stage changes and lower drainage-tail error for the hybrid, while nearest-level timing scores favor hydrology at low slopes; details are in `model-initial-results.md` and the processed metrics. Forecast error spiked on the August 6 extreme event but was low on a small set of later post-event origins; the evidence does not show a persistent accuracy decline after August 7. The gauge returned to its pre-storm low range within about 16 days, with no persistent upward offset. For the user's current informative use, keep the current rainfall replay and report both hydrology and hybrid performance by slope and tail. Revisit rainfall availability only if moving to formal operational validation.
