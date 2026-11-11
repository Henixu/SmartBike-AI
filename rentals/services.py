"""Booking rules (US-15 → US-17), shared by the views and the tests.

A bike can be booked for a slot when it is docked at an active station, is in
service (available or reserved, not in maintenance, retired or being ridden),
and has no confirmed reservation overlapping the slot. PostgreSQL also refuses
overlapping slots (exclusion constraints), so two people clicking at the same
time can't both get the bike.
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from fleet.models import Bike

from .models import Reservation

BOOKABLE_STATUSES = [Bike.Status.AVAILABLE, Bike.Status.RESERVED]
MAX_DAYS_AHEAD = 30
# Minutes -> label, offered in the search form.
DURATION_CHOICES = [
    (30, "30 min"), (60, "1 hour"), (90, "1 h 30"), (120, "2 hours"), (180, "3 hours"),
    (240, "4 hours"), (360, "6 hours"), (480, "8 hours"), (720, "12 hours"), (1440, "24 hours"),
]
# "Available now" = free for at least this long from now.
AVAILABLE_NOW_WINDOW = timedelta(minutes=30)


class BookingError(Exception):
    """A booking or a cancellation was refused. The message is shown to the customer."""


def overlaps(start, end) -> Q:
    """Confirmed reservations whose slot intersects [start, end)."""
    return Q(status=Reservation.Status.ACTIVE, start_at__lt=end, end_at__gt=start)


def available_bikes(start, end, station=None, bike_type=None):
    """Bikes that can be booked for the whole slot [start, end)."""
    booked = Reservation.objects.filter(overlaps(start, end), bike=OuterRef("pk"))
    bikes = (Bike.objects
             .filter(status__in=BOOKABLE_STATUSES, station__isnull=False, station__is_active=True)
             .exclude(Exists(booked))
             .select_related("station"))
    if station is not None:
        bikes = bikes.filter(station=station)
    if bike_type:
        bikes = bikes.filter(bike_type=bike_type)
    return bikes.order_by("station__name", "bike_type", "code")


def available_now(station=None):
    now = timezone.now()
    return available_bikes(now, now + AVAILABLE_NOW_WINDOW, station=station)


def estimate_price(hourly_rate, start, end) -> Decimal:
    """Hourly rate x booked time, to the cent. 1 h 30 at 2.00/h -> 3.00."""
    hours = Decimal(int((end - start).total_seconds())) / Decimal(3600)
    return (Decimal(hourly_rate) * hours).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def validate_slot(start, end) -> None:
    now = timezone.now()
    if end <= start:
        raise BookingError("The end of the slot must be after its start.")
    if start < now:
        raise BookingError("This time has already passed. Pick a time in the future.")
    if start > now + timedelta(days=MAX_DAYS_AHEAD):
        raise BookingError(f"Bookings open {MAX_DAYS_AHEAD} days in advance. Pick an earlier date.")


def reserve(user, bike, start, end) -> Reservation:
    """Book ``bike`` for [start, end) at its current station, or raise BookingError."""
    validate_slot(start, end)
    with transaction.atomic():
        # Lock the bike row only (the station join is optional, PostgreSQL can't lock it).
        bike = Bike.objects.select_for_update(of=("self",)).select_related("station").get(pk=bike.pk)
        if bike.status not in BOOKABLE_STATUSES or bike.station is None or not bike.station.is_active:
            raise BookingError(f"Bike {bike.code} can't be booked at the moment. Please pick another bike.")
        if Reservation.objects.filter(overlaps(start, end), user=user).exists():
            raise BookingError("You already have a reservation during this time. "
                               "Cancel it first or pick another time.")
        if Reservation.objects.filter(overlaps(start, end), bike=bike).exists():
            raise BookingError(f"Bike {bike.code} has just been booked for this time. Please pick another bike.")
        try:
            with transaction.atomic():
                return Reservation.objects.create(
                    user=user, bike=bike, station=bike.station, start_at=start, end_at=end,
                    estimated_price=estimate_price(bike.hourly_rate, start, end),
                )
        except IntegrityError as exc:  # someone booked it between our check and our insert
            raise BookingError(f"Bike {bike.code} has just been booked for this time. "
                               "Please pick another bike.") from exc


def cancel(reservation: Reservation) -> Reservation:
    if not reservation.can_be_cancelled:
        if reservation.status != Reservation.Status.ACTIVE:
            raise BookingError("This reservation is no longer active.")
        minutes = int(Reservation.CANCELLATION_DEADLINE.total_seconds() // 60)
        raise BookingError(f"Reservations can be cancelled up to {minutes} minutes before they start.")
    reservation.status = Reservation.Status.CANCELLED
    reservation.cancelled_at = timezone.now()
    reservation.save(update_fields=["status", "cancelled_at"])
    return reservation
