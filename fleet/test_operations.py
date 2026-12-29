"""Live map, transfers between stations and QR labels (administrators)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from rentals.models import Rental, Reservation

from . import services, simulation
from .models import Bike, BikeTransfer, Station

pytestmark = pytest.mark.django_db


def make_station(name, bikes=0, capacity=10, lat="36.80", lng="10.18", **kwargs):
    station = Station.objects.create(name=name, latitude=Decimal(lat), longitude=Decimal(lng), capacity=capacity, **kwargs)
    for i in range(bikes):
        Bike.objects.create(code=f"{name}-{i}", station=station)
    return station


def make_user(name, **kwargs):
    return User.objects.create_user(name, f"{name}@example.com", "x-Strong-pass-1", **kwargs)


@pytest.fixture
def boss():
    return make_user("boss", role=User.Role.ADMIN)


@pytest.fixture
def admin_client(client, boss):
    client.force_login(boss)
    return client


@pytest.fixture
def a():
    return make_station("A", bikes=1)


@pytest.fixture
def b():
    return make_station("B", bikes=8, lat="36.83", lng="10.20")


def book(bike, status=Reservation.Status.ACTIVE, starts=timedelta(hours=2), **kwargs):
    start = timezone.now() + starts
    return Reservation.objects.create(user=make_user(f"rider-{bike.pk}"), bike=bike, station=bike.station, start_at=start,
                                      end_at=start + timedelta(hours=1), estimated_price=2, status=status, **kwargs)


# --- Transfers -------------------------------------------------------------------------------------------

def test_transfer_moves_bikes_and_is_recorded(admin_client, boss, a, b):
    response = admin_client.post(reverse("fleet:transfers"), {"source": b.pk, "destination": a.pk, "quantity": 3})
    assert response.status_code == 302
    assert (a.bikes.count(), b.bikes.count()) == (4, 5)
    transfer = BikeTransfer.objects.get()
    assert (transfer.source, transfer.destination, transfer.quantity, transfer.moved_by) == (b, a, 3, boss)
    assert all(bike.station == a for bike in transfer.bikes.all()) and transfer.bikes.count() == 3
    assert "B → A" in admin_client.get(reverse("fleet:transfers")).content.decode()


def test_booked_and_held_bikes_stay(boss, a, b):
    bikes = list(b.bikes.all())
    book(bikes[0])
    book(bikes[1], Reservation.Status.PENDING, expires_at=timezone.now() + timedelta(minutes=5))
    lapsed = book(bikes[2], Reservation.Status.PENDING, created_at=timezone.now() - timedelta(hours=1),
                  expires_at=timezone.now() - timedelta(minutes=5))
    book(bikes[3], Reservation.Status.CANCELLED)
    bikes[4].status = Bike.Status.MAINTENANCE
    bikes[4].save()
    with pytest.raises(services.TransferError, match="only 5 bikes"):
        services.transfer_bikes(b, a, 6, boss)
    assert b.bikes.count() == 8  # all or nothing
    moved = set(services.transfer_bikes(b, a, 5, boss).bikes.all())
    assert lapsed.bike in moved and not moved & {bikes[0], bikes[1], bikes[4]}


def test_transfer_needs_free_docks(boss, b):
    full = make_station("Full", bikes=2, capacity=3)
    with pytest.raises(services.TransferError, match="only 1 free dock\\."):
        services.transfer_bikes(b, full, 2, boss)


def test_transfer_refuses_same_or_closed_station(boss, a, b):
    with pytest.raises(services.TransferError, match="different"):
        services.transfer_bikes(b, b, 1, boss)
    a.is_active = False
    a.save()
    with pytest.raises(services.TransferError, match="closed"):
        services.transfer_bikes(b, a, 1, boss)


def test_transfer_by_type(boss, a, b):
    electric = Bike.objects.create(code="E", station=b, bike_type=Bike.BikeType.ELECTRIC, battery_level=80)
    transfer = services.transfer_bikes(b, a, 1, boss, Bike.BikeType.ELECTRIC)
    assert list(transfer.bikes.all()) == [electric]
    with pytest.raises(services.TransferError, match="0 electric bikes"):
        services.transfer_bikes(b, a, 1, boss, Bike.BikeType.ELECTRIC)


@pytest.mark.parametrize("data", [{"quantity": 0}, {"quantity": -2}, {"quantity": "x"}, {"destination": ""}])
def test_transfer_form_errors(admin_client, a, b, data):
    response = admin_client.post(reverse("fleet:transfers"),
                                 {"source": b.pk, "destination": a.pk, "quantity": 1, **data})
    assert response.status_code == 200 and response.context["form"].errors
    assert not BikeTransfer.objects.exists()


def test_suggestion_refills_the_short_station(admin_client, a, b):
    [suggestion] = services.suggest_transfers(services.station_balance())
    assert (suggestion["source"], suggestion["destination"], suggestion["quantity"]) == (b, a, 3)
    page = admin_client.get(reverse("fleet:transfers"), {"source": b.pk, "destination": a.pk, "quantity": 3})
    assert page.context["form"]["quantity"].value() == "3"


# --- Live map ----------------------------------------------------------------------------------------------

def test_live_map_lists_only_rides_in_progress(admin_client, a, b):
    riding, returned = b.bikes.all()[:2]
    rider = make_user("amira", first_name="Amira")
    now = timezone.now()
    Rental.objects.create(user=rider, bike=riding, start_station=b, started_at=now - timedelta(minutes=30))
    Rental.objects.create(user=rider, bike=returned, start_station=b, end_station=a, status=Rental.Status.COMPLETED,
                          started_at=now - timedelta(hours=2), ended_at=now - timedelta(hours=1))
    [ride] = admin_client.get(reverse("fleet:live_data")).json()["rides"]
    assert (ride["bike"], ride["rider"], ride["station"], ride["minutes"]) == (riding.code, "Amira", "B", 30)
    assert ride["late"] is False
    assert abs(ride["lat"] - 36.82) < 0.1 and abs(ride["lng"] - 10.19) < 0.1
    assert admin_client.get(reverse("fleet:live_map")).status_code == 200


def test_ride_past_its_booking_is_late(admin_client, b):
    bike = b.bikes.first()
    reservation = book(bike, Reservation.Status.CONVERTED, starts=timedelta(hours=-3))
    Rental.objects.create(user=reservation.user, bike=bike, start_station=b, reservation=reservation,
                          started_at=reservation.start_at)
    assert admin_client.get(reverse("fleet:live_data")).json()["rides"][0]["late"] is True


def test_simulated_rides_are_marked_and_never_saved(admin_client, a, b):
    url = reverse("fleet:live_data")
    rides = admin_client.get(url, {"simulate": 10}).json()["rides"]
    assert len(rides) == 9 == len({ride["bike"] for ride in rides})  # every docked bike, once
    assert all(ride["simulated"] and 0 <= ride["minutes"] < 60 for ride in rides)
    assert not Rental.objects.exists() and not Bike.objects.exclude(status=Bike.Status.AVAILABLE).exists()
    for value in ("0", "", "-1", "999999", "x"):
        assert admin_client.get(url, {"simulate": value}).json()["rides"] == []


def test_simulated_ride_goes_on_then_restarts():
    number, elapsed = simulation.current_ride(5, 1_000_000)
    assert simulation.current_ride(5, 1_000_001) in [(number, pytest.approx(elapsed + 1)), (number + 1, pytest.approx(0, abs=1))]
    assert simulation.current_ride(5, 1_000_000 + simulation.MAX_RIDE_MINUTES * 60)[0] > number


def test_simulated_position():
    start, stations = (36.8, 10.18), [(36.8, 10.18), (36.82, 10.2), (36.83, 10.17)]
    path = simulation.route(7, start, stations)
    assert path == simulation.route(7, start, stations)  # the same for every administrator
    assert path[0] == path[-1] == start and simulation.position(path, 0) == start
    # 5 seconds later the bike is as far as its speed allows, even days after the start.
    for elapsed in (0, 600, 500_000):
        step = simulation._km(simulation.position(path, elapsed), simulation.position(path, elapsed + 5))
        assert step <= simulation.SPEED_KMH * simulation.SPEEDUP * 5 / 3600 * 1.01
    assert simulation.position(simulation.route(7, start, [start]), 600) != start  # a one-station network works


# --- QR labels and access -------------------------------------------------------------------------------------

def test_qr_labels(admin_client, settings, a, b):
    settings.PUBLIC_URL = "https://bikes.example/"
    page = admin_client.get(reverse("fleet:bike_labels"), {"station": a.pk})
    assert [bike.code for bike in page.context["bikes"]] == ["A-0"] and page.content.count(b"<figure") == 1
    bike = a.bikes.get()
    page = admin_client.get(reverse("fleet:bike_edit", args=[bike.pk]))
    assert page.context["scan_url"] == f"https://bikes.example/rentals/bikes/{bike.pk}/scan/"
    assert "<svg" in page.context["qr"]


@pytest.mark.parametrize("name", ["live_map", "live_data", "transfers", "bike_labels"])
def test_pages_are_for_administrators(client, name):
    url = reverse(f"fleet:{name}")
    assert client.get(url).status_code == 302
    client.force_login(make_user("customer"))
    assert client.get(url).status_code == 403
