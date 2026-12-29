"""Database rules for stations and bikes (US-07), fleet management (US-12, US-13) and station pages (US-14)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from accounts.models import User

from .models import Bike, Station

pytestmark = pytest.mark.django_db
PASSWORD = "x-Strong-pass-1"


@pytest.fixture
def station():
    return Station.objects.create(name="Central", latitude=Decimal("36.8065"), longitude=Decimal("10.1815"),
                                  capacity=20)


def test_station_lists_its_bikes(station):
    Bike.objects.create(code="SB-0001", station=station)
    Bike.objects.create(code="SB-0002", station=station, status=Bike.Status.MAINTENANCE)
    assert station.bikes.count() == 2
    assert station.bikes.filter(status=Bike.Status.AVAILABLE).count() == 1


def test_deleting_station_keeps_bikes(station):
    bike = Bike.objects.create(code="SB-0001", station=station)
    station.delete()
    bike.refresh_from_db()
    assert bike.station is None


def test_bike_code_is_unique(station):
    Bike.objects.create(code="SB-0001")
    with pytest.raises(IntegrityError):
        Bike.objects.create(code="SB-0001")


def test_classic_bike_cannot_have_battery():
    with pytest.raises(IntegrityError):
        Bike.objects.create(code="SB-0001", bike_type=Bike.BikeType.CLASSIC, battery_level=80)


def test_battery_level_is_a_percentage():
    Bike.objects.create(code="SB-0001", bike_type=Bike.BikeType.ELECTRIC, battery_level=100)
    with pytest.raises(IntegrityError):
        Bike.objects.create(code="SB-0002", bike_type=Bike.BikeType.ELECTRIC, battery_level=101)


def test_station_needs_at_least_one_dock():
    with pytest.raises(IntegrityError):
        Station.objects.create(name="Empty", latitude=0, longitude=0, capacity=0)


# --- Pages: administrators (US-12, US-13) -----------------------------------------------------------

@pytest.fixture
def admin_client(client):
    client.force_login(User.objects.create_user("boss", "boss@example.com", PASSWORD, role=User.Role.ADMIN))
    return client


MANAGE_PAGES = ["fleet:manage", "fleet:station_create", "fleet:bike_list", "fleet:bike_create"]


@pytest.mark.parametrize("name", MANAGE_PAGES)
def test_management_pages_are_for_administrators_only(client, name):
    url = reverse(name)
    assert client.get(url).status_code == 302  # visitor -> login
    client.force_login(User.objects.create_user("rider", "rider@example.com", PASSWORD))
    response = client.get(url)
    assert response.status_code == 403 and b"for administrators" in response.content


@pytest.mark.parametrize("name", MANAGE_PAGES)
def test_management_pages_open_for_administrators(admin_client, station, name):
    Bike.objects.create(code="SB-0001", station=station)
    assert admin_client.get(reverse(name)).status_code == 200


def test_admin_creates_updates_and_deletes_a_station(admin_client):
    data = {"name": "Lac 1", "address": "Rue du Lac", "latitude": "36.832500", "longitude": "10.233000",
            "capacity": 12, "is_active": "on"}
    assert admin_client.post(reverse("fleet:station_create"), data).status_code == 302
    station = Station.objects.get(name="Lac 1")

    admin_client.post(reverse("fleet:station_edit", args=[station.pk]), {**data, "capacity": 15, "is_active": ""})
    station.refresh_from_db()
    assert station.capacity == 15 and not station.is_active

    admin_client.post(reverse("fleet:station_delete", args=[station.pk]))
    assert not Station.objects.filter(pk=station.pk).exists()


def test_station_capacity_cannot_drop_below_docked_bikes(admin_client, station):
    for n in range(3):
        Bike.objects.create(code=f"SB-000{n}", station=station)
    response = admin_client.post(reverse("fleet:station_edit", args=[station.pk]), {
        "name": station.name, "latitude": "36.8", "longitude": "10.18", "capacity": 2, "is_active": "on"})
    assert response.status_code == 200 and "capacity" in response.context["form"].errors


def test_station_with_reservations_is_kept(admin_client, station):
    from rentals.models import Reservation

    bike = Bike.objects.create(code="SB-0001", station=station)
    start = timezone.now() + timedelta(days=1)
    Reservation.objects.create(user=User.objects.create_user("r", "r@example.com", PASSWORD), bike=bike,
                               station=station, start_at=start, end_at=start + timedelta(hours=1), estimated_price=2)
    response = admin_client.post(reverse("fleet:station_delete", args=[station.pk]), follow=True)
    assert Station.objects.filter(pk=station.pk).exists()
    assert "be deleted" in response.content.decode()


def test_admin_adds_edits_and_deletes_a_bike(admin_client, station):
    data = {"code": "sb-0100", "bike_type": "ELECTRIC", "status": "AVAILABLE", "station": station.pk,
            "battery_level": 90, "hourly_rate": "3.00"}
    assert admin_client.post(reverse("fleet:bike_create"), data).status_code == 302
    bike = Bike.objects.get(code="SB-0100")  # code normalised to upper case
    admin_client.post(reverse("fleet:bike_edit", args=[bike.pk]), {**data, "code": "SB-0100", "battery_level": 40})
    bike.refresh_from_db()
    assert bike.battery_level == 40
    admin_client.post(reverse("fleet:bike_delete", args=[bike.pk]))
    assert not Bike.objects.filter(pk=bike.pk).exists()


@pytest.mark.parametrize("changes, field", [
    ({"bike_type": "CLASSIC", "battery_level": 50}, "battery_level"),
    ({"bike_type": "ELECTRIC", "battery_level": ""}, "battery_level"),
    ({"status": "AVAILABLE", "station": ""}, "station"),
    ({"status": "IN_USE"}, "station"),
])
def test_bike_form_enforces_fleet_rules(admin_client, station, changes, field):
    data = {"code": "SB-0200", "bike_type": "CLASSIC", "status": "AVAILABLE", "station": station.pk,
            "battery_level": "", "hourly_rate": "1.50", **changes}
    response = admin_client.post(reverse("fleet:bike_create"), data)
    assert response.status_code == 200 and field in response.context["form"].errors


def test_bike_cannot_be_docked_at_a_full_station(admin_client):
    tiny = Station.objects.create(name="Tiny", latitude=0, longitude=0, capacity=1)
    Bike.objects.create(code="SB-0001", station=tiny)
    response = admin_client.post(reverse("fleet:bike_create"), {
        "code": "SB-0002", "bike_type": "CLASSIC", "status": "AVAILABLE", "station": tiny.pk, "hourly_rate": "1.5"})
    assert "station" in response.context["form"].errors


def test_quick_status_change_from_the_bike_list(admin_client, station):
    bike = Bike.objects.create(code="SB-0001", station=station)
    next_url = reverse("fleet:bike_list") + "?status=AVAILABLE"
    response = admin_client.post(reverse("fleet:bike_status", args=[bike.pk]),
                                 {"status": "MAINTENANCE", "next": next_url})
    bike.refresh_from_db()
    assert bike.status == Bike.Status.MAINTENANCE and response.url == next_url
    # A bike that isn't docked can't be made available.
    loose = Bike.objects.create(code="SB-0002", status=Bike.Status.MAINTENANCE)
    admin_client.post(reverse("fleet:bike_status", args=[loose.pk]), {"status": "AVAILABLE"})
    loose.refresh_from_db()
    assert loose.status == Bike.Status.MAINTENANCE


def test_bike_list_filters(admin_client, station):
    Bike.objects.create(code="SB-0001", station=station)
    Bike.objects.create(code="SB-0002", station=station, status=Bike.Status.MAINTENANCE)
    response = admin_client.get(reverse("fleet:bike_list"), {"status": "MAINTENANCE"})
    assert [b.code for b in response.context["bikes"]] == ["SB-0002"]


# --- Pages: customers (US-14) --------------------------------------------------------------------------

def test_customers_see_open_stations_with_live_availability(client, station):
    Bike.objects.create(code="SB-0001", station=station)
    Bike.objects.create(code="SB-0002", station=station, bike_type=Bike.BikeType.ELECTRIC, battery_level=70)
    Bike.objects.create(code="SB-0003", station=station, status=Bike.Status.MAINTENANCE)
    closed = Station.objects.create(name="Closed", latitude=0, longitude=0, capacity=5, is_active=False)

    response = client.get(reverse("fleet:station_list"))
    listed = {s.name: s for s in response.context["stations"]}
    assert set(listed) == {"Central"}
    assert (listed["Central"].available_classic, listed["Central"].available_electric) == (1, 1)
    assert response.context["map_points"][0]["available"] == 2

    detail = client.get(reverse("fleet:station_detail", args=[station.pk]))
    assert {b.code for b in detail.context["available_bikes"]} == {"SB-0001", "SB-0002"}
    assert detail.context["free_docks"] == 17
    assert client.get(reverse("fleet:station_detail", args=[closed.pk])).status_code == 404


def test_seed_fleet_creates_the_network_once():
    call_command("seed_fleet")
    stations, bikes = Station.objects.count(), Bike.objects.count()
    assert stations == 12 and bikes > 100
    call_command("seed_fleet")
    assert (Station.objects.count(), Bike.objects.count()) == (stations, bikes)
    for station in Station.objects.all():
        assert station.bikes.count() <= station.capacity


def test_seed_demo_loads_every_kind_of_data_once():
    from intelligence.models import DemandPrediction
    from rentals.models import Payment, Rental, Reservation

    call_command("seed_demo")
    customer = User.objects.get(username="demo_customer")
    assert customer.check_password("SmartBike-Rider-2026")
    assert User.objects.get(username="demo_admin").is_staff
    statuses = set(Reservation.objects.filter(user=customer).values_list("status", flat=True))
    assert {"ACTIVE", "CANCELLED", "CONVERTED"} <= statuses
    assert Rental.objects.filter(status=Rental.Status.ACTIVE).count() == 6  # several bikes on the live map
    assert Payment.objects.filter(status=Payment.Status.PAID).count() >= 10
    assert DemandPrediction.objects.count() == 24

    counts = (Reservation.objects.count(), Rental.objects.count())
    call_command("seed_demo")  # second run changes nothing
    assert (Reservation.objects.count(), Rental.objects.count()) == counts


def test_station_map_tiles_follow_the_openstreetmap_usage_policy():
    """Tiles need a Referer (the site's own policy is same-origin, which sends none) and a single tile host."""
    from django.contrib.staticfiles import finders

    script = open(finders.find("js/stations-map.js"), encoding="utf-8").read()
    assert "https://tile.openstreetmap.org/{z}/{x}/{y}.png" in script
    assert "{s}.tile.openstreetmap.org" not in script
    assert 'referrerPolicy: "strict-origin-when-cross-origin"' in script


def test_station_pages_load_the_map_script(client, station):
    for url in (reverse("fleet:station_list"), reverse("fleet:station_detail", args=[station.pk])):
        html = client.get(url).content.decode()
        assert "leaflet@1.9.4" in html and "js/stations-map.js" in html  # referrerPolicy needs Leaflet >= 1.9
