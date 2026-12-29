"""Booking, payment and ride rules (US-15 → US-22), shared by the views and the tests.

A bike can be booked for a slot when it is docked at an active station, is in
service (available or reserved, not in maintenance, retired or being ridden),
and no one else holds it for an overlapping slot. A new booking is PENDING: the
slot is held for PAYMENT_HOLD while the customer pays, and it only becomes
ACTIVE ("Confirmed") once the payment succeeded (US-19). An unpaid hold expires
and frees the bike. PostgreSQL also refuses overlapping slots (exclusion
constraints), so two people clicking at the same time can't both get the bike.

A confirmed reservation is turned into a rental when the customer starts the ride, and the fleet
statuses follow automatically (US-22): the bike is IN_USE and has no station while it is ridden, and is
AVAILABLE at the station where it is returned. A confirmed slot that is never used expires.
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, F, OuterRef, Q
from django.utils import timezone

from fleet.models import Bike, Station

from . import notifications
from .models import Payment, Rental, Reservation
from .payments import new_reference, process_card_payment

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
                reservation = Reservation.objects.create(
                    user=user, bike=bike, station=bike.station, start_at=start, end_at=end,
                    estimated_price=estimate_price(bike.hourly_rate, start, end),
                    status=Reservation.Status.PENDING, created_at=now,
                    # Never hold a slot past its own start.
                    expires_at=min(now + PAYMENT_HOLD, start),
                )
                notifications.reservation_held(reservation)
                return reservation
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
        if result.success:
            notifications.payment_succeeded(reservation, payment)
        else:
            notifications.payment_declined(reservation, payment)
    return payment, result.success


@transaction.atomic
def expire_unpaid_reservations(now=None) -> int:
    """Release held reservations whose payment time is over; their unpaid payment attempts become FAILED."""
    now = now or timezone.now()
    lapsed = list(Reservation.objects.select_for_update(of=("self",)).select_related("bike", "station")
                  .filter(status=Reservation.Status.PENDING, expires_at__lte=now))
    for reservation in lapsed:
        reservation.status = Reservation.Status.EXPIRED
        reservation.save(update_fields=["status"])
        Payment.objects.filter(reservation=reservation, status=Payment.Status.PENDING).update(
            status=Payment.Status.FAILED)
        notifications.reservation_unpaid(reservation)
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

    refund = None
    if payment is not None:
        if (payment.status == Payment.Status.PAID
                and reservation.start_at - now >= Reservation.CANCELLATION_DEADLINE):
            payment.status = Payment.Status.REFUNDED
            payment.save(update_fields=["status"])
            refund = payment
        elif payment.status == Payment.Status.PENDING:
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status"])
    reservation.status = Reservation.Status.CANCELLED
    reservation.cancelled_at = now
    reservation.save(update_fields=["status", "cancelled_at"])
    notifications.reservation_cancelled(reservation, refund)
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


# --- Rentals: start, return and automatic statuses (US-21, US-22) --------------------------------------

def active_rental(user):
    """The ride the user is on right now, if any."""
    return (Rental.objects.filter(user=user, status=Rental.Status.ACTIVE)
            .select_related("bike", "start_station", "reservation").first())


def ride_cost(rental: Rental, now=None) -> Decimal:
    """Price of the ride so far, from the time actually ridden at the bike's hourly rate."""
    return estimate_price(rental.bike.hourly_rate, rental.started_at, now or timezone.now())


def prepaid_amount(rental: Rental) -> Decimal:
    """What the customer already paid when booking: the reservation's payment, if it was paid."""
    reservation = rental.reservation
    payment = getattr(reservation, "payment", None) if reservation is not None else None
    if payment is not None and payment.status == Payment.Status.PAID:
        return payment.amount
    return Decimal("0.00")


def stations_with_free_docks():
    """Open stations where a bike can be returned, each with ``free_docks``."""
    return (Station.objects.filter(is_active=True)
            .annotate(docked=Count("bikes"))
            .filter(docked__lt=F("capacity"))
            .annotate(free_docks=F("capacity") - F("docked"))
            .order_by("name"))


# --- QR codes: what the customer can do with the bike in front of them ----------------------------------

# A booking made from the QR code starts in a few minutes: enough time to pay, and because rides open
# START_EARLY before their slot, the customer can leave as soon as it is paid.
SCAN_LEAD = timedelta(minutes=10)
SCAN_DURATIONS = [30, 60, 120, 240]


def scan_actions(user, bike: Bike, now=None) -> dict:
    """What scanning ``bike`` offers ``user``: a ``state`` and what its page needs.

    States: riding (return it), pay, start, upcoming (booked for later), busy (already on another bike),
    book (free now) and unavailable.
    """
    now = now or timezone.now()
    ride = active_rental(user)
    if ride is not None and ride.bike_id == bike.pk:
        return {"state": "riding", "rental": ride}
    reservation = (Reservation.objects.select_related("station")
                   .filter(Q(status=Reservation.Status.ACTIVE)
                           | Q(status=Reservation.Status.PENDING, expires_at__gt=now),
                           user=user, bike=bike, end_at__gt=now).order_by("start_at").first())
    if reservation is not None and reservation.status == Reservation.Status.PENDING:
        return {"state": "pay", "reservation": reservation}
    if ride is not None:
        return {"state": "busy", "rental": ride}
    if reservation is not None:
        return {"state": "start" if reservation.can_start_ride else "upcoming", "reservation": reservation}

    start = (now + SCAN_LEAD + timedelta(minutes=1)).replace(second=0, microsecond=0)
    options = []
    for minutes in SCAN_DURATIONS:
        end = start + timedelta(minutes=minutes)
        if not available_bikes(start, end).filter(pk=bike.pk).exists():
            break  # booked by someone else before the end: longer slots don't fit either
        options.append({"minutes": minutes, "price": estimate_price(bike.hourly_rate, start, end)})
    if options:
        return {"state": "book", "start": start, "options": options}
    others = available_now(station=bike.station)[:4] if bike.station_id else []
    return {"state": "unavailable", "others": others}


