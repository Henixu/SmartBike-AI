"""Train and compare regression models, then save the best one (US-04, US-05).

Run from the project root after ``intelligence.ml.make_splits``:

    python -m intelligence.ml.train

How models are compared:
- Main metric: RMSLE (the Kaggle metric). ``count`` is right-skewed, and RMSLE
  scores relative errors, so missing 10 rentals at 3 a.m. counts as much as
  missing 100 at rush hour.
- Every model learns ``log1p(count)`` and predicts back with ``expm1``.
  Minimising squared error on the log scale is the same as minimising RMSLE.
- The model is chosen on 5-fold cross-validation over the training set, with
  folds grouped by day (same no-leakage rule as the train/test split). The test
  set is used once at the end to give an honest score for every model.

Outputs:
    intelligence/ml_models/bike_demand_model.pkl    best pipeline (joblib)
    intelligence/ml_models/bike_demand_model.json   its metadata and scores
    notebooks/reports/model_comparison.json         scores of every model
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.base import BaseEstimator, RegressorMixin, clone
from sklearn.compose import TransformedTargetRegressor
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline

from .config import (
    CV_FOLDS, DATETIME_COL, MODEL_COMPARISON_FILE, MODEL_FILE, MODEL_METADATA_FILE,
    RANDOM_SEED, TARGET, TEST_FILE, TRAIN_FILE,
)
from .preprocessing import MODEL_FEATURES, build_preprocessor


def rmsle(y_true, y_pred) -> float:
    """Root mean squared logarithmic error. Negative predictions are clipped to 0."""
    y_pred = np.clip(np.asarray(y_pred, dtype=float), 0, None)
    return float(np.sqrt(np.mean((np.log1p(y_pred) - np.log1p(np.asarray(y_true, dtype=float))) ** 2)))


class HourlyProfileBaseline(BaseEstimator, RegressorMixin):
    """Reference model: typical demand for each (hour, working day) pair seen in training.

    Uses the mean of log1p(count) per group, which is the best constant per
    group for RMSLE. A real model is only worth keeping if it beats this.
    """

    def fit(self, X, y):
        logs = pd.Series(np.log1p(np.asarray(y, dtype=float)), index=X.index)
        self.profile_ = logs.groupby([X["hour"], X["workingday"]]).mean()
        self.fallback_ = float(logs.mean())
        return self

    def predict(self, X):
        keys = pd.MultiIndex.from_frame(X[["hour", "workingday"]])
        return np.expm1(self.profile_.reindex(keys).fillna(self.fallback_).to_numpy())


def _log_target(regressor, scale_numeric: bool) -> TransformedTargetRegressor:
    """Preprocessing + regressor, trained on log1p(count), predicting rentals."""
    pipeline = Pipeline([("preprocess", build_preprocessor(scale_numeric)), ("model", regressor)])
    return TransformedTargetRegressor(regressor=pipeline, func=np.log1p, inverse_func=np.expm1)


def build_models() -> dict:
    """Candidate models, from simplest to most flexible."""
    return {
        "baseline_hourly_profile": HourlyProfileBaseline(),
        # Linear: needs scaled numeric features; cannot capture hour x workingday on its own.
        "ridge": _log_target(Ridge(alpha=1.0), scale_numeric=True),
        "random_forest": _log_target(
            RandomForestRegressor(n_estimators=200, min_samples_leaf=2, max_features=0.5,
                                  n_jobs=-1, random_state=RANDOM_SEED),
            scale_numeric=False,
        ),
        "hist_gradient_boosting": _log_target(
            HistGradientBoostingRegressor(max_iter=600, learning_rate=0.05, max_leaf_nodes=31,
                                          l2_regularization=1.0, random_state=RANDOM_SEED),
            scale_numeric=False,
        ),
    }


def scores(y_true, y_pred) -> dict:
    y_pred = np.clip(y_pred, 0, None)
    return {
        "rmsle": round(rmsle(y_true, y_pred), 4),
        "rmse": round(float(root_mean_squared_error(y_true, y_pred)), 2),
        "mae": round(float(mean_absolute_error(y_true, y_pred)), 2),
        "r2": round(float(r2_score(y_true, y_pred)), 4),
    }


def cross_validate_rmsle(model, X: pd.DataFrame, y: pd.Series, days: pd.Series, folds: int = CV_FOLDS) -> list[float]:
    """RMSLE on each fold. Folds hold out whole days, never single hours."""
    results = []
    for train_idx, val_idx in GroupKFold(n_splits=folds).split(X, y, groups=days):
        fitted = clone(model).fit(X.iloc[train_idx], y.iloc[train_idx])
        results.append(rmsle(y.iloc[val_idx], fitted.predict(X.iloc[val_idx])))
    return results


def load_split(path) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    df = pd.read_csv(path, parse_dates=[DATETIME_COL])
    return df[MODEL_FEATURES], df[TARGET], df[DATETIME_COL].dt.normalize()


def run() -> dict:
    X_train, y_train, train_days = load_split(TRAIN_FILE)
    X_test, y_test, _ = load_split(TEST_FILE)

    results = {}
    fitted_models = {}
    for name, model in build_models().items():
        start = time.perf_counter()
        cv = cross_validate_rmsle(model, X_train, y_train, train_days)
        fitted = clone(model).fit(X_train, y_train)
        fitted_models[name] = fitted
        results[name] = {
            "cv_rmsle_mean": round(float(np.mean(cv)), 4),
            "cv_rmsle_std": round(float(np.std(cv)), 4),
            "cv_rmsle_folds": [round(v, 4) for v in cv],
            "test": scores(y_test, fitted.predict(X_test)),
            "train": scores(y_train, fitted.predict(X_train)),
            "seconds": round(time.perf_counter() - start, 1),
        }
        print(f"{name:<24} CV RMSLE {results[name]['cv_rmsle_mean']:.4f} +/- {results[name]['cv_rmsle_std']:.4f}"
              f"   test RMSLE {results[name]['test']['rmsle']:.4f}")

    # Selection uses cross-validation only; the test score is reported, not optimised.
    best_name = min(results, key=lambda n: results[n]["cv_rmsle_mean"])
    baseline = results["baseline_hourly_profile"]["test"]["rmsle"]
    comparison = {
        "metric": "RMSLE (lower is better)",
        "selection": f"lowest mean RMSLE over {CV_FOLDS}-fold cross-validation grouped by day, on the training set",
        "target_transform": "log1p(count) for every model, predictions back-transformed with expm1",
        "train_rows": len(X_train),
        "test_rows": len(X_test),
        "best_model": best_name,
        "best_improvement_over_baseline_test": f"{(1 - results[best_name]['test']['rmsle'] / baseline):.1%}",
        "ranking": sorted(results, key=lambda n: results[n]["cv_rmsle_mean"]),
        "models": results,
    }
    save_model(fitted_models[best_name], best_name, results[best_name])

    MODEL_COMPARISON_FILE.parent.mkdir(parents=True, exist_ok=True)
    MODEL_COMPARISON_FILE.write_text(json.dumps(comparison, indent=2))
    print(f"\nBest model: {best_name}. Saved to {MODEL_FILE}")
    return comparison


def save_model(model, name: str, result: dict) -> None:
    """Save the fitted pipeline with joblib, plus a metadata file next to it (US-05)."""
    MODEL_FILE.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, MODEL_FILE, compress=3)
    metadata = {
        "model": name,
        "file": MODEL_FILE.name,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "trained_on": TRAIN_FILE.name,
        "scores": {"cv_rmsle_mean": result["cv_rmsle_mean"], "test": result["test"]},
        "input_columns": ["datetime", "season", "holiday", "workingday", "weather",
                          "temp", "atemp", "humidity", "windspeed"],
        "model_features": MODEL_FEATURES,
        "output": "predicted rentals per hour (count)",
        "versions": {"scikit-learn": sklearn.__version__, "joblib": joblib.__version__,
                     "numpy": np.__version__, "pandas": pd.__version__},
    }
    MODEL_METADATA_FILE.write_text(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    run()
