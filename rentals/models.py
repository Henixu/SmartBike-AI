"""Reservations, rentals and payments.

Users and bikes are protected from deletion once they have a rental or
reservation, so the history and the payments stay complete. Deactivate a user
(``is_active = False``) or retire a bike instead of deleting it.
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from fleet.models import Bike, Station


class Reservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CONVERTED = "CONVERTED", "Converted to rental"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reservations")
    bike = models.ForeignKey(Bike, on_delete=models.PROTECT, related_name="reservations")
    station = models.ForeignKey(Station, on_delete=models.PROTECT, related_name="reservations")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    starts_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Scheduled start of the reservation, used for free-cancellation rules.",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(expires_at__gt=F("created_at")),
                                   name="reservation_expires_after_creation"),
            models.CheckConstraint(
                condition=Q(starts_at__isnull=True) | Q(starts_at__gt=F("created_at")),
                name="reservation_start_after_creation",
            ),
            # A bike, and a user, can hold only one active reservation at a time.
            models.UniqueConstraint(fields=["bike"], condition=Q(status="ACTIVE"),
                                    name="one_active_reservation_per_bike"),
            models.UniqueConstraint(fields=["user"], condition=Q(status="ACTIVE"),
                                    name="one_active_reservation_per_user"),
        ]

    def __str__(self):
        return f"Reservation #{self.pk}: {self.user} / {self.bike.code}"

    @property
    def estimated_amount(self):
        """Epic 5 has not yet stored a duration, so the sandbox uses one hourly rental."""
        return self.bike.hourly_rate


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
