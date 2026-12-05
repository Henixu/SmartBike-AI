"""Load a trained model and predict hourly rentals (US-05).

Used by the ``intelligence`` views and services. Each model file is the full pipeline saved by
``train.py`` (preprocessing + regressor + log target), so a raw record only needs its calendar
features added before it is given to the model.
"""
from __future__ import annotations

from functools import lru_cache

import joblib
import numpy as np
import pandas as pd
from django.conf import settings

from .config import MODEL_LABELS
from .preprocessing import MODEL_FEATURES, add_temporal_features

# Model keys, as saved by train.py in ml_models/<key>.pkl
AVAILABLE_MODEL_KEYS = tuple(MODEL_LABELS)


def model_file_path(model_key: str | None = None):
    """Path of the file holding a model. Without a key: the best model chosen by ``train.py``."""
    default_file = settings.ML_MODEL_PATH
    if model_key is None:
        return default_file
    if model_key not in AVAILABLE_MODEL_KEYS:
        raise ValueError(f"Unknown model '{model_key}'. Choose one of {AVAILABLE_MODEL_KEYS}.")
    return default_file.with_name(f"{model_key}.pkl")


@lru_cache(maxsize=4)
def _load_model_file(path: str, modified_at: float):
    # modified_at is only part of the cache key: a retrained file is reloaded.
    return joblib.load(path)


def load_trained_model(model_key: str | None = None):
    """Load a trained model from disk (kept in memory after the first call)."""
    path = model_file_path(model_key)
    if not path.exists():
        raise FileNotFoundError(f"Trained model not found at {path}. Train and save it first.")
    return _load_model_file(str(path), path.stat().st_mtime)


def predict_hourly_rentals(records: list[dict], model_key: str | None = None) -> list[float]:
    """Predict the number of rentals for each record.

    Each record holds ``datetime`` plus the weather and calendar columns of the dataset
    (season, holiday, workingday, weather, temp, atemp, humidity, windspeed).
    ``model_key`` is "ridge", "random_forest" or "xgboost"; leave it out to use the best model.
    """
    model = load_trained_model(model_key)  # first: refuses an unknown key or a missing file
    features = add_temporal_features(pd.DataFrame(records))[MODEL_FEATURES]
    predictions = model.predict(features)
    return np.clip(predictions, 0, None).tolist()  # rentals can't be negative
