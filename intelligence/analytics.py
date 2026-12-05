"""Demand trends and model evaluation from the Capital Bikeshare dataset (US-26).

Two sources, kept apart on purpose:

- the **cleaned history** (``bike_cleaned.csv``, 2011-2012) shows how demand moves with the hour, the weekday
  and the month;
- the **held-out test days** (``bike_test.csv``) are days the model never saw while training. Predicting them
  and comparing with the real counts is an honest measure of how good the model is.

Files are read once and cached until they change on disk.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd

from .ml.config import CLEANED_FILE, TEST_FILE
from .ml.predict import predict_hourly_rentals

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
INPUT_COLUMNS = ["datetime", "season", "holiday", "workingday", "weather", "temp", "atemp", "humidity", "windspeed"]


class DatasetUnavailable(Exception):
    """A data or model file is missing, so the analysis can't be shown."""


@lru_cache(maxsize=4)
def _read(path: str, mtime: float) -> pd.DataFrame:
    return pd.read_csv(path, parse_dates=["datetime"])


def _load(path) -> pd.DataFrame:
    try:
        return _read(str(path), path.stat().st_mtime)
    except FileNotFoundError as error:
        raise DatasetUnavailable(f"{path.name} is missing. Run the ML pipeline first.") from error


def history() -> pd.DataFrame:
    return _load(CLEANED_FILE)


def _mean_by(frame: pd.DataFrame, key, size: int) -> list[float | None]:
    """Mean ``count`` for each of ``size`` consecutive keys starting at 0 (None where nothing was recorded)."""
    means = frame.groupby(key)["count"].mean()
    return [round(float(means[i]), 1) if i in means.index else None for i in range(size)]


def trends() -> dict:
    """Average rentals per hour of the day (working days vs other days), per weekday and per month."""
    df = history()
    hour = df["datetime"].dt.hour
    working = df["workingday"] == 1
    return {
        "hour_working": _mean_by(df[working], hour[working], 24),
        "hour_off": _mean_by(df[~working], hour[~working], 24),
        "weekday": _mean_by(df, df["datetime"].dt.dayofweek, 7),
        # Months are 1..12: shift to 0..11 for the helper.
        "month": _mean_by(df, df["datetime"].dt.month - 1, 12),
        "first_day": df["datetime"].min().date(), "last_day": df["datetime"].max().date(), "hours": len(df),
    }


def metrics(actual, predicted) -> dict:
    """MAE, RMSE, RMSLE and R² of ``predicted`` against ``actual`` (the metrics used to train the model)."""
    a, p = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    if not len(a):
        return {"n": 0, "mae": None, "rmse": None, "rmsle": None, "r2": None}
    residual = a - p
    total = float(((a - a.mean()) ** 2).sum())
    return {
        "n": int(len(a)),
        "mae": round(float(np.abs(residual).mean()), 1),
        "rmse": round(float(np.sqrt((residual ** 2).mean())), 1),
        "rmsle": round(float(np.sqrt(((np.log1p(a) - np.log1p(p)) ** 2).mean())), 3),
        "r2": round(1 - float((residual ** 2).sum()) / total, 3) if total else None,
    }


@lru_cache(maxsize=2)
def _predicted(test_mtime: float, model_mtime: float) -> pd.DataFrame:
    test = _load(TEST_FILE).copy()
    test["predicted"] = predict_hourly_rentals(test[INPUT_COLUMNS].to_dict("records"))
    return test


def evaluation_frame() -> pd.DataFrame:
    """The held-out hours with the model's prediction next to the real ``count``."""
    from django.conf import settings

    try:
        model_mtime = settings.ML_MODEL_PATH.stat().st_mtime
        return _predicted(TEST_FILE.stat().st_mtime, model_mtime)
    except FileNotFoundError as error:
        raise DatasetUnavailable("The trained model or the test data is missing. Run the ML pipeline first.") from error


def heldout_days() -> list[date]:
    return sorted(evaluation_frame()["datetime"].dt.date.unique())


def typical_day() -> dict:
    """Mean actual and predicted rentals for each hour, over every held-out day."""
    frame = evaluation_frame()
    hour = frame["datetime"].dt.hour
    return {"actual": _mean_by(frame.assign(count=frame["count"]), hour, 24),
            "predicted": _mean_by(frame.assign(count=frame["predicted"]), hour, 24),
            "days": len(heldout_days())}


def day_comparison(day: date) -> dict:
    """Actual vs predicted for each hour of one held-out day, with that day's error metrics."""
    frame = evaluation_frame()
    rows = frame[frame["datetime"].dt.date == day]
    by_hour = {int(h): (float(a), float(p)) for h, a, p in zip(rows["datetime"].dt.hour, rows["count"], rows["predicted"])}
    return {
        "actual": [round(by_hour[h][0], 1) if h in by_hour else None for h in range(24)],
        "predicted": [round(by_hour[h][1], 1) if h in by_hour else None for h in range(24)],
        "metrics": metrics(rows["count"], rows["predicted"]),
        "workingday": bool(rows["workingday"].iloc[0]) if len(rows) else None,
        "weather": int(rows["weather"].mode().iloc[0]) if len(rows) else None,
    }


def overall_metrics() -> dict:
    frame = evaluation_frame()
    return metrics(frame["count"], frame["predicted"])
