"""Feature engineering shared by training and inference (ML-09, ML-10, ML-25..ML-30).

``add_temporal_features`` is a pure function of the input columns, so the
exact same transformation runs on the training data, the test data and the
records submitted to the Django prediction API.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .config import DATETIME_COL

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
