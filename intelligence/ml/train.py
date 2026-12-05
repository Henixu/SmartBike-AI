"""Train and compare the three demand models: Ridge, Random Forest and XGBoost.

Run from the project root after ``intelligence.ml.make_splits``:

    python -m intelligence.ml.train

The script follows the same steps as a lab exercise:

    Step 1  Load the training and test data      (``load_train_and_test_data``)
    Step 2  Build the three models               (``build_all_models``)
    Step 3  Train each model on the training set (``train_model``)
    Step 4  Predict on the test set and score it (``evaluate_model``)
    Step 5  Keep the best model and save them    (``save_models``)

Outputs (in ``intelligence/ml_models/``):
    ridge.pkl, random_forest.pkl, xgboost.pkl   the three trained models
    bike_demand_model.pkl                        copy of the best one (used by default)
    bike_demand_model.json                       MAE, MSE, RMSE and R² of each model
    notebooks/reports/model_comparison.json      same figures, for the report
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd
import sklearn
import xgboost
from sklearn.base import clone
from sklearn.compose import TransformedTargetRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline
from xgboost import XGBRegressor

from .config import (
    CV_FOLDS, DATETIME_COL, MODEL_COMPARISON_FILE, MODEL_FILE, MODEL_LABELS, MODEL_METADATA_FILE,
    MODELS_DIR, RANDOM_SEED, TARGET, TEST_FILE, TRAIN_FILE,
)
from .preprocessing import MODEL_FEATURES, build_preprocessor


# ---------------------------------------------------------------------------
# Step 1 - Load the data
# ---------------------------------------------------------------------------

def load_train_and_test_data():
    """Read bike_train.csv and bike_test.csv.

    Returns X_train, y_train, X_test, y_test and ``train_days`` (the calendar day of each
    training row, needed by the cross-validation so that a day is never split across folds).
    """
    train = pd.read_csv(TRAIN_FILE, parse_dates=[DATETIME_COL])
    test = pd.read_csv(TEST_FILE, parse_dates=[DATETIME_COL])
    X_train, y_train = train[MODEL_FEATURES], train[TARGET]
    X_test, y_test = test[MODEL_FEATURES], test[TARGET]
    train_days = train[DATETIME_COL].dt.normalize()
    return X_train, y_train, X_test, y_test, train_days


# ---------------------------------------------------------------------------
# Step 2 - Build the models
# ---------------------------------------------------------------------------

def make_model_with_log_target(regressor, scale_numeric: bool) -> TransformedTargetRegressor:
    """Preprocessing + regressor, learning log(1 + rentals) instead of rentals.

    Rentals per hour are very skewed (a few huge values), and the log makes them easier to
    learn. The model still *returns* rentals: the log is undone automatically at prediction time.
    """
    pipeline = Pipeline([
        ("preprocessing", build_preprocessor(scale_numeric)),  # one-hot encoding (+ scaling for Ridge)
        ("regressor", regressor),
    ])
    return TransformedTargetRegressor(regressor=pipeline, func=np.log1p, inverse_func=np.expm1)


def build_ridge_model():
    """Linear regression with a penalty on large coefficients (Ridge). Needs scaled numbers."""
    return make_model_with_log_target(Ridge(alpha=1.0), scale_numeric=True)


def build_random_forest_model():
    """200 decision trees, each trained on a random sample; the prediction is their average."""
    forest = RandomForestRegressor(n_estimators=200, min_samples_leaf=2, max_features=0.5,
                                   n_jobs=-1, random_state=RANDOM_SEED)
    return make_model_with_log_target(forest, scale_numeric=False)


def build_xgboost_model():
    """600 small trees built one after the other, each one correcting the errors of the previous ones."""
    booster = XGBRegressor(n_estimators=600, learning_rate=0.05, max_depth=6, subsample=0.8,
                           colsample_bytree=0.8, reg_lambda=1.0, n_jobs=-1, random_state=RANDOM_SEED)
    return make_model_with_log_target(booster, scale_numeric=False)


def build_all_models() -> dict:
    """The three models to compare, by key (see ``MODEL_LABELS``)."""
    return {
        "ridge": build_ridge_model(),
        "random_forest": build_random_forest_model(),
        "xgboost": build_xgboost_model(),
    }


# ---------------------------------------------------------------------------
# Steps 3 and 4 - Train and evaluate
# ---------------------------------------------------------------------------

def train_model(model, X_train, y_train):
    """Fit a copy of ``model`` on the training data and return it."""
    return clone(model).fit(X_train, y_train)


def evaluate_model(y_true, y_pred) -> dict:
    """The four scores shown on the predictions page.

    - MAE  : mean absolute error, in rentals per hour (average miss)
    - MSE  : mean squared error (big misses count a lot)
    - RMSE : square root of the MSE, back in rentals per hour
    - R²   : share of the variation of demand explained by the model (1 = perfect)
    """
    y_pred = np.clip(y_pred, 0, None)  # a number of rentals can't be negative
    mse = mean_squared_error(y_true, y_pred)
    return {
        "mae": round(float(mean_absolute_error(y_true, y_pred)), 2),
        "mse": round(float(mse), 2),
        "rmse": round(float(np.sqrt(mse)), 2),
        "r2": round(float(r2_score(y_true, y_pred)), 4),
    }


def cross_validate_rmse(model, X_train, y_train, train_days, folds: int = CV_FOLDS) -> float:
    """Average RMSE over ``folds`` cross-validation folds on the training set.

    Used to pick the best model without looking at the test set. Folds hold out whole days,
    never single hours, because the hours of one day are strongly related.
    """
    errors = []
    for fit_rows, check_rows in GroupKFold(n_splits=folds).split(X_train, y_train, groups=train_days):
        fitted = train_model(model, X_train.iloc[fit_rows], y_train.iloc[fit_rows])
        predictions = np.clip(fitted.predict(X_train.iloc[check_rows]), 0, None)
        errors.append(np.sqrt(mean_squared_error(y_train.iloc[check_rows], predictions)))
    return float(np.mean(errors))


# ---------------------------------------------------------------------------
# Step 5 - Compare, keep the best, save
# ---------------------------------------------------------------------------

def train_and_compare_models() -> dict:
    """Run the whole comparison and save the models and their scores."""
    X_train, y_train, X_test, y_test, train_days = load_train_and_test_data()

    trained_models, scores = {}, {}
    for key, model in build_all_models().items():
        cv_rmse = cross_validate_rmse(model, X_train, y_train, train_days)
        trained_models[key] = train_model(model, X_train, y_train)
        scores[key] = {
            "name": MODEL_LABELS[key],
            "test": evaluate_model(y_test, trained_models[key].predict(X_test)),
            "train": evaluate_model(y_train, trained_models[key].predict(X_train)),
            "cv_rmse": round(cv_rmse, 2),
        }
        test = scores[key]["test"]
        print(f"{MODEL_LABELS[key]:<26} MAE {test['mae']:>6}  MSE {test['mse']:>9}  "
              f"RMSE {test['rmse']:>6}  R2 {test['r2']:.4f}")

    # The best model has the lowest cross-validation RMSE. The test set is only reported.
    best_key = min(scores, key=lambda key: scores[key]["cv_rmse"])
    report = {
        "model": best_key,
        "scores": {"test": scores[best_key]["test"]},
        "models": scores,
        "ranking": sorted(scores, key=lambda key: scores[key]["cv_rmse"]),
        "selection": f"lowest RMSE over {CV_FOLDS}-fold cross-validation (folds hold out whole days)",
        "train_rows": len(X_train),
        "test_rows": len(X_test),
    }
    save_models(trained_models, best_key, report)
    print(f"\nBest model: {MODEL_LABELS[best_key]}. Saved in {MODELS_DIR}")
    return report


def save_models(trained_models: dict, best_key: str, report: dict) -> None:
    """Write the three models, a copy of the best one, and the scores file."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for key, model in trained_models.items():
        joblib.dump(model, MODELS_DIR / f"{key}.pkl", compress=3)
    shutil.copyfile(MODELS_DIR / f"{best_key}.pkl", MODEL_FILE)

    metadata = {
        **report,
        "file": MODEL_FILE.name,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "trained_on": TRAIN_FILE.name,
        "input_columns": ["datetime", "season", "holiday", "workingday", "weather",
                          "temp", "atemp", "humidity", "windspeed"],
        "model_features": MODEL_FEATURES,
        "output": "predicted rentals per hour (count)",
        "versions": {"scikit-learn": sklearn.__version__, "xgboost": xgboost.__version__,
                     "joblib": joblib.__version__, "numpy": np.__version__, "pandas": pd.__version__},
    }
    MODEL_METADATA_FILE.write_text(json.dumps(metadata, indent=2))
    MODEL_COMPARISON_FILE.parent.mkdir(parents=True, exist_ok=True)
    MODEL_COMPARISON_FILE.write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    train_and_compare_models()
