"""Stations, bikes and maintenance.

Station locations are simulated: the Kaggle dataset only has city-wide demand.
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class Station(models.Model):
    name = models.CharField(max_length=100, unique=True)
    address = models.CharField(max_length=255, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6,
                                   validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.DecimalField(max_digits=9, decimal_places=6,
                                    validators=[MinValueValidator(-180), MaxValueValidator(180)])
    capacity = models.PositiveSmallIntegerField(help_text="Number of docks.", validators=[MinValueValidator(1)])
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=Q(capacity__gte=1), name="station_capacity_positive"),
        ]

    def __str__(self):
        return self.name


class Bike(models.Model):
    class BikeType(models.TextChoices):
        CLASSIC = "CLASSIC", "Classic"
        ELECTRIC = "ELECTRIC", "Electric"

    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        RESERVED = "RESERVED", "Reserved"
        IN_USE = "IN_USE", "In use"
        MAINTENANCE = "MAINTENANCE", "Maintenance"
        RETIRED = "RETIRED", "Retired"

    code = models.CharField(max_length=20, unique=True, help_text="Label painted on the frame, e.g. SB-0001.")
    bike_type = models.CharField(max_length=10, choices=BikeType.choices, default=BikeType.CLASSIC)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.AVAILABLE, db_index=True)
    # Empty while the bike is being ridden or is in the workshop.
    station = models.ForeignKey(Station, on_delete=models.SET_NULL, null=True, blank=True, related_name="bikes")
    battery_level = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Percent. Electric bikes only.",
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    hourly_rate = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("2.00"),
                                      validators=[MinValueValidator(Decimal("0"))])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(condition=Q(hourly_rate__gte=0), name="bike_hourly_rate_not_negative"),
            models.CheckConstraint(
                condition=Q(battery_level__isnull=True) | Q(battery_level__lte=100),
                name="bike_battery_level_max_100",
            ),
            models.CheckConstraint(
                condition=Q(bike_type="ELECTRIC") | Q(battery_level__isnull=True),
                name="bike_battery_only_for_electric",
            ),
        ]

    def __str__(self):
        return f"{self.code} ({self.get_bike_type_display()})"


class MaintenanceLog(models.Model):
    bike = models.ForeignKey(Bike, on_delete=models.CASCADE, related_name="maintenance_logs")
    issue = models.TextField()
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="maintenance_reports")
    reported_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    cost = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True,
                               validators=[MinValueValidator(Decimal("0"))])

    class Meta:
        ordering = ["-reported_at"]

    def __str__(self):
        return f"{self.bike.code}: {self.issue[:40]}"

    @property
    def is_resolved(self) -> bool:
        return self.resolved_at is not None


class BikeTransfer(models.Model):
    """Bikes moved from one station to another by an administrator."""

    source = models.ForeignKey(Station, on_delete=models.SET_NULL, null=True, related_name="transfers_out")
    destination = models.ForeignKey(Station, on_delete=models.SET_NULL, null=True, related_name="transfers_in")
    bikes = models.ManyToManyField(Bike, related_name="transfers")
    # Kept apart from ``bikes`` so the history stays right if a bike is deleted later.
    quantity = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    moved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                 related_name="bike_transfers")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.quantity} bike(s): {self.source} → {self.destination}"