@transaction.atomic
def start_rental(user, reservation_id, now=None) -> Rental:
    """Start the ride of a confirmed reservation: the bike is taken from its station and the
    reservation is converted into a rental. Raises BookingError with a message for the customer."""
    now = now or timezone.now()
    try:
        reservation = (Reservation.objects.select_for_update().select_related("bike", "station")
                       .get(pk=reservation_id, user=user))
    except Reservation.DoesNotExist:
        raise BookingError("This reservation doesn't exist.") from None
    if reservation.status == Reservation.Status.CONVERTED:
        raise BookingError("This ride has already been started.")
    if reservation.status == Reservation.Status.PENDING:
        raise BookingError("Pay for the reservation first, then you can start the ride.")
    if reservation.status != Reservation.Status.ACTIVE:
        raise BookingError("This reservation is no longer active.")
    if now >= reservation.end_at:
        raise BookingError("The time slot of this reservation is over.")
    if now < reservation.ride_opens_at:
        raise BookingError("Your ride opens at "
                           f"{timezone.localtime(reservation.ride_opens_at):%a %d %b, %H:%M}.")
    if Rental.objects.filter(user=user, status=Rental.Status.ACTIVE).exists():
        raise BookingError("You already have a ride in progress. Return that bike first.")

    bike = Bike.objects.select_for_update(of=("self",)).get(pk=reservation.bike_id)
    if bike.status not in BOOKABLE_STATUSES or bike.station_id != reservation.station_id:
        raise BookingError(f"Bike {bike.code} isn't at {reservation.station.name} right now. "
                           "Please ask the station staff for another bike.")
    try:
        with transaction.atomic():
            rental = Rental.objects.create(user=user, bike=bike, reservation=reservation,
                                           start_station=reservation.station, started_at=now)
    except IntegrityError:  # someone else is on that bike, or the user started another ride at the same time
        raise BookingError("This ride can't be started right now.") from None
    bike.status, bike.station = Bike.Status.IN_USE, None
    bike.save(update_fields=["status", "station", "updated_at"])
    reservation.status = Reservation.Status.CONVERTED
    reservation.save(update_fields=["status"])
    return rental


@transaction.atomic
def return_rental(user, rental_id, station_id, now=None) -> Rental:
    """Finish a ride at ``station_id``: the bike is docked there and becomes available again.

    The booking was paid in advance, so the ride costs the booked price, or the time actually ridden at the
    hourly rate if that is more. Only the extra is charged now (to the sandbox card).
    Raises BookingError with a message for the customer.
    """
    ended_at = now or timezone.now()
    try:
        rental = (Rental.objects.select_for_update(of=("self",))
                  .select_related("bike", "reservation").get(pk=rental_id, user=user))
    except Rental.DoesNotExist:
        raise BookingError("This ride doesn't exist.") from None
    if rental.status != Rental.Status.ACTIVE:
        raise BookingError("This ride is already finished.")
    try:
        station = Station.objects.select_for_update().get(pk=station_id, is_active=True)
    except (Station.DoesNotExist, ValueError, TypeError):
        raise BookingError("Pick an open station to return the bike to.") from None
    if station.bikes.count() >= station.capacity:
        raise BookingError(f"{station.name} has no free dock. Please pick another station.")

    cost = estimate_price(rental.bike.hourly_rate, rental.started_at, ended_at)
    prepaid = prepaid_amount(rental)
    rental.total_price = max(cost, prepaid)
    extra = rental.total_price - prepaid
    payment = Payment.objects.select_for_update().filter(rental=rental).first()
    if extra > 0:
        payment = payment or Payment(rental=rental, method=Payment.Method.CARD)
        payment.amount, payment.status = extra, Payment.Status.PAID
        payment.paid_at, payment.transaction_reference = ended_at, new_reference()
        payment.save()
        notifications.extra_time_charged(rental, payment)
    elif payment is not None and payment.status == Payment.Status.PENDING:
        payment.delete()  # nothing left to pay

    rental.status, rental.ended_at, rental.end_station = Rental.Status.COMPLETED, ended_at, station
    rental.save(update_fields=["status", "ended_at", "end_station", "total_price"])
    bike = Bike.objects.select_for_update(of=("self",)).get(pk=rental.bike_id)
    bike.status, bike.station = Bike.Status.AVAILABLE, station
    bike.save(update_fields=["status", "station", "updated_at"])
    return rental


@transaction.atomic
def expire_missed_reservations(now=None) -> int:
    """A confirmed reservation whose slot is over without a ride was missed: it expires (no refund)."""
    now = now or timezone.now()
    missed = list(Reservation.objects.select_for_update(of=("self",)).select_related("bike", "station")
                  .filter(status=Reservation.Status.ACTIVE, end_at__lte=now))
    for reservation in missed:
        reservation.status = Reservation.Status.EXPIRED
        reservation.save(update_fields=["status"])
        notifications.reservation_missed(reservation)
    return len(missed)


def refresh_statuses(now=None) -> dict:
    """Bring reservations up to date: release unpaid holds and expire missed slots. Safe to call any time."""
    return {"unpaid": expire_unpaid_reservations(now), "missed": expire_missed_reservations(now)}
