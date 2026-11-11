"""Bike search form (US-15). Also used to read the slot when confirming a booking (US-16)."""
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django import forms
from django.utils import timezone

from accounts.forms import BootstrapFormMixin
from fleet.models import Bike, Station

from .services import DURATION_CHOICES, BookingError, validate_slot


def next_quarter_hour(after_minutes: int = 15):
    """Local time rounded up to the next quarter hour, at least ``after_minutes`` from now."""
    moment = timezone.localtime() + timedelta(minutes=after_minutes)
    extra = (15 - moment.minute % 15) % 15
    return (moment + timedelta(minutes=extra)).replace(second=0, microsecond=0)


class BikeSearchForm(BootstrapFormMixin, forms.Form):
    station = forms.ModelChoiceField(
        queryset=Station.objects.filter(is_active=True).order_by("name"),
        required=False, empty_label="Any station", label="Station",
    )
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    time = forms.TimeField(label="Start time", widget=forms.TimeInput(attrs={"type": "time", "step": 900}, format="%H:%M"))
    duration = forms.TypedChoiceField(choices=DURATION_CHOICES, coerce=int, initial=60)
    bike_type = forms.ChoiceField(required=False, label="Bike type",
                                  choices=[("", "Any type"), *Bike.BikeType.choices])

    @classmethod
    def default_initial(cls) -> dict:
        start = next_quarter_hour()
        return {"date": start.date(), "time": start.time(), "duration": 60}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.fields["date"].widget.attrs.update(min=today.isoformat(), max=(today + timedelta(days=30)).isoformat())

    def clean(self):
        cleaned = super().clean()
        day, start_time, minutes = cleaned.get("date"), cleaned.get("time"), cleaned.get("duration")
        if day and start_time and minutes:
            start = timezone.make_aware(datetime.combine(day, start_time))
            end = start + timedelta(minutes=minutes)
            try:
                validate_slot(start, end)
            except BookingError as error:
                self.add_error("time" if day == timezone.localdate() else "date", str(error))
            else:
                cleaned["start"], cleaned["end"] = start, end
        return cleaned

    def slot_query(self) -> str:
        """Query string describing the slot, carried from the results to the booking page."""
        data = self.cleaned_data
        return urlencode({"date": data["date"].isoformat(), "time": data["time"].strftime("%H:%M"),
                          "duration": data["duration"]})
