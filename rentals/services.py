"""Booking and payment rules (US-15 → US-19), shared by the views and the tests.

A bike can be booked for a slot when it is docked at an active station, is in
service (available or reserved, not in maintenance, retired or being ridden),
and no one else holds it for an overlapping slot. A new booking is PENDING: the
slot is held for PAYMENT_HOLD while the customer pays, and it only becomes
ACTIVE ("Confirmed") once the payment succeeded (US-19). An unpaid hold expires
and frees the bike. PostgreSQL also refuses overlapping slots (exclusion
constraints), so two people clicking at the same time can't both get the bike.
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from fleet.models import Bike

from .models import Payment, Reservation
from .payments import process_card_payment

BOOKABLE_STATUSES = [Bike.Status.AVAILABLE, Bike.Status.RESERVED]
MAX_DAYS_AHEAD = 30
# Minutes -> label, offered in the search form.
DURATION_CHOICES = [
    (30, "30 min"), (60, "1 hour"), (90, "1 h 30"), (120, "2 hours"), (180, "3 hours"),
    (240, "4 hours"), (360, "6 hours"), (480, "8 hours"), (720, "12 hours"), (1440, "24 hours"),
]
# "Available now" = free for at least this long from now.
AVAILABLE_NOW_WINDOW = timedelta(minutes=30)
# How long a booking waits for its payment before the slot is released.
PAYMENT_HOLD = timedelta(minutes=15)


class BookingError(Exception):
    """A booking, a payment or a cancellation was refused. The message is shown to the customer."""


def overlaps(start, end) -> Q:
    """Reservations that occupy a bike during [start, end): confirmed, or held and still payable."""
    now = timezone.now()
    occupying = Q(status=Reservation.Status.ACTIVE) | Q(status=Reservation.Status.PENDING, expires_at__gt=now)
    return occupying & Q(start_at__lt=end, end_at__gt=start)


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
    """Hold ``bike`` for [start, end) at its current station until it is paid, or raise BookingError."""
    validate_slot(start, end)
    # Release lapsed holds first: the database constraints still count them until they're expired.
    expire_unpaid_reservations()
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
        now = timezone.now()
        try:
            with transaction.atomic():
                return Reservation.objects.create(
                    user=user, bike=bike, station=bike.station, start_at=start, end_at=end,
                    estimated_price=estimate_price(bike.hourly_rate, start, end),
                    status=Reservation.Status.PENDING, created_at=now,
                    # Never hold a slot past its own start.
                    expires_at=min(now + PAYMENT_HOLD, start),
                )
        except IntegrityError as exc:  # someone booked it between our check and our insert
            raise BookingError(f"Bike {bike.code} has just been booked for this time. "
                               "Please pick another bike.") from exc


# --- Payment (US-18, US-19) -------------------------------------------------------------------------

def _lock_reservation(reservation_id) -> Reservation:
    return Reservation.objects.select_for_update().select_related("bike", "station").get(pk=reservation_id)


def _check_payable(reservation: Reservation, now) -> None:
    """Only a held, not yet expired reservation can be paid."""
    if reservation.status == Reservation.Status.ACTIVE:
        raise BookingError("This reservation has already been paid.")
    if reservation.status != Reservation.Status.PENDING:
        raise BookingError("This reservation can no longer be paid.")
    if reservation.expires_at is not None and reservation.expires_at <= now:
        raise BookingError("The payment time is over, so the reservation has expired. Please book again.")


def pay_reservation(reservation_id, card_number: str):
    """Charge the sandbox card for a reservation. Returns ``(payment, succeeded)``.

    The reservation becomes confirmed only if the payment succeeded; a declined card is recorded as
    FAILED and the customer can try again until the hold expires. Raises BookingError if the
    reservation can't be paid (already paid, cancelled or expired).
    """
    with transaction.atomic():
        reservation = _lock_reservation(reservation_id)
        now = timezone.now()
        _check_payable(reservation, now)
        payment = Payment.objects.select_for_update().filter(reservation=reservation).first()
        if payment is None:
            payment = Payment(reservation=reservation, method=Payment.Method.CARD)
        result = process_card_payment(card_number)
        payment.amount = reservation.estimated_price
        payment.transaction_reference = result.transaction_reference
        if result.success:
            payment.status, payment.paid_at = Payment.Status.PAID, now
            reservation.status = Reservation.Status.ACTIVE
            reservation.expires_at = None
            reservation.save(update_fields=["status", "expires_at"])
        else:
            payment.status, payment.paid_at = Payment.Status.FAILED, None
        payment.save()
    return payment, result.success


@transaction.atomic
def expire_unpaid_reservations(now=None) -> int:
    """Release held reservations whose payment time is over; their unpaid payment attempts become FAILED."""
    now = now or timezone.now()
    lapsed = list(Reservation.objects.select_for_update()
                  .filter(status=Reservation.Status.PENDING, expires_at__lte=now))
    for reservation in lapsed:
        reservation.status = Reservation.Status.EXPIRED
        reservation.save(update_fields=["status"])
        Payment.objects.filter(reservation=reservation, status=Payment.Status.PENDING).update(
            status=Payment.Status.FAILED)
    return len(lapsed)


# --- Cancellation (US-17) and refunds ---------------------------------------------------------------

@transaction.atomic
def cancel_reservation(reservation_id, now=None):
    """Cancel a reservation. A paid one is refunded when it is cancelled at least the free-cancellation
    notice before the start. Returns ``(reservation, payment)``; ``payment`` is None if there is none."""
    now = now or timezone.now()
    reservation = _lock_reservation(reservation_id)
    payment = Payment.objects.select_for_update().filter(reservation=reservation).first()
    if reservation.status not in (Reservation.Status.PENDING, Reservation.Status.ACTIVE):
        return reservation, payment

    if payment is not None:
        if (payment.status == Payment.Status.PAID
                and reservation.start_at - now >= Reservation.CANCELLATION_DEADLINE):
            payment.status = Payment.Status.REFUNDED
            payment.save(update_fields=["status"])
        elif payment.status == Payment.Status.PENDING:
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status"])
    reservation.status = Reservation.Status.CANCELLED
    reservation.cancelled_at = now
    reservation.save(update_fields=["status", "cancelled_at"])
    return reservation, payment


def cancel(reservation: Reservation) -> Reservation:
    """Customer cancellation: refused once the reservation is over or too close to its start."""
    if not reservation.can_be_cancelled:
        if reservation.status != Reservation.Status.ACTIVE:  # cancelled, expired, used, or a lapsed hold
            raise BookingError("This reservation is no longer active.")
        minutes = int(Reservation.CANCELLATION_DEADLINE.total_seconds() // 60)
        raise BookingError(f"Reservations can be cancelled up to {minutes} minutes before they start.")
    reservation, _ = cancel_reservation(reservation.pk)
    return reservation
