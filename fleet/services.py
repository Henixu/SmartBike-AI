"""Moving bikes between stations (fleet rebalancing by administrators)."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from rentals.models import Rental, Reservation

from .models import Bike, BikeTransfer, Station

# Period used to show how busy a station is.
DEMAND_DAYS = 7
# A station needs bikes under LOW_FILL of its docks, and can give some above TARGET_FILL.
LOW_FILL = 0.30
TARGET_FILL = 0.50
MAX_SUGGESTIONS = 3


class TransferError(Exception):
    """A transfer was refused. The message is shown to the administrator."""


def _held_bike_ids(now):
    """Bikes a customer has booked, or holds while paying. They must stay at the station of the booking."""
    return Reservation.objects.filter(
        Q(status=Reservation.Status.ACTIVE, end_at__gt=now)
        | Q(status=Reservation.Status.PENDING, expires_at__gt=now)).values("bike_id")


def movable_bikes(now=None):
    """Docked bikes that can be moved: available, and not promised to a customer."""
    return (Bike.objects.filter(status=Bike.Status.AVAILABLE, station__isnull=False)
            .exclude(pk__in=_held_bike_ids(now or timezone.now())))


@transaction.atomic
def transfer_bikes(source: Station, destination: Station, quantity: int, user, bike_type: str = "") -> BikeTransfer:
    """Move ``quantity`` bikes from ``source`` to ``destination``, all or nothing, and record who did it."""
    if source.pk == destination.pk:
        raise TransferError("Pick two different stations.")
    if quantity < 1:
        raise TransferError("Move at least one bike.")
    # Same lock order as returning a ride (station, then bike): the docks and the bikes can't change meanwhile.
    stations = {s.pk: s for s in Station.objects.select_for_update()
                .filter(pk__in=[source.pk, destination.pk]).order_by("pk")}
    if len(stations) != 2:
        raise TransferError("One of these stations no longer exists.")
    source, destination = stations[source.pk], stations[destination.pk]
    if not destination.is_active:
        raise TransferError(f"{destination.name} is closed. Pick an open station.")

    free_docks = max(0, destination.capacity - destination.bikes.count())
    if quantity > free_docks:
        raise TransferError(f"{destination.name} has only {free_docks} free dock{'' if free_docks == 1 else 's'}.")

    # Lock every candidate first and look at the bookings afterwards: a booking also locks its bike, so one
    # made at the same moment is either visible here or sees the bike at its new station.
    docked = Bike.objects.select_for_update().filter(station=source, status=Bike.Status.AVAILABLE)
    if bike_type:
        docked = docked.filter(bike_type=bike_type)
    candidates = list(docked.order_by("pk"))
    held = set(_held_bike_ids(timezone.now()).filter(bike__in=candidates).values_list("bike_id", flat=True))
    free = [bike for bike in candidates if bike.pk not in held]
    if quantity > len(free):
        kind = f"{Bike.BikeType(bike_type).label.lower()} " if bike_type else ""
        raise TransferError(f"{source.name} has only {len(free)} {kind}bike{'' if len(free) == 1 else 's'} that can be "
                            "moved. Booked bikes stay where the customer expects them.")

    chosen = free[:quantity]
    Bike.objects.filter(pk__in=[b.pk for b in chosen]).update(station=destination, updated_at=timezone.now())
    transfer = BikeTransfer.objects.create(source=source, destination=destination, quantity=quantity, moved_by=user)
    transfer.bikes.set(chosen)
    return transfer


def station_balance(now=None) -> list[Station]:
    """Open stations, busiest first, with ``docked``, ``movable``, ``free_docks``, ``demand`` and ``fill``."""
    now = now or timezone.now()
    since = now - timedelta(days=DEMAND_DAYS)
    demand = dict(Rental.objects.filter(started_at__gte=since).order_by()
                  .values_list("start_station").annotate(n=Count("pk")))
    movable = dict(movable_bikes(now).order_by().values_list("station").annotate(n=Count("pk")))
    stations = list(Station.objects.filter(is_active=True).annotate(docked=Count("bikes")))
    for station in stations:
        station.demand = demand.get(station.pk, 0)
        station.movable = movable.get(station.pk, 0)
        station.free_docks = max(0, station.capacity - station.docked)
        station.fill = station.movable / station.capacity
    return sorted(stations, key=lambda s: (-s.demand, s.fill, s.name))


def suggest_transfers(stations: list[Station]) -> list[dict]:
    """Bring short stations (busiest first) back to half full from the fullest stations."""
    spare = {s.pk: s.movable - round(s.capacity * TARGET_FILL) for s in stations}
    suggestions = []
    for needy in (s for s in stations if s.fill < LOW_FILL):
        donor = max(stations, key=lambda s: spare[s.pk])
        wanted = min(round(needy.capacity * TARGET_FILL) - needy.movable, needy.free_docks)
        quantity = min(wanted, spare[donor.pk])
        if quantity < 1:
            continue
        spare[donor.pk] -= quantity
        suggestions.append({"source": donor, "destination": needy, "quantity": quantity})
        if len(suggestions) == MAX_SUGGESTIONS:
            break
    return suggestions
