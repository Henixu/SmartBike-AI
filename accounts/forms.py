import re

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, UserCreationForm

from .models import User

PHONE_PATTERN = re.compile(r"^\+?[0-9 ]{8,20}$")


# Browser autofill hints and examples, so forms are quick to fill on any device.
FIELD_HINTS = {
    "email": {"autocomplete": "email", "placeholder": "you@example.com", "inputmode": "email"},
    "first_name": {"autocomplete": "given-name"},
    "last_name": {"autocomplete": "family-name"},
    "phone_number": {"autocomplete": "tel", "inputmode": "tel", "placeholder": "+216 20 123 456"},
}


class BootstrapFormMixin:
    """Adds Bootstrap 5 classes, autofill hints and error states to every widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                css = "form-check-input"
            elif isinstance(widget, forms.Select):
                css = "form-select"
            else:
                css = "form-control"
            widget.attrs["class"] = f"{widget.attrs.get('class', '')} {css}".strip()
            for attr, value in FIELD_HINTS.get(name, {}).items():
                widget.attrs.setdefault(attr, value)

    def full_clean(self):
        super().full_clean()
        for name in self.errors:
            if name in self.fields:
                widget = self.fields[name].widget
                widget.attrs["class"] = f"{widget.attrs.get('class', '')} is-invalid".strip()
                widget.attrs["aria-invalid"] = "true"
                widget.attrs["aria-describedby"] = f"id_{name}_error"


class UserDetailsMixin:
    """Email and phone validation shared by sign-up and profile editing."""

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        others = User.objects.filter(email__iexact=email)
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError("An account with this email address already exists.")
        return email

    def clean_phone_number(self):
        phone = self.cleaned_data.get("phone_number", "").strip()
        if phone and not PHONE_PATTERN.match(phone):
            raise forms.ValidationError("Enter digits only, optionally starting with +, e.g. +216 20 123 456.")
        return phone


class SignUpForm(UserDetailsMixin, BootstrapFormMixin, UserCreationForm):
    """Public registration. Only these fields can be set: every new account is a customer."""

    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ("username", "email", "first_name", "last_name", "phone_number")

    def clean_username(self):
        username = self.cleaned_data["username"]
        # Login accepts a username or an email, so a username must never look like an email.
        if "@" in username:
            raise forms.ValidationError("Usernames can't contain @. Use letters, digits and . + - _ only.")
        return username


class LoginForm(BootstrapFormMixin, AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Incorrect username/email or password. Passwords are case-sensitive.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Username or email"
        self.fields["username"].widget.attrs["placeholder"] = "amira or amira@example.com"


class ProfileForm(UserDetailsMixin, BootstrapFormMixin, forms.ModelForm):
    """What customers may change about themselves (not username, role or permissions)."""

    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "phone_number")


class SmartBikePasswordChangeForm(BootstrapFormMixin, PasswordChangeForm):
    pass
