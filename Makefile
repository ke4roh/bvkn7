.PHONY: help package-ha-app test-ha-app fetch-gauge-data fetch-rain-data \
	fetch-training-data train-model

HA_APP_ARCHIVE := dist/bvkn7-stage-forecast-ha-app.zip

help:
	@printf '%s\n' \
	  'fetch-training-data  Refresh gauge/rain data and rebuild training rows' \
	  'train-model          Fit the hybrid model from fetched/prepared data' \
	  'package-ha-app  Build the transferable Home Assistant App ZIP' \
	  'test-ha-app     Build the ZIP and verify its contents and required files'

fetch-gauge-data:
	poetry run python scripts/fetch_bvkn7.py
	poetry run python scripts/prepare_bvkn7.py

fetch-rain-data:
	poetry run python scripts/extract_aorc_precip.py
	poetry run python scripts/select_hrrr_event_dates.py
	cat data/processed/hrrr_fetch_dates.txt data/processed/hrrr_post_august_dates.txt | sort -u > data/processed/hrrr_training_dates.txt
	poetry run python scripts/extract_hrrr_precip.py --dates-file data/processed/hrrr_training_dates.txt --output data/processed/bvkn7_hrrr_selected_cycles.csv

fetch-training-data: fetch-gauge-data fetch-rain-data
	poetry run python scripts/build_offset_training_table.py

train-model:
	poetry run python scripts/train_hybrid_correction.py

package-ha-app:
	poetry run python scripts/package_home_assistant_app.py

test-ha-app: package-ha-app
	poetry run python scripts/check_home_assistant_app.py $(HA_APP_ARCHIVE)
