"""Tests for data cleaning, feature engineering and the custom split (QA-01, QA-02)."""
import pandas as pd
import pytest

from src.config import LEAKAGE_COLS, RAW_FILE, TARGET
from src.data_preparation import clean, load_raw, validate
from src.feature_engineering import MODEL_FEATURES, add_temporal_features, build_preprocessor
from src.make_splits import select_test_days, split, validate_split


@pytest.fixture(scope="module")
def raw():
    return load_raw(RAW_FILE)


@pytest.fixture(scope="module")
def cleaned(raw):
    df, _ = clean(raw)
    return add_temporal_features(df)


def test_raw_dataset_has_expected_shape(raw):
    assert raw.shape == (10886, 12)


def test_cleaning_keeps_every_row_and_original_columns(raw, cleaned):
    assert len(cleaned) == len(raw)
    assert set(raw.columns) <= set(cleaned.columns)
    assert not cleaned.isna().any().any()


def test_cleaning_fixes_sensor_faults_only(raw, cleaned):
    issues = validate(cleaned)
    assert issues["humidity_zero"] == 0
    assert issues["atemp_temp_gap_gt_10"] == 0
    # Target and untouched columns are unchanged
    merged = raw.merge(cleaned, on="datetime", suffixes=("_raw", ""))
    for col in ["count", "casual", "registered", "temp", "windspeed", "season", "weather"]:
        assert (merged[f"{col}_raw"] == merged[col]).all(), col
    assert cleaned.loc[cleaned["humidity_imputed"], "humidity"].between(1, 100).all()


def test_cleaning_drops_duplicates():
    df = pd.DataFrame({
        "datetime": pd.to_datetime(["2011-01-01 00:00", "2011-01-01 00:00", "2011-01-01 01:00"]),
        "season": 1, "holiday": 0, "workingday": 0, "weather": 1,
        "temp": 10.0, "atemp": 12.0, "humidity": 50, "windspeed": 5.0,
        "casual": 1, "registered": 2, "count": 3,
    })
    out, log = clean(df)
    assert len(out) == 2
    assert log["dropped_duplicate_rows"] == 1


def test_temporal_features():
    df = pd.DataFrame({"datetime": ["2012-12-29 23:00:00", "2011-01-03 00:00:00"]})
    out = add_temporal_features(df)
    assert out["hour"].tolist() == [23, 0]
    assert out["year"].tolist() == [1, 0]
    assert out["weekday"].tolist() == [5, 0]  # Saturday, Monday
    assert out["is_weekend"].tolist() == [1, 0]
    assert out["hour_sin"].between(-1, 1).all()


def test_model_features_exclude_leakage():
    assert TARGET not in MODEL_FEATURES
    assert not set(LEAKAGE_COLS) & set(MODEL_FEATURES)


def test_split_is_reproducible_and_leak_free(cleaned):
    assert select_test_days(cleaned, seed=42) == select_test_days(cleaned, seed=42)
    assert select_test_days(cleaned, seed=42) != select_test_days(cleaned, seed=7)
    train, test = split(cleaned)
    report = validate_split(train, test, len(cleaned))
    assert report["all_checks_passed"], report["checks"]
    assert 0.18 < report["test_fraction"] < 0.24
    assert not set(LEAKAGE_COLS) & set(train.columns)


def test_preprocessor_handles_unseen_category(cleaned):
    train, _ = split(cleaned)
    pre = build_preprocessor().fit(train[MODEL_FEATURES])
    sample = train[MODEL_FEATURES].head(1).copy()
    sample["weather"] = 9
    assert pre.transform(sample).shape[1] == pre.transform(train[MODEL_FEATURES].head(1)).shape[1]
