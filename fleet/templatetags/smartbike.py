"""Display helpers shared by the SmartBike templates: ``{% load smartbike %}``."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django import template
from django.conf import settings

register = template.Library()


@register.filter
def money(value):
    """3.5 -> "3.50 TND"."""
    try:
        amount = Decimal(value).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return ""
    return f"{amount} {settings.CURRENCY}"


@register.filter
def duration(value):
    """timedelta(minutes=150) -> "2 h 30 min"; also accepts a number of minutes."""
    if isinstance(value, timedelta):
        minutes = int(value.total_seconds() // 60)
    else:
        try:
            minutes = int(value)
        except (TypeError, ValueError):
            return ""
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return f"{hours} h {minutes} min"
    return f"{hours} h" if hours else f"{minutes} min"


@register.filter
def percent_of(part, whole):
    """Share of ``whole`` as a 0-100 integer, for progress bars."""
    try:
        return max(0, min(100, round(100 * float(part) / float(whole))))
    except (TypeError, ValueError, ZeroDivisionError):
        return 0
