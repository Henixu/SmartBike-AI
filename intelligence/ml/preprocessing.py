"""Data cleaning and feature engineering (ML-01, ML-09, ML-10, ML-25..ML-30).

Two halves:

1. Feature engineering (``add_temporal_features``, ``build_preprocessor``):
   shared by training AND by ``predict.py``, so the exact same transformation
   runs on the training data, the test data and the records sent to Django.
2. Data preparation (``load_raw``, ``inspect``, ``validate``, ``clean``, ``run``):
   training-time only. Validates and cleans the raw Kaggle file.

Run from the project root:

    python -m intelligence.ml.preprocessing

Outputs:
    data/processed/bike_cleaned.csv
    notebooks/reports/data_quality_report.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .config import (
    CATEGORICAL_DOMAINS, CLEANED_FILE, DATETIME_COL, EXPECTED_COLUMNS,
    NUMERIC_RANGES, RAW_FILE, REPORTS_DIR,
)

# ---------------------------------------------------------------------------
# 1. Feature engineering (training + inference)
# ---------------------------------------------------------------------------

TEMPORAL_FEATURES = ["hour", "day", "month", "year", "weekday", "is_weekend",
                     "hour_sin", "hour_cos", "month_sin", "month_cos"]

# Input features a model may use. Excluded on purpose:
# - casual, registered: components of the target (leakage, ML-28)
# - day (day of month): Kaggle labels days 1-19 only, so the model would be
#   asked to extrapolate to days 20-31 in production
# - *_imputed flags: data-quality metadata, not information about demand
CATEGORICAL_FEATURES = ["season", "weather"]
BINARY_FEATURES = ["holiday", "workingday", "is_weekend"]
NUMERIC_FEATURES = ["temp", "atemp", "humidity", "windspeed",
                    "hour", "month", "year", "weekday",
                    "hour_sin", "hour_cos", "month_sin", "month_cos"]
MODEL_FEATURES = CATEGORICAL_FEATURES + BINARY_FEATURES + NUMERIC_FEATURES

# The dataset covers 2011-2012; year is encoded as an offset so the trend
# feature stays meaningful for later years.
BASE_YEAR = 2011


def add_temporal_features(df: pd.DataFrame) -> pd.DataFrame:
    """Extract calendar features from ``datetime`` (ML-25..ML-27)."""
    out = df.copy()
    dt = pd.to_datetime(out[DATETIME_COL])
    out["hour"] = dt.dt.hour
    out["day"] = dt.dt.day
    out["month"] = dt.dt.month
    out["year"] = dt.dt.year - BASE_YEAR
    out["weekday"] = dt.dt.dayofweek  # Monday = 0
    out["is_weekend"] = (out["weekday"] >= 5).astype(int)
    # Cyclical encoding: 23h is next to 0h, December is next to January.
    out["hour_sin"] = np.sin(2 * np.pi * out["hour"] / 24)
    out["hour_cos"] = np.cos(2 * np.pi * out["hour"] / 24)
    out["month_sin"] = np.sin(2 * np.pi * (out["month"] - 1) / 12)
    out["month_cos"] = np.cos(2 * np.pi * (out["month"] - 1) / 12)
    return out


def build_preprocessor(scale_numeric: bool = True) -> ColumnTransformer:
    """Reusable preprocessing (ML-29): one-hot categoricals, optional scaling.

    Linear models need ``scale_numeric=True``; tree models are indifferent.
    ``handle_unknown='ignore'`` keeps inference safe for rare categories such
    as weather == 4, which appears only once in the labelled data.
    """
    numeric = StandardScaler() if scale_numeric else "passthrough"
    return ColumnTransformer(
        transformers=[
            ("categorical", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL_FEATURES),
            ("binary", "passthrough", BINARY_FEATURES),
            ("numeric", numeric, NUMERIC_FEATURES),
        ],
        verbose_feature_names_out=False,
    )


# ---------------------------------------------------------------------------
# 2. Data preparation (training only)
# ---------------------------------------------------------------------------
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
