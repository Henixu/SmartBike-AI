"""Create our own labelled train/test files (Epic ML-02).

Run from the ``machine_learning`` directory after ``src.data_preparation``:

    python -m src.make_splits

Split strategy: whole days are held out, never individual hours. Adjacent
hours are strongly correlated, so a row-level random split would put 08:00
in train and 09:00 of the same day in test and overstate model quality.
For every (year, month) we draw TEST_DAYS_PER_MONTH days with a fixed seed,
which keeps every season and month represented in both partitions.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp

from .config import (
    CLEANED_FILE, DATETIME_COL, FEATURE_SCHEMA_FILE, LEAKAGE_COLS, RANDOM_SEED,
    REPORTS_DIR, TARGET, TEST_DAYS_PER_MONTH, TEST_FILE, TRAIN_FILE,
)
from .feature_engineering import (
    BASE_YEAR, BINARY_FEATURES, CATEGORICAL_FEATURES, MODEL_FEATURES, NUMERIC_FEATURES,
)


def load_cleaned(path=CLEANED_FILE) -> pd.DataFrame:
    return pd.read_csv(path, parse_dates=[DATETIME_COL])


def select_test_days(df: pd.DataFrame, days_per_month: int = TEST_DAYS_PER_MONTH,
                     seed: int = RANDOM_SEED) -> set:
    rng = np.random.default_rng(seed)
    dates = df[DATETIME_COL].dt.normalize()
    test_days = set()
    for _, month_dates in dates.groupby([dates.dt.year, dates.dt.month]):
        unique_days = np.sort(month_dates.unique())
        chosen = rng.choice(unique_days, size=min(days_per_month, len(unique_days)), replace=False)
        test_days.update(pd.Timestamp(d) for d in chosen)
    return test_days


def split(df: pd.DataFrame, seed: int = RANDOM_SEED) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (train, test) with columns: datetime, MODEL_FEATURES, target."""
    test_days = select_test_days(df, seed=seed)
    is_test = df[DATETIME_COL].dt.normalize().isin(test_days)
    # datetime is kept as an identifier for traceability, not as a feature.
    columns = [DATETIME_COL, *MODEL_FEATURES, TARGET]
    return df.loc[~is_test, columns].reset_index(drop=True), df.loc[is_test, columns].reset_index(drop=True)


def validate_split(train: pd.DataFrame, test: pd.DataFrame, source_rows: int) -> dict:
    """Split validation (ML-19) and leakage/target checks (ML-20)."""
    train_days = set(train[DATETIME_COL].dt.normalize())
    test_days = set(test[DATETIME_COL].dt.normalize())

    def target_stats(s: pd.Series) -> dict:
        return {"mean": round(s.mean(), 2), "std": round(s.std(), 2), "min": int(s.min()),
                "q25": float(s.quantile(.25)), "median": float(s.median()),
                "q75": float(s.quantile(.75)), "max": int(s.max())}

    ks = ks_2samp(train[TARGET], test[TARGET])
    checks = {
        "rows_preserved": len(train) + len(test) == source_rows,
        "no_timestamp_overlap": not set(train[DATETIME_COL]) & set(test[DATETIME_COL]),
        "no_day_overlap": not train_days & test_days,
        "no_leakage_columns": not set(LEAKAGE_COLS) & set(MODEL_FEATURES),
        "target_not_in_features": TARGET not in MODEL_FEATURES,
        "no_missing_values": not (train.isna().any().any() or test.isna().any().any()),
        "all_months_in_test": test[DATETIME_COL].dt.to_period("M").nunique()
                              == train[DATETIME_COL].dt.to_period("M").nunique(),
    }
    return {
        "seed": RANDOM_SEED,
        "strategy": f"{TEST_DAYS_PER_MONTH} whole days per (year, month) held out for test",
        "train_rows": len(train),
        "test_rows": len(test),
        "test_fraction": round(len(test) / source_rows, 4),
        "train_days": len(train_days),
        "test_days": len(test_days),
        "target_train": target_stats(train[TARGET]),
        "target_test": target_stats(test[TARGET]),
        "target_ks_test": {"statistic": round(float(ks.statistic), 4), "pvalue": round(float(ks.pvalue), 4)},
        "season_share_train": train["season"].value_counts(normalize=True).sort_index().round(3).to_dict(),
        "season_share_test": test["season"].value_counts(normalize=True).sort_index().round(3).to_dict(),
        "checks": checks,
        "all_checks_passed": all(checks.values()),
    }


def feature_schema() -> dict:
    """Feature names and preprocessing configuration (ML-21)."""
    return {
        "target": TARGET,
        "identifier": DATETIME_COL,
        "features": MODEL_FEATURES,
        "categorical_features": CATEGORICAL_FEATURES,
        "binary_features": BINARY_FEATURES,
        "numeric_features": NUMERIC_FEATURES,
        "excluded_columns": {
            "casual": "component of the target (leakage)",
            "registered": "component of the target (leakage)",
            "day": "day of month: labelled data only covers days 1-19",
            "humidity_imputed": "data-quality flag",
            "atemp_imputed": "data-quality flag",
        },
        "derived_features": {
            "hour": "datetime.hour",
            "month": "datetime.month",
            "year": f"datetime.year - {BASE_YEAR}",
            "weekday": "datetime.dayofweek (Monday = 0)",
            "is_weekend": "weekday >= 5",
            "hour_sin/hour_cos": "sin/cos(2*pi*hour/24)",
            "month_sin/month_cos": "sin/cos(2*pi*(month-1)/12)",
        },
        "preprocessing": {
            "categorical": "OneHotEncoder(handle_unknown='ignore')",
            "binary": "passthrough",
            "numeric": "StandardScaler for linear models, passthrough for tree models",
        },
        "split": {"seed": RANDOM_SEED, "test_days_per_month": TEST_DAYS_PER_MONTH},
    }


def run():
    df = load_cleaned()
    train, test = split(df)
    report = validate_split(train, test, len(df))
    if not report["all_checks_passed"]:
        raise RuntimeError(f"Split validation failed: {report['checks']}")

    TRAIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    train.to_csv(TRAIN_FILE, index=False)
    test.to_csv(TEST_FILE, index=False)
    FEATURE_SCHEMA_FILE.write_text(json.dumps(feature_schema(), indent=2))
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "split_validation_report.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report, indent=2, default=str))
    print(f"\nSaved {TRAIN_FILE} {train.shape} and {TEST_FILE} {test.shape}")


if __name__ == "__main__":
    run()
