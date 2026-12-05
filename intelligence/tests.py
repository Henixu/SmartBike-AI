"""Tests for the ML pipeline: cleaning, features, split (QA-01, QA-02), training and saving (US-04, US-05)."""
import joblib
import numpy as np
import pandas as pd
import pytest

from intelligence.ml.config import LEAKAGE_COLS, MODEL_FILE, RAW_FILE, TARGET
from intelligence.ml.make_splits import select_test_days, split, validate_split
from intelligence.ml.preprocessing import (
    MODEL_FEATURES, add_temporal_features, build_preprocessor, clean, load_raw, validate,
)
from intelligence.ml.train import build_all_models, evaluate_model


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


# --- US-04: training and comparison ------------------------------------------

def test_evaluate_model_known_values():
    perfect = evaluate_model([10, 20, 30], [10, 20, 30])
    assert perfect == {"mae": 0, "mse": 0, "rmse": 0, "r2": 1}
    off = evaluate_model([10, 20], [12, 16])  # misses of 2 and 4
    assert off["mae"] == 3 and off["mse"] == 10 and off["rmse"] == pytest.approx(3.16, abs=0.01)
    assert evaluate_model([5, 8], [-3, 8]) == evaluate_model([5, 8], [0, 8])  # negative predictions are clipped


@pytest.fixture(scope="module")
def trained(cleaned):
    train, test = split(cleaned)
    models = build_all_models()
    fitted = {name: models[name].fit(train[MODEL_FEATURES], train[TARGET]) for name in ("ridge", "xgboost")}
    return fitted, test


def test_the_three_models_are_built():
    assert list(build_all_models()) == ["ridge", "random_forest", "xgboost"]


def test_xgboost_beats_ridge(trained):
    fitted, test = trained
    scores = {name: evaluate_model(test[TARGET], model.predict(test[MODEL_FEATURES])) for name, model in fitted.items()}
    assert scores["xgboost"]["r2"] > 0.9 > scores["ridge"]["r2"]
    assert scores["xgboost"]["rmse"] < scores["ridge"]["rmse"]


# --- US-05: saving with joblib -------------------------------------------------

def test_model_survives_joblib_round_trip(trained, tmp_path):
    model = trained[0]["xgboost"]
    sample = trained[1][MODEL_FEATURES].head(50)
    joblib.dump(model, tmp_path / "model.pkl")
    reloaded = joblib.load(tmp_path / "model.pkl")
    np.testing.assert_allclose(reloaded.predict(sample), model.predict(sample))


@pytest.mark.skipif(not MODEL_FILE.exists(), reason="run python -m intelligence.ml.train first")
def test_saved_model_predicts_from_raw_records():
    from intelligence.ml.predict import predict_hourly_rentals

    weather = {"season": 3, "holiday": 0, "workingday": 1, "weather": 1,
               "temp": 25.0, "atemp": 28.0, "humidity": 50, "windspeed": 10.0}
    rush_hour, night = predict_hourly_rentals([{"datetime": "2012-07-10 08:00:00", **weather},
                                               {"datetime": "2012-07-10 04:00:00", **weather}])
    assert rush_hour > night >= 0


@pytest.mark.skipif(not MODEL_FILE.exists(), reason="run python -m intelligence.ml.train first")
@pytest.mark.parametrize("model_key", ["ridge", "random_forest", "xgboost"])
def test_each_saved_model_can_be_chosen(model_key):
    from intelligence.ml.predict import predict_hourly_rentals

    weather = {"season": 3, "holiday": 0, "workingday": 1, "weather": 1,
               "temp": 25.0, "atemp": 28.0, "humidity": 50, "windspeed": 10.0}
    [count] = predict_hourly_rentals([{"datetime": "2012-07-10 08:00:00", **weather}], model_key=model_key)
    assert count >= 0


def test_an_unknown_model_key_is_refused():
    from intelligence.ml.predict import predict_hourly_rentals

    with pytest.raises(ValueError):
        predict_hourly_rentals([], model_key="neural_network")


# --- US-07: stored predictions -------------------------------------------------

@pytest.mark.django_db
def test_demand_prediction_round_trip_uses_local_hour():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from django.conf import settings

    from intelligence.models import DemandPrediction

    local_8am = datetime(2026, 7, 10, 8, tzinfo=ZoneInfo(settings.TIME_ZONE))
    saved = DemandPrediction.objects.create(
        target_datetime=local_8am, season=3, workingday=True, weather=1,
        temp=25, atemp=28, humidity=50, windspeed=10, predicted_count=480.0, model_name="xgboost",
    )
    record = DemandPrediction.objects.get(pk=saved.pk).as_model_input()
    assert record["datetime"].hour == 8  # stored in UTC, sent to the model in local time
    assert add_temporal_features(pd.DataFrame([record]))[MODEL_FEATURES].notna().all().all()
