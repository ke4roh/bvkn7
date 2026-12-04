#!/usr/bin/env python3
"""Prepare a regular five-minute BVKN7 series without hiding data gaps."""

import csv
from bisect import bisect_right
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw/bvkn7.csv"
OUT_DIR = ROOT / "data/processed"
SERIES = OUT_DIR / "bvkn7_5min.csv"
GAPS = OUT_DIR / "bvkn7_gaps.csv"
OFF_GRID = OUT_DIR / "bvkn7_off_grid.csv"
STEP = timedelta(minutes=5)
SHORT_GAP_MINUTES = 15
SEGMENT_BREAK_MINUTES = 15


def read_observations():
    observations = {}
    with RAW.open(newline="") as stream:
        for row in csv.DictReader(stream):
            stamp = datetime.fromisoformat(row["utc_valid"])
            value = float(row["HGIRRZZ"])
            if stamp in observations:
                raise ValueError(f"Duplicate observation at {stamp.isoformat()}")
            observations[stamp] = value
    if not observations:
        raise ValueError(f"No observations found in {RAW}")
    return sorted(observations.items())


def on_five_minute_grid(stamp):
    return stamp.second == 0 and stamp.microsecond == 0 and stamp.minute % 5 == 0


def write_csv(path, fields, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    observations = read_observations()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    on_grid = {stamp: value for stamp, value in observations if on_five_minute_grid(stamp)}
    off_grid = [
        {"utc_valid": stamp.isoformat(sep=" "), "HGIRRZZ": f"{value:g}"}
        for stamp, value in observations
        if not on_five_minute_grid(stamp)
    ]

    gaps = []
    for (left_time, _), (right_time, _) in zip(observations, observations[1:]):
        minutes = (right_time - left_time).total_seconds() / 60
        if minutes <= 5:
            continue
        both_grid = on_five_minute_grid(left_time) and on_five_minute_grid(right_time)
        action = (
            "short_gap_interpolate"
            if both_grid and minutes <= SHORT_GAP_MINUTES
            else "leave_missing"
        )
        gaps.append(
            {
                "gap_start_utc": left_time.isoformat(sep=" "),
                "gap_end_utc": right_time.isoformat(sep=" "),
                "gap_minutes": f"{minutes:g}",
                "missing_five_minute_rows": max(0, int(minutes // 5) - 1),
                "action": action,
            }
        )
    write_csv(
        GAPS,
        ["gap_start_utc", "gap_end_utc", "gap_minutes", "missing_five_minute_rows", "action"],
        gaps,
    )
    write_csv(OFF_GRID, ["utc_valid", "HGIRRZZ"], off_grid)

    first = observations[0][0].replace(second=0, microsecond=0)
    first -= timedelta(minutes=first.minute % 5)
    last = observations[-1][0].replace(second=0, microsecond=0)
    last -= timedelta(minutes=last.minute % 5)
    grid_times = []
    stamp = first
    while stamp <= last:
        grid_times.append(stamp)
        stamp += STEP

    # Only interpolate between exact-grid observations 10 or 15 minutes apart.
    imputed = {}
    grid_stamps = sorted(on_grid)
    off_grid_times = [stamp for stamp, _ in observations if not on_five_minute_grid(stamp)]
    for left_time, right_time in zip(grid_stamps, grid_stamps[1:]):
        left_value = on_grid[left_time]
        right_value = on_grid[right_time]
        minutes = (right_time - left_time).total_seconds() / 60
        has_off_grid_reading = any(left_time < stamp < right_time for stamp in off_grid_times)
        if 5 < minutes <= SHORT_GAP_MINUTES and not has_off_grid_reading:
            count = int(minutes // 5) - 1
            for step in range(1, count + 1):
                missing_time = left_time + STEP * step
                fraction = step / (count + 1)
                imputed[missing_time] = left_value + (right_value - left_value) * fraction

    rows = []
    segment = 1
    previous_observation = None
    observation_times = [stamp for stamp, _ in observations]
    observation_segments = []
    for stamp, _ in observations:
        if previous_observation is not None:
            minutes = (stamp - previous_observation).total_seconds() / 60
            if minutes > SEGMENT_BREAK_MINUTES:
                segment += 1
        observation_segments.append(segment)
        previous_observation = stamp

    for stamp in grid_times:
        observation_index = bisect_right(observation_times, stamp) - 1
        segment_id = observation_segments[observation_index] if observation_index >= 0 else 1
        value = on_grid.get(stamp)
        is_observed = value is not None
        is_imputed = stamp in imputed and not is_observed
        rows.append(
            {
                "utc_valid": stamp.isoformat(sep=" "),
                "HGIRRZZ": (
                    f"{value:g}" if is_observed else f"{imputed[stamp]:.6f}" if is_imputed else ""
                ),
                "observed": int(is_observed),
                "imputed": int(is_imputed),
                "segment_id": segment_id,
                "gap_before_minutes": "",
            }
        )

    # Put the elapsed gap on the next regular-grid observation for easy filtering.
    for row in rows:
        if row["observed"]:
            stamp = datetime.fromisoformat(row["utc_valid"])
            observation_index = bisect_right(observation_times, stamp) - 1
            if observation_index > 0:
                minutes = (stamp - observation_times[observation_index - 1]).total_seconds() / 60
                if minutes > 5:
                    row["gap_before_minutes"] = f"{minutes:g}"

    write_csv(
        SERIES,
        ["utc_valid", "HGIRRZZ", "observed", "imputed", "segment_id", "gap_before_minutes"],
        rows,
    )
    print(f"Wrote {SERIES.relative_to(ROOT)} ({len(rows):,} five-minute rows)")
    print(f"Wrote {GAPS.relative_to(ROOT)} ({len(gaps):,} observation gaps)")
    print(f"Wrote {OFF_GRID.relative_to(ROOT)} ({len(off_grid):,} off-grid observations)")
    print(
        "Grid rows: {:,} observed, {:,} interpolated, {:,} left missing; {:,} segments".format(
            sum(row["observed"] for row in rows),
            sum(row["imputed"] for row in rows),
            sum(not row["observed"] and not row["imputed"] for row in rows),
            segment,
        )
    )


if __name__ == "__main__":
    main()
