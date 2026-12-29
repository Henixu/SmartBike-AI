"""Forms for the fleet management pages (US-12, US-13)."""
from django import forms

from accounts.forms import BootstrapFormMixin

from .models import Bike, Station

# Statuses where the bike must be docked at a station, and where it must not be.
DOCKED_STATUSES = {Bike.Status.AVAILABLE, Bike.Status.RESERVED}
UNDOCKED_STATUSES = {Bike.Status.IN_USE}


class StationForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Station
        fields = ("name", "address", "latitude", "longitude", "capacity", "is_active")
        labels = {"is_active": "Open to customers"}
        help_texts = {
            "latitude": "Decimal degrees, e.g. 36.800 for Tunis.",
            "longitude": "Decimal degrees, e.g. 10.186 for Tunis.",
            "is_active": "Closed stations are hidden from customers and can't be booked.",
        }
        widgets = {
            "latitude": forms.NumberInput(attrs={"step": "0.000001", "placeholder": "36.800000"}),
            "longitude": forms.NumberInput(attrs={"step": "0.000001", "placeholder": "10.186000"}),
            "address": forms.TextInput(attrs={"placeholder": "Avenue Habib Bourguiba, Tunis"}),
        }

    def clean_capacity(self):
        capacity = self.cleaned_data["capacity"]
        if self.instance.pk:
            docked = self.instance.bikes.count()
            if capacity < docked:
                raise forms.ValidationError(
                    f"{docked} bikes are docked here. Move some bikes before lowering the capacity below {docked}.")
        return capacity


class BikeForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Bike
        fields = ("code", "bike_type", "status", "station", "battery_level", "hourly_rate")
        labels = {"bike_type": "Type", "hourly_rate": "Price per hour", "battery_level": "Battery (%)"}
        help_texts = {
            "station": "Where the bike is docked. Leave empty while it is ridden or in the workshop.",
            "battery_level": "Electric bikes only.",
        }
        widgets = {
            "code": forms.TextInput(attrs={"placeholder": "SB-0001"}),
            "hourly_rate": forms.NumberInput(attrs={"step": "0.10", "min": "0"}),
            "battery_level": forms.NumberInput(attrs={"min": "0", "max": "100"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["station"].queryset = Station.objects.order_by("name")
        self.fields["station"].empty_label = "Not docked"

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()

    def clean(self):
        cleaned = super().clean()
        bike_type, status = cleaned.get("bike_type"), cleaned.get("status")
        station, battery = cleaned.get("station"), cleaned.get("battery_level")

        if bike_type == Bike.BikeType.CLASSIC and battery is not None:
            self.add_error("battery_level", "Classic bikes have no battery. Leave this empty.")
        if bike_type == Bike.BikeType.ELECTRIC and battery is None:
            self.add_error("battery_level", "Enter the battery level of this electric bike.")

        if status in DOCKED_STATUSES and station is None:
            self.add_error("station", "An available or reserved bike must be docked at a station.")
        if status in UNDOCKED_STATUSES and station is not None:
            self.add_error("station", "A bike in use is being ridden: it can't be docked at a station.")

        if station is not None:
            others = station.bikes.exclude(pk=self.instance.pk).count() if station.pk else 0
            if others >= station.capacity:
                self.add_error("station", f"{station.name} is full ({station.capacity} docks). Pick another station.")
        return cleaned


class BikeStatusForm(forms.ModelForm):
    """Quick status change from the bike list."""

    QUICK_STATUSES = [Bike.Status.AVAILABLE, Bike.Status.MAINTENANCE, Bike.Status.RETIRED]

    class Meta:
        model = Bike
        fields = ("status",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["status"].choices = [(s.value, s.label) for s in self.QUICK_STATUSES]

    def clean_status(self):
        status = self.cleaned_data["status"]
        if status in DOCKED_STATUSES and self.instance.station is None:
            raise forms.ValidationError(
                f"{self.instance.code} isn't docked at a station. Edit the bike to choose its station first.")
        return status


class TransferForm(BootstrapFormMixin, forms.Form):
    source = forms.ModelChoiceField(queryset=Station.objects.order_by("name"), label="From", empty_label="Pick a station")
    destination = forms.ModelChoiceField(queryset=Station.objects.filter(is_active=True).order_by("name"),
                                         label="To", empty_label="Pick a station")
    quantity = forms.IntegerField(label="Number of bikes", min_value=1, initial=1)
    bike_type = forms.ChoiceField(required=False, label="Type", choices=[("", "Any type"), *Bike.BikeType.choices])


class BikeFilterForm(BootstrapFormMixin, forms.Form):
    q = forms.CharField(required=False, label="Search",
                        widget=forms.TextInput(attrs={"placeholder": "Bike code", "type": "search"}))
    status = forms.ChoiceField(required=False, choices=[("", "All statuses"), *Bike.Status.choices])
    bike_type = forms.ChoiceField(required=False, label="Type", choices=[("", "All types"), *Bike.BikeType.choices])
    station = forms.ModelChoiceField(required=False, queryset=Station.objects.order_by("name"),
                                     empty_label="All stations")
