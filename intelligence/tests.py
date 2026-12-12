"""Tests of the ML pipeline (intelligence/ml/pipeline.py): features, models, metrics, saved models."""
import joblib
import numpy as np
import pandas as pd
import pytest
from sklearn.model_selection import GroupShuffleSplit

from intelligence.ml.pipeline import (
    FEATURES, MODEL_FILE, TARGET, TRAIN_CSV, XGBRegressor, add_features, evaluate, make_model,
)

WEATHER = {"season": 3, "holiday": 0, "workingday": 1, "weather": 1,
           "temp": 25.0, "atemp": 28.0, "humidity": 50, "windspeed": 10.0}


def test_train_csv_is_the_labelled_kaggle_file():
    df = pd.read_csv(TRAIN_CSV)
    assert df.shape == (10886, 12)
    assert TARGET == "count" and TARGET in df.columns


def test_features_never_contain_the_target_or_its_components():
    assert not {"count", "casual", "registered", "datetime"} & set(FEATURES)


def test_add_features():
    out = add_features(pd.DataFrame({"datetime": ["2012-12-29 23:00:00", "2011-01-03 00:00:00"]}))
    assert out["hour"].tolist() == [23, 0]
    assert out["year"].tolist() == [1, 0]
    assert out["weekday"].tolist() == [5, 0]  # Saturday, Monday
    assert out["month"].tolist() == [12, 1]


def test_evaluate_known_values():
    assert evaluate([10, 20, 30], [10, 20, 30]) == {"mae": 0, "mse": 0, "rmse": 0, "rmsle": 0, "r2": 1}
    off = evaluate([10, 20], [12, 16])  # misses of 2 and 4
    assert off["mae"] == 3 and off["mse"] == 10 and off["rmse"] == pytest.approx(3.16, abs=0.01)
    assert evaluate([5, 8], [-3, 8]) == evaluate([5, 8], [0, 8])  # negative predictions are clipped


@pytest.fixture(scope="module")
def fitted():
    df = add_features(pd.read_csv(TRAIN_CSV, parse_dates=["datetime"]))
    X, y = df[FEATURES], df[TARGET]
    train, test = next(GroupShuffleSplit(test_size=0.2, random_state=42).split(X, y, groups=df["datetime"].dt.normalize()))
    assert not set(df["datetime"].dt.normalize().iloc[train]) & set(df["datetime"].dt.normalize().iloc[test])
    model = make_model(XGBRegressor(n_estimators=100, random_state=42), ["season", "weather"], scale=False)
    return model.fit(X.iloc[train], y.iloc[train]), X.iloc[test], y.iloc[test]


def test_model_learns_the_demand(fitted):
    model, X_test, y_test = fitted
    assert evaluate(y_test, model.predict(X_test))["r2"] > 0.85


def test_model_handles_an_unseen_category(fitted):
    model, X_test, _ = fitted
    sample = X_test.head(1).copy()
    sample["weather"] = 9
    assert np.isfinite(model.predict(sample)).all()


def test_model_survives_joblib_round_trip(fitted, tmp_path):
    model, X_test, _ = fitted
    joblib.dump(model, tmp_path / "model.pkl")
    np.testing.assert_allclose(joblib.load(tmp_path / "model.pkl").predict(X_test.head(50)), model.predict(X_test.head(50)))


@pytest.mark.skipif(not MODEL_FILE.exists(), reason="run python -m intelligence.ml.pipeline first")
def test_saved_model_predicts_from_raw_records():
    from intelligence.ml.predict import predict_hourly_rentals

    rush_hour, night = predict_hourly_rentals([{"datetime": "2012-07-10 08:00:00", **WEATHER},
                                               {"datetime": "2012-07-10 04:00:00", **WEATHER}])
    assert rush_hour > night >= 0


@pytest.mark.skipif(not MODEL_FILE.exists(), reason="run python -m intelligence.ml.pipeline first")
@pytest.mark.parametrize("model_key", ["ridge", "random_forest", "xgboost"])
def test_each_saved_model_can_be_chosen(model_key):
    from intelligence.ml.predict import predict_hourly_rentals

    [count] = predict_hourly_rentals([{"datetime": "2012-07-10 08:00:00", **WEATHER}], model_key=model_key)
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
    assert add_features(pd.DataFrame([record]))[FEATURES].notna().all().all()
