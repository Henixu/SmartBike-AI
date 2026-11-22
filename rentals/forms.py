import re

from django import forms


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
