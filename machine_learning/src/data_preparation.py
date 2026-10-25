"""Load, validate and clean the raw Kaggle Bike Sharing data (Epic ML-01).

Run from the ``machine_learning`` directory:

    python -m src.data_preparation

Outputs:
    data/processed/bike_cleaned.csv
    reports/data_quality_report.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from .config import (
    CATEGORICAL_DOMAINS, CLEANED_FILE, DATETIME_COL, EXPECTED_COLUMNS,
    NUMERIC_RANGES, RAW_FILE, REPORTS_DIR,
)
from .feature_engineering import add_temporal_features

# atemp ("feels like") should not drift this far from temp; larger gaps are
# sensor faults (e.g. a whole day stuck at 12.12 while temp is ~27).
ATEMP_MAX_GAP = 10.0


def load_raw(path=RAW_FILE) -> pd.DataFrame:
    df = pd.read_csv(path)
    missing = set(EXPECTED_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"Raw dataset is missing columns: {sorted(missing)}")
    df[DATETIME_COL] = pd.to_datetime(df[DATETIME_COL], errors="raise")
    return df


def inspect(df: pd.DataFrame) -> dict:
    """Initial data report (ML-03) and data-quality checks (ML-04)."""
    span = df[DATETIME_COL]
    full_range = pd.date_range(span.min().floor("D"), span.max().ceil("D"), freq="h", inclusive="left")
    labelled_days = set(span.dt.normalize())
    expected_hours = full_range[full_range.normalize().isin(labelled_days)]
    missing_hours = expected_hours.difference(span)
    return {
        "rows": int(len(df)),
        "columns": int(df.shape[1]),
        "dtypes": {c: str(t) for c, t in df.dtypes.items()},
        "datetime_range": [str(span.min()), str(span.max())],
        "labelled_days": len(labelled_days),
        "missing_values": {c: int(n) for c, n in df.isna().sum().items()},
        "duplicated_rows": int(df.duplicated().sum()),
        "duplicated_timestamps": int(span.duplicated().sum()),
        "missing_hours_within_labelled_days": int(len(missing_hours)),
        "missing_hours_sample": [str(t) for t in missing_hours[:10]],
    }


def validate(df: pd.DataFrame) -> dict:
    """Apply the validation rules (ML-05). Returns violation counts per rule."""
    issues: dict[str, int] = {}
    for col, domain in CATEGORICAL_DOMAINS.items():
        issues[f"{col}_outside_domain"] = int((~df[col].isin(domain)).sum())
    for col, (lo, hi) in NUMERIC_RANGES.items():
        bad = pd.Series(False, index=df.index)
        if lo is not None:
            bad |= df[col] < lo
        if hi is not None:
            bad |= df[col] > hi
        issues[f"{col}_out_of_range"] = int(bad.sum())

    issues["count_not_equal_casual_plus_registered"] = int(
        (df["count"] != df["casual"] + df["registered"]).sum()
    )
    weekday = df[DATETIME_COL].dt.dayofweek < 5
    expected_workingday = (weekday & (df["holiday"] == 0)).astype(int)
    issues["workingday_inconsistent_with_calendar"] = int((expected_workingday != df["workingday"]).sum())
    issues["holiday_and_workingday_both_1"] = int(((df["holiday"] == 1) & (df["workingday"] == 1)).sum())
    # In this dataset season follows calendar quarters (Jan-Mar = 1 ... Oct-Dec = 4).
    expected_season = (df[DATETIME_COL].dt.month - 1) // 3 + 1
    issues["season_inconsistent_with_month"] = int((expected_season != df["season"]).sum())
    issues["humidity_zero"] = int((df["humidity"] == 0).sum())
    issues["atemp_temp_gap_gt_10"] = int(((df["atemp"] - df["temp"]).abs() > ATEMP_MAX_GAP).sum())
    issues["windspeed_zero"] = int((df["windspeed"] == 0).sum())
    issues["weather_4_rows"] = int((df["weather"] == 4).sum())
    return issues


def clean(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Clean without changing the meaning of any variable (ML-08).

    - Exact duplicate rows and duplicate timestamps are dropped (none expected).
    - Physically impossible sensor readings (humidity == 0, atemp stuck far
      from temp) are set to NaN and filled by time interpolation. A boolean
      flag column records every imputed value.
    - windspeed == 0 is kept: calm air is a valid reading and we cannot tell
      genuine zeros from missing readings.
    - weather == 4 (a single row) is kept as a legitimate category.
    - Missing hours are not fabricated: a missing hour has no observed demand.
    """
    log: dict[str, int] = {}
    out = df.sort_values(DATETIME_COL).reset_index(drop=True)

    before = len(out)
    out = out.drop_duplicates().drop_duplicates(subset=DATETIME_COL, keep="first")
    log["dropped_duplicate_rows"] = before - len(out)

    out["humidity_imputed"] = out["humidity"] == 0
    out["atemp_imputed"] = (out["atemp"] - out["temp"]).abs() > ATEMP_MAX_GAP
    log["humidity_imputed"] = int(out["humidity_imputed"].sum())
    log["atemp_imputed"] = int(out["atemp_imputed"].sum())

    out["humidity"] = out["humidity"].astype(float).mask(out["humidity_imputed"])
    out["atemp"] = out["atemp"].mask(out["atemp_imputed"])
    indexed = out.set_index(DATETIME_COL)
    for col in ("humidity", "atemp"):
        indexed[col] = indexed[col].interpolate(method="time", limit_direction="both")
    out = indexed.reset_index()
    out["humidity"] = out["humidity"].round().astype(int)
    out["atemp"] = out["atemp"].round(3)

    if out.isna().any().any():
        raise ValueError("Cleaning left missing values behind")
    return out, log


def run() -> pd.DataFrame:
    raw = load_raw()
    report = {
        "source": str(RAW_FILE.name),
        "inspection": inspect(raw),
        "validation_raw": validate(raw),
    }
    cleaned, cleaning_log = clean(raw)
    cleaned = add_temporal_features(cleaned)
    report["cleaning"] = cleaning_log
    report["validation_cleaned"] = validate(cleaned)
    report["cleaned_shape"] = list(cleaned.shape)

    CLEANED_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    cleaned.to_csv(CLEANED_FILE, index=False)
    (REPORTS_DIR / "data_quality_report.json").write_text(json.dumps(report, indent=2, default=_json_default))
    print(json.dumps(report, indent=2, default=_json_default))
    print(f"\nSaved {CLEANED_FILE} {cleaned.shape}")
    return cleaned


def _json_default(obj):
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    return str(obj)


if __name__ == "__main__":
    run()
