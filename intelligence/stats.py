"""Fleet and rental statistics for the administrator dashboard (US-25), and stored forecasts compared with the
platform's own rentals (US-26)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from accounts.models import User
from fleet.models import Bike, MaintenanceLog, Station
from rentals.models import Payment, Rental, Reservation

from .models import DemandPrediction

RANGES = (7, 30, 90)
DEFAULT_RANGE = 30
LOW_BATTERY = 20
COMPARISON_ROWS = 24


def parse_range(value) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        return DEFAULT_RANGE
    return days if days in RANGES else DEFAULT_RANGE


def _zero(value):
    return value if value is not None else Decimal("0")


def fleet() -> dict:
    """The fleet and the stations right now."""
    by_status = dict(Bike.objects.values_list("status").annotate(n=Count("pk")))
    in_service = sum(by_status.get(s, 0) for s in (Bike.Status.AVAILABLE, Bike.Status.RESERVED, Bike.Status.IN_USE))
    active_stations = Station.objects.filter(is_active=True)
    capacity = active_stations.aggregate(total=Sum("capacity"))["total"] or 0
    docked = Bike.objects.filter(station__is_active=True).count()
    return {
        "total": sum(by_status.values()),
        "by_status": [(label, by_status.get(value, 0)) for value, label in Bike.Status.choices],
        "available": by_status.get(Bike.Status.AVAILABLE, 0),
        "in_use": by_status.get(Bike.Status.IN_USE, 0),
        "utilisation": round(100 * by_status.get(Bike.Status.IN_USE, 0) / in_service) if in_service else 0,
        "by_type": [(label, Bike.objects.filter(bike_type=value).exclude(status=Bike.Status.RETIRED).count())
                    for value, label in Bike.BikeType.choices],
        "low_battery": Bike.objects.filter(bike_type=Bike.BikeType.ELECTRIC, battery_level__lte=LOW_BATTERY)
                           .exclude(status=Bike.Status.RETIRED).count(),
        "open_maintenance": MaintenanceLog.objects.filter(resolved_at__isnull=True).count(),
        "stations": active_stations.count(), "stations_total": Station.objects.count(),
        "capacity": capacity, "docked": docked,
        "dock_usage": round(100 * docked / capacity) if capacity else 0,
    }


def rentals(days: int, now=None) -> dict:
    """Rentals, revenue, reservations and customers over the last ``days`` days."""
    now = now or timezone.now()
    since = now - timedelta(days=days)
    started = Rental.objects.filter(started_at__gte=since)
    completed = Rental.objects.filter(status=Rental.Status.COMPLETED, ended_at__gte=since)
    ride_time = ExpressionWrapper(F("ended_at") - F("started_at"), output_field=DurationField())

    today = timezone.localdate(now)
    per_day = dict(started.annotate(day=TruncDate("started_at")).values_list("day").annotate(n=Count("pk")))
    days_back = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    daily = [(day, per_day.get(day, 0)) for day in days_back]

    payments = Payment.objects.filter(created_at__gte=since)
    paid = payments.filter(status=Payment.Status.PAID)
    stations = (started.values("start_station__name").annotate(n=Count("pk")).order_by("-n", "start_station__name")[:5])
    return {
        "days": days,
        "started": started.count(),
        "completed": completed.count(),
        "active_now": Rental.objects.filter(status=Rental.Status.ACTIVE).count(),
        "avg_duration": completed.aggregate(avg=Avg(ride_time))["avg"],
        "avg_price": completed.aggregate(avg=Avg("total_price"))["avg"],
        "revenue": _zero(paid.aggregate(total=Sum("amount"))["total"]),
        "payments": {value: payments.filter(status=value).count() for value in Payment.Status.values},
        "daily": daily,
        "top_stations": [(row["start_station__name"], row["n"]) for row in stations],
        "awaiting_payment": Reservation.objects.filter(status=Reservation.Status.PENDING, expires_at__gt=now).count(),
        "confirmed_upcoming": Reservation.objects.filter(status=Reservation.Status.ACTIVE, end_at__gt=now).count(),
        "customers": User.objects.filter(role=User.Role.CUSTOMER, is_active=True).count(),
        "new_customers": User.objects.filter(role=User.Role.CUSTOMER, date_joined__gte=since).count(),
    }


def forecast_vs_platform(now=None, limit: int = COMPARISON_ROWS) -> list[dict]:
    """Stored forecasts for hours that are over, next to the rentals SmartBike really started in that hour."""
    now = now or timezone.now()
    latest = {}
    for prediction in (DemandPrediction.objects.filter(target_datetime__lt=now - timedelta(hours=1))
                       .order_by("-target_datetime", "-created_at")):
        latest.setdefault(prediction.target_datetime, prediction)
        if len(latest) >= limit:
            break
    rows = []
    for hour, prediction in latest.items():
        actual = Rental.objects.filter(started_at__gte=hour, started_at__lt=hour + timedelta(hours=1)).count()
        rows.append({"hour": hour, "predicted": prediction.predicted_count, "actual": actual})
    return rows
