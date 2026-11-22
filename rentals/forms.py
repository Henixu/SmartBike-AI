import re

from django import forms

from .models import Payment


CARD_NUMBER_PATTERN = re.compile(r"^[0-9 ]{12,23}$")


class PaymentForm(forms.Form):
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"

    def clean_card_number(self):
        card_number = self.cleaned_data["card_number"].strip()
        if not CARD_NUMBER_PATTERN.match(card_number):
            raise forms.ValidationError("Enter a valid sandbox card number.")
        return card_number


class PaymentRecordFilterForm(forms.Form):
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not field.widget.attrs.get("class"):
                field.widget.attrs["class"] = (
                    "form-select" if isinstance(field.widget, forms.Select) else "form-control"
                )

    def clean(self):
        cleaned_data = super().clean()
        date_from = cleaned_data.get("date_from")
        date_to = cleaned_data.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_to", "End date must be on or after start date.")
        return cleaned_data
