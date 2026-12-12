"""The form an administrator fills in to forecast demand (US-24)."""
from datetime import timedelta

from django import forms
from django.utils import timezone

from accounts.forms import BootstrapFormMixin

from .ml.pipeline import MODEL_LABELS
from .models import DemandPrediction

PAST_DAYS = 30
FUTURE_DAYS = 90
MAX_TEMP_GAP = 10  # the model was trained on data cleaned of "feels like" values further than this from the temperature


class PredictionForm(BootstrapFormMixin, forms.Form):
    SCOPE_DAY, SCOPE_HOUR = "day", "hour"

    model = forms.ChoiceField(label="Model", required=False,
                              choices=[("", "Best model (automatic)"), *MODEL_LABELS.items()],
                              help_text="Compare their accuracy in the table below.")
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                           help_text="The day to forecast.")
    scope = forms.ChoiceField(choices=[(SCOPE_DAY, "Whole day"), (SCOPE_HOUR, "One hour")], initial=SCOPE_DAY)
    hour = forms.TypedChoiceField(choices=[(h, f"{h:02d}:00") for h in range(24)], coerce=int, required=False,
                                  initial=8, help_text="Only used when forecasting one hour.")
    weather = forms.TypedChoiceField(choices=DemandPrediction.Weather.choices, coerce=int, initial=1)
    temp = forms.FloatField(label="Temperature (°C)", min_value=-20, max_value=50, initial=20)
    atemp = forms.FloatField(label="Feels like (°C)", min_value=-25, max_value=55, required=False,
                             help_text="Leave empty to use the temperature.")
    humidity = forms.IntegerField(label="Humidity (%)", min_value=1, max_value=100, initial=55)
    windspeed = forms.FloatField(label="Wind speed (km/h)", min_value=0, max_value=100, initial=12)
    holiday = forms.BooleanField(label="Public holiday", required=False)

    @classmethod
    def default_initial(cls) -> dict:
        return {"model": "", "date": timezone.localdate() + timedelta(days=1), "scope": cls.SCOPE_DAY, "hour": 8, "weather": 1,
                "temp": 20, "humidity": 55, "windspeed": 12}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.fields["date"].widget.attrs.update(min=(today - timedelta(days=PAST_DAYS)).isoformat(),
                                                max=(today + timedelta(days=FUTURE_DAYS)).isoformat())

    def clean_date(self):
        day, today = self.cleaned_data["date"], timezone.localdate()
        if not today - timedelta(days=PAST_DAYS) <= day <= today + timedelta(days=FUTURE_DAYS):
            raise forms.ValidationError(f"Pick a day between {PAST_DAYS} days ago and {FUTURE_DAYS} days ahead.")
        return day

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("scope") == self.SCOPE_HOUR and cleaned.get("hour") in (None, ""):
            self.add_error("hour", "Choose the hour to forecast.")
        temp = cleaned.get("temp")
        if temp is not None:
            if cleaned.get("atemp") is None:
                cleaned["atemp"] = temp
            elif abs(cleaned["atemp"] - temp) > MAX_TEMP_GAP:
                self.add_error("atemp", f"Feels-like temperature must be within {MAX_TEMP_GAP}°C of the temperature.")
        return cleaned

    def hours(self) -> range | list[int]:
        data = self.cleaned_data
        return range(24) if data["scope"] == self.SCOPE_DAY else [data["hour"]]
