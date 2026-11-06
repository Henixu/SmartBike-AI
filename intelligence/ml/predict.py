"""Load the trained demand model and predict hourly rentals (US-05).

Used by the ``intelligence`` views. The model file is the full pipeline saved
by ``train.py`` (preprocessing + regressor, log target), so raw records only
need their temporal features added.
"""
from __future__ import annotations

from functools import lru_cache

import joblib
import numpy as np
import pandas as pd
from django.conf import settings

from .preprocessing import MODEL_FEATURES, add_temporal_features


@lru_cache(maxsize=1)
def load_model():
    path = settings.ML_MODEL_PATH
    if not path.exists():
        raise FileNotFoundError(f"Trained model not found at {path}. Train and save it first.")
    return joblib.load(path)


def predict_demand(records: list[dict]) -> list[float]:
    """Predict hourly rentals for records holding ``datetime`` + weather/calendar columns."""
    features = add_temporal_features(pd.DataFrame(records))[MODEL_FEATURES]
    # Demand can't be negative (expm1 of a small negative log value can be).
    return np.clip(load_model().predict(features), 0, None).tolist()
