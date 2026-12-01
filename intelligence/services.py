"""Generate and store demand predictions (US-24)."""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from functools import lru_cache

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .ml.predict import predict_demand
from .models import DemandPrediction


class PredictionUnavailable(Exception):
    """The trained model can't be loaded (file missing or unreadable)."""


@lru_cache(maxsize=4)
def _metadata(path: str, mtime: float) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def model_metadata() -> dict:
    """What ``train.py`` wrote next to the model: its name, scores and training date."""
    path = settings.ML_MODEL_PATH.with_suffix(".json")
    try:
        return _metadata(str(path), path.stat().st_mtime)
    except OSError:
        return {}


def season_of(day: date) -> int:
    """Season code used by the dataset: 1 = Jan-Mar, 2 = Apr-Jun, 3 = Jul-Sep, 4 = Oct-Dec."""
    return (day.month - 1) // 3 + 1


def is_working_day(day: date, holiday: bool) -> bool:
    return day.weekday() < 5 and not holiday


def hour_start(day: date, hour: int) -> datetime:
    return timezone.make_aware(datetime.combine(day, time(hour)))


@transaction.atomic
def generate_predictions(user, *, day: date, hours, weather: int, temp: float, atemp: float,
                         humidity: int, windspeed: float, holiday: bool = False) -> list[DemandPrediction]:
    """Predict the demand for each of ``hours`` of ``day`` under the given weather, and store the answers.

    Season and working day follow from the date. Returns the saved predictions, ordered by hour.
    Raises PredictionUnavailable if the model can't be loaded.
    """
    drafts = [DemandPrediction(
        target_datetime=hour_start(day, hour), season=season_of(day), holiday=holiday,
        workingday=is_working_day(day, holiday), weather=weather, temp=temp, atemp=atemp,
        humidity=humidity, windspeed=windspeed, model_name=model_metadata().get("model", "unknown"),
        requested_by=user if getattr(user, "is_authenticated", False) else None) for hour in hours]
    try:
        counts = predict_demand([draft.as_model_input() for draft in drafts])
    except (FileNotFoundError, OSError, ValueError) as error:
        raise PredictionUnavailable(str(error)) from error
    for draft, count in zip(drafts, counts):
        draft.predicted_count = round(float(count), 1)
    return DemandPrediction.objects.bulk_create(drafts)


def forecast_for_day(day: date) -> dict[int, DemandPrediction]:
    """The latest stored prediction for each hour of ``day``, by local hour."""
    start = hour_start(day, 0)
    end = start + timedelta(days=1)
    latest: dict[int, DemandPrediction] = {}
    for prediction in (DemandPrediction.objects.filter(target_datetime__gte=start, target_datetime__lt=end)
                       .select_related("requested_by").order_by("-created_at")):
        latest.setdefault(timezone.localtime(prediction.target_datetime).hour, prediction)
    return latest
