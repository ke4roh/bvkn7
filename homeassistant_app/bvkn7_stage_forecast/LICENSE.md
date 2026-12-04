# License and data sources

`SPDX-License-Identifier: CC0-1.0`

## Original project material: CC0 1.0

Unless identified below as third-party material, the authors dedicate to the
public domain all copyright and related rights they hold in the original
source code, documentation, and project-created model artifact in this
repository, under the [CC0 1.0 Universal Public Domain Dedication](https://creativecommons.org/publicdomain/zero/1.0/).

This dedication covers only rights held by the project authors. It does not
change the status or terms of source data, third-party software, trademarks,
patents, or other rights that may apply to included or referenced material.
No endorsement by IEM, NOAA/NWS, USGS, or Iowa State University is implied.

## Data packaged with the Home Assistant service

The HA transfer bundle contains these two data artifacts:

| Packaged file | Source and use | Rights and attribution |
| --- | --- | --- |
| `data/processed/bvkn7_watershed.geojson` | Basin polygon delineated for the supplied BVKN7 gauge coordinates using USGS StreamStats. | USGS identifies StreamStats materials as public domain. Cite the program as U.S. Geological Survey, 2019, *The StreamStats program*, accessed 2026-12-04. [USGS citation guidance](https://www.usgs.gov/streamstats/how-should-streamstats-be-cited) |
| `data/processed/bvkn7_live_hybrid.joblib` | Project-trained model artifact. It is fitted using BVKN7 gauge observations and archived HRRR precipitation; the rainfall-hydrology calibration also uses AORC precipitation. | The model artifact is project-created and is included in the CC0 dedication only to the extent of rights the authors hold. The underlying source datasets retain their own public-domain status, attribution requests, and disclaimers; see the source list below. |

The bundle does not include the raw gauge archive, full AORC or HRRR datasets,
or the Python dependencies. `requirements.txt` identifies dependencies fetched
from their respective package maintainers; each dependency remains under its
own license.

## Upstream data sources

These sources are not relicensed by this repository's CC0 dedication:

| Source | Use in this project | Source terms and credit |
| --- | --- | --- |
| [Iowa Environmental Mesonet (IEM), DCP/HADS](https://mesonet.agron.iastate.edu/request/dcp/fe.phtml) | Observed BVKN7 stage used in training and live forecasts. | IEM states that its materials are public domain and asks users to attribute the Iowa Environmental Mesonet of Iowa State University. [IEM terms](https://mesonet.agron.iastate.edu/disclaimer.php) |
| [NOAA/NWS Office of Water Prediction AORC](https://registry.opendata.aws/noaa-nws-aorc/) | Retrospective catchment rainfall used to calibrate the hydrology reference. AORC is not a live tree feature. | Public domain, with a request to attribute NOAA/NWS/OWP and not imply NOAA endorsement or present modified material as official. Suggested acknowledgment: “Data/image provided by the NOAA/NWS/OWP Silver Spring, Maryland, USA: https://hydrology.nws.noaa.gov/aorc-historic/”. [AORC terms](https://hydrology.nws.noaa.gov/pub/AORC/V1.1/AORC_license_disclaimer.pdf) |
| [NOAA/NWS/NCEP High-Resolution Rapid Refresh (HRRR)](https://registry.opendata.aws/noaa-hrrr-pds/) | Archived forecast precipitation used to fit tree corrections; the live service reads basin-weighted HRRR forecast precipitation. | NOAA data are openly available and NOAA requests attribution for use or dissemination of unaltered data. Do not imply NOAA endorsement or present modified data as original NOAA data. The Zarr archive used here is documented by the University of Utah HRRR archive. [NOAA archive terms](https://github.com/awslabs/open-data-registry/blob/main/datasets/noaa-hrrr-pds.yaml) · [HRRR Zarr archive](https://mesowest.utah.edu/html/hrrr/) |
| [USGS StreamStats](https://streamstats.usgs.gov/ss/) | Source of the catchment delineation represented by the bundled GeoJSON. | USGS source material is public domain; cite StreamStats as described above. [USGS citation guidance](https://www.usgs.gov/streamstats/how-should-streamstats-be-cited) |

The source providers disclaim warranties and do not guarantee data
availability or fitness for a particular purpose. Forecasts and derived
rainfall products in this repository are modified analyses, not official
NOAA/NWS or USGS products.
