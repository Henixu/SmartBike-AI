"""Reservations, rentals and payments.

Users and bikes are protected from deletion once they have a rental or
reservation, so the history and the payments stay complete. Deactivate a user
(``is_active = False``) or retire a bike instead of deleting it.
"""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Func, Q
from django.urls import reverse
from django.utils import timezone

from fleet.models import Bike, Station


class TsTzRange(Func):
    """PostgreSQL ``tstzrange(start, end)``: the booked time slot, used to detect overlaps."""

    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


class Reservation(models.Model):
    """A bike booked at a station for a time slot (US-15 → US-17)."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Awaiting payment"
        ACTIVE = "ACTIVE", "Confirmed"
        CONVERTED = "CONVERTED", "Converted to rental"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"

    # Customers can cancel until this long before the start of the slot.
    CANCELLATION_DEADLINE = timedelta(minutes=30)
    # The ride can be started this long before the slot begins (US-21).
    START_EARLY = timedelta(minutes=15)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reservations")
    bike = models.ForeignKey(Bike, on_delete=models.PROTECT, related_name="reservations")
    station = models.ForeignKey(Station, on_delete=models.PROTECT, related_name="reservations")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    start_at = models.DateTimeField(db_index=True)
    end_at = models.DateTimeField()
    estimated_price = models.DecimalField(max_digits=8, decimal_places=2,
                                          validators=[MinValueValidator(Decimal("0"))])
    created_at = models.DateTimeField(default=timezone.now)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # Payment deadline of a PENDING reservation: the slot is held until then (US-19).
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-start_at"]
        constraints = [
            models.CheckConstraint(condition=Q(end_at__gt=F("start_at")), name="reservation_ends_after_start"),
            models.CheckConstraint(condition=Q(estimated_price__gte=0), name="reservation_price_not_negative"),
            models.CheckConstraint(condition=Q(expires_at__isnull=True) | Q(expires_at__gt=F("created_at")),
                                   name="reservation_expires_after_creation"),
            # No double booking: two held (awaiting payment) or confirmed slots of the same bike (or of the
            # same user) can't overlap. Enforced by PostgreSQL, so it holds even when two people book at the
            # same moment.
            ExclusionConstraint(
                name="no_overlapping_reservations_per_bike",
                expressions=[(TsTzRange("start_at", "end_at"), RangeOperators.OVERLAPS),
                             ("bike", RangeOperators.EQUAL)],
                condition=Q(status__in=["PENDING", "ACTIVE"]),
            ),
            ExclusionConstraint(
                name="no_overlapping_reservations_per_user",
                expressions=[(TsTzRange("start_at", "end_at"), RangeOperators.OVERLAPS),
                             ("user", RangeOperators.EQUAL)],
                condition=Q(status__in=["PENDING", "ACTIVE"]),
            ),
        ]

    def __str__(self):
        return f"Reservation #{self.pk}: {self.user} / {self.bike.code}"

    @property
    def duration(self) -> timedelta:
        return self.end_at - self.start_at

    @property
    def is_confirmed(self) -> bool:
        return self.status == self.Status.ACTIVE

    @property
    def is_awaiting_payment(self) -> bool:
        """Held for the customer and still payable: pending and the payment deadline hasn't passed."""
        return (self.status == self.Status.PENDING
                and (self.expires_at is None or self.expires_at > timezone.now()))

    @property
    def is_upcoming(self) -> bool:
        return (self.is_confirmed and self.end_at > timezone.now()) or self.is_awaiting_payment

    @property
    def ride_opens_at(self):
        return self.start_at - self.START_EARLY

    @property
    def can_start_ride(self) -> bool:
        """Paid, not used yet, and now is between the opening of the ride and the end of the slot."""
        now = timezone.now()
        return self.is_confirmed and self.ride_opens_at <= now < self.end_at

    @property
    def can_be_cancelled(self) -> bool:
        """Unpaid holds can be dropped any time; confirmed bookings until CANCELLATION_DEADLINE before the start."""
        if self.is_awaiting_payment:
            return True
        return (self.is_confirmed
                and self.start_at - timezone.now() > self.CANCELLATION_DEADLINE)

    @property
    def display_status(self) -> str:
        """Status as the customer sees it: a confirmed slot that is over shows as finished."""
        if self.status == self.Status.PENDING and not self.is_awaiting_payment:
            return self.Status.EXPIRED.label
        if self.is_confirmed and self.end_at <= timezone.now():
            return "Finished"
        if self.is_confirmed and self.start_at <= timezone.now():
            return "In progress"
        return self.get_status_display()


