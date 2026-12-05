"""Stored demand predictions: the inputs sent to the model and what it answered."""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone


class DemandPrediction(models.Model):
    """One hourly forecast. Fields match the columns the model expects (see ml/predict.py)."""

    class Season(models.IntegerChoices):
        SPRING = 1, "Spring"
        SUMMER = 2, "Summer"
        FALL = 3, "Fall"
        WINTER = 4, "Winter"

    class Weather(models.IntegerChoices):
        CLEAR = 1, "Clear"
        MIST = 2, "Mist"
        LIGHT_RAIN = 3, "Light rain / snow"
        HEAVY_RAIN = 4, "Heavy rain / snow"

    target_datetime = models.DateTimeField(db_index=True, help_text="Hour being forecast.")
    season = models.PositiveSmallIntegerField(choices=Season.choices)
    holiday = models.BooleanField(default=False)
    workingday = models.BooleanField(default=True)
    weather = models.PositiveSmallIntegerField(choices=Weather.choices)
    temp = models.FloatField(help_text="°C", validators=[MinValueValidator(-20), MaxValueValidator(50)])
    atemp = models.FloatField("feels-like temp", help_text="°C",
                              validators=[MinValueValidator(-25), MaxValueValidator(55)])
    humidity = models.PositiveSmallIntegerField(help_text="%", validators=[MaxValueValidator(100)])
    windspeed = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(100)])

    predicted_count = models.FloatField(help_text="Predicted rentals for that hour.",
                                        validators=[MinValueValidator(0)])
    model_name = models.CharField(max_length=50, help_text="From ml_models/bike_demand_model.json.")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="demand_predictions")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(predicted_count__gte=0), name="prediction_not_negative"),
            models.CheckConstraint(condition=Q(humidity__lte=100), name="prediction_humidity_max_100"),
            models.CheckConstraint(condition=Q(season__gte=1, season__lte=4), name="prediction_season_1_to_4"),
            models.CheckConstraint(condition=Q(weather__gte=1, weather__lte=4), name="prediction_weather_1_to_4"),
        ]

    def __str__(self):
        return f"{self.target_datetime:%Y-%m-%d %H:00}: {self.predicted_count:.0f} rentals"

    def as_model_input(self) -> dict:
        """Record in the format expected by ``intelligence.ml.predict.predict_hourly_rentals``."""
        # The model learnt local clock hours (rush hour = 08:00 local), so convert from UTC first.
        return {
            "datetime": timezone.localtime(self.target_datetime).replace(tzinfo=None),
            "season": self.season, "holiday": int(self.holiday), "workingday": int(self.workingday),
            "weather": self.weather, "temp": self.temp, "atemp": self.atemp,
            "humidity": self.humidity, "windspeed": self.windspeed,
        }
