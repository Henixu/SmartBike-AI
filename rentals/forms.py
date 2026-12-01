"""Bike search (US-15, also reads the slot when booking, US-16), sandbox card payment (US-18), the admin's
payment filters (US-20) and the station where a ride ends (US-21)."""
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django import forms
from django.utils import timezone

from accounts.forms import BootstrapFormMixin
from fleet.models import Bike, Station

from .models import Payment
from .services import DURATION_CHOICES, BookingError, stations_with_free_docks, validate_slot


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


class ReturnBikeForm(BootstrapFormMixin, forms.Form):
    """US-21: the station where the customer docks the bike. Only open stations with a free dock are offered."""

    station = forms.ModelChoiceField(queryset=Station.objects.none(), label="Return the bike to",
                                     empty_label=None)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["station"].queryset = stations_with_free_docks()
        self.fields["station"].label_from_instance = (
            lambda s: f"{s.name} · {s.free_docks} free dock{'s' if s.free_docks != 1 else ''}")


CARD_NUMBER_PATTERN = re.compile(r"^[0-9 ]{12,23}$")


class PaymentForm(BootstrapFormMixin, forms.Form):
    card_number = forms.CharField(
        label="Card number",
        min_length=12,
        max_length=23,
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "autocomplete": "off",
                "placeholder": "4242 4242 4242 4242",
            }
        ),
    )

    def clean_card_number(self):
        card_number = self.cleaned_data["card_number"].strip()
        if not CARD_NUMBER_PATTERN.match(card_number):
            raise forms.ValidationError("Enter a valid sandbox card number.")
        return card_number


class PaymentRecordFilterForm(BootstrapFormMixin, forms.Form):
    status = forms.ChoiceField(
        choices=(("", "All statuses"), *Payment.Status.choices),
        required=False,
    )
    date_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    customer = forms.CharField(
        required=False,
        label="Customer",
        widget=forms.TextInput(attrs={"placeholder": "Name, username or email"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        date_from = cleaned_data.get("date_from")
        date_to = cleaned_data.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_to", "End date must be on or after start date.")
        return cleaned_data