class Rental(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="rentals")
    bike = models.ForeignKey(Bike, on_delete=models.PROTECT, related_name="rentals")
    reservation = models.OneToOneField(Reservation, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="rental")
    start_station = models.ForeignKey(Station, on_delete=models.PROTECT, related_name="rentals_started")
    end_station = models.ForeignKey(Station, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="rentals_ended")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    total_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True,
                                      validators=[MinValueValidator(Decimal("0"))])

    class Meta:
        ordering = ["-started_at"]
        constraints = [
            models.CheckConstraint(condition=Q(ended_at__isnull=True) | Q(ended_at__gte=F("started_at")),
                                   name="rental_ends_after_start"),
            models.CheckConstraint(condition=~Q(status="COMPLETED") | Q(ended_at__isnull=False),
                                   name="completed_rental_has_end_time"),
            models.CheckConstraint(condition=Q(total_price__isnull=True) | Q(total_price__gte=0),
                                   name="rental_price_not_negative"),
            # A bike can be ridden by one person at a time, and a user rides one bike at a time.
            models.UniqueConstraint(fields=["bike"], condition=Q(status="ACTIVE"),
                                    name="one_active_rental_per_bike"),
            models.UniqueConstraint(fields=["user"], condition=Q(status="ACTIVE"),
                                    name="one_active_rental_per_user"),
        ]

    def __str__(self):
        return f"Rental #{self.pk}: {self.user} / {self.bike.code}"

    @property
    def duration(self):
        """Time ridden so far (or in total once the rental has ended)."""
        return (self.ended_at or timezone.now()) - self.started_at


class Payment(models.Model):
    class Method(models.TextChoices):
        CARD = "CARD", "Card"
        CASH = "CASH", "Cash"
        WALLET = "WALLET", "Wallet"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        FAILED = "FAILED", "Failed"
        REFUNDED = "REFUNDED", "Refunded"

    reservation = models.OneToOneField(
        Reservation,
        on_delete=models.PROTECT,
        related_name="payment",
        null=True,
        blank=True,
    )
    rental = models.OneToOneField(
        Rental,
        on_delete=models.PROTECT,
        related_name="payment",
        null=True,
        blank=True,
    )
    amount = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    method = models.CharField(max_length=10, choices=Method.choices, default=Method.CARD)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    transaction_reference = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gte=0), name="payment_amount_not_negative"),
            models.CheckConstraint(condition=~Q(status="PAID") | Q(paid_at__isnull=False),
                                   name="paid_payment_has_paid_at"),
            models.CheckConstraint(
                condition=~Q(status="REFUNDED") | Q(paid_at__isnull=False),
                name="refunded_payment_has_paid_at",
            ),
            models.CheckConstraint(
                condition=Q(reservation__isnull=False) | Q(rental__isnull=False),
                name="payment_has_reservation_or_rental",
            ),
        ]

    def __str__(self):
        return f"Payment #{self.pk}: {self.amount} ({self.get_status_display()})"


class Notification(models.Model):
    """Message to a customer about a reservation or a payment, shown under the bell of the navbar."""

    class Kind(models.TextChoices):
        RESERVATION = "RESERVATION", "Reservation"
        PAYMENT = "PAYMENT", "Payment"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    title = models.CharField(max_length=100)
    body = models.CharField(max_length=255)
    # What the notification opens. Without a target it opens the customer's reservations.
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    rental = models.ForeignKey(Rental, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["user", "-created_at"], name="notification_user_recent")]

    def __str__(self):
        return f"{self.user}: {self.title}"

    def get_absolute_url(self):
        if self.rental_id:
            return reverse("rentals:rental_detail", args=[self.rental_id])
        if self.reservation_id and (self.reservation.is_awaiting_payment or self.reservation.is_upcoming):
            return reverse("rentals:pay_reservation", args=[self.reservation_id])
        past = "" if self.reservation_id is None else "?tab=past"
        return reverse("rentals:reservation_list") + past
