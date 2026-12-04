#!/usr/bin/env python3
"""Select storm-centered and dry-season HRRR dates from retrospective AORC rain."""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAIN = ROOT / "data/processed/bvkn7_aorc_hourly.csv"
OUTPUT = ROOT / "data/processed/hrrr_event_dates.csv"
DATE_LIST = ROOT / "data/processed/hrrr_fetch_dates.txt"


def main():
    frame = pd.read_csv(RAIN, parse_dates=["utc_valid"])
    frame["precip_mm"] = pd.to_numeric(frame["precip_mm"], errors="coerce")
    daily = frame.groupby(frame.utc_valid.dt.date).precip_mm.sum(min_count=24).dropna()
    wet = [(pd.Timestamp(day), float(value)) for day, value in daily.items() if value >= 20.0]
    clusters = []
    for day, amount in wet:
        if not clusters or (day - clusters[-1][-1][0]).days > 3:
            clusters.append([])
        clusters[-1].append((day, amount))
    storm_clusters = []
    for cluster in clusters:
        peak_day, peak_rain = max(cluster, key=lambda item: item[1])
        storm_clusters.append((peak_day, peak_rain, cluster[0][0]))
    chosen = []
    for year in sorted({item[0].year for item in storm_clusters}):
        chosen.extend(sorted((item for item in storm_clusters if item[0].year == year),
                             key=lambda item: item[1], reverse=True)[:8])
    selected = {}
    for number, (peak_day, peak_rain, first_day) in enumerate(sorted(chosen), 1):
        for day in {first_day - pd.Timedelta(days=1), peak_day}:
            selected[day.date()] = f"storm_{number:02d}_peak_{peak_rain:.1f}mm"
    # Add one low-rain control per quarter, chosen from complete AORC coverage.
    for quarter, series in pd.Series(daily).groupby(pd.PeriodIndex(daily.index, freq="Q")):
        candidates = series[series < 3]
        if len(candidates):
            day = pd.Timestamp(candidates.idxmin()).date()
            selected.setdefault(day, "dry_control")
    out = pd.DataFrame([{"date": day.isoformat(), "reason": reason} for day, reason in sorted(selected.items())])
    out.to_csv(OUTPUT, index=False)
    DATE_LIST.write_text("\n".join(out["date"]) + "\n")
    print(f"Selected {len(out)} dates around {len(chosen)} major rain-event clusters plus dry controls")
    print(f"Wrote {OUTPUT.relative_to(ROOT)} and {DATE_LIST.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
