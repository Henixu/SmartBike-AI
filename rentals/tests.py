"""Database rules for reservations, rentals and payments (US-07), booking rules and pages (US-15 → US-17)."""
from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.utils import timezone

from accounts.models import User
from fleet.models import Bike, Station

from .models import Payment, Rental, Reservation

pytestmark = pytest.mark.django_db


@pytest.fixture
def station():
    return Station.objects.create(name="Central", latitude=Decimal("36.8"), longitude=Decimal("10.18"), capacity=20)


@pytest.fixture
def bike(station):
    return Bike.objects.create(code="SB-0001", station=station)


@pytest.fixture
def user():
    return User.objects.create_user(username="amira", email="amira@example.com", password="x-Strong-pass-1")


def make_user(name):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="x-Strong-pass-1")


def anchor():
    """Fixed reference time (midnight, two days from now) so slots don't drift between calls."""
    day = timezone.localdate() + timedelta(days=2)
    return timezone.make_aware(datetime.combine(day, time(0, 0)))


def book(user, bike, hours_from_now=1, hours=1):
    """Insert a confirmed reservation directly (bypasses the booking service). Hours count from anchor()."""
    start = anchor() + timedelta(hours=hours_from_now)
    return Reservation.objects.create(user=user, bike=bike, station=bike.station, start_at=start,
                                      end_at=start + timedelta(hours=hours), estimated_price=Decimal("2.00"))


def test_full_rental_flow(user, bike, station):
    reservation = book(user, bike, hours_from_now=1)
    rental = Rental.objects.create(user=user, bike=bike, start_station=station, reservation=reservation)
    rental.status = Rental.Status.COMPLETED
    rental.ended_at = rental.started_at + timedelta(minutes=45)
    rental.end_station = station
    rental.total_price = Decimal("1.50")
    rental.save()
    Payment.objects.create(rental=rental, amount=rental.total_price, status=Payment.Status.PAID,
                           paid_at=timezone.now())

    assert reservation.rental == rental
    assert rental.duration == timedelta(minutes=45)
    assert user.rentals.get().payment.amount == Decimal("1.50")


def test_bike_cannot_be_rented_twice_at_once(user, bike, station):
    Rental.objects.create(user=user, bike=bike, start_station=station)
    with pytest.raises(IntegrityError):
        Rental.objects.create(user=make_user("other"), bike=bike, start_station=station)


def test_user_rides_one_bike_at_a_time(user, bike, station):
    Rental.objects.create(user=user, bike=bike, start_station=station)
    other_bike = Bike.objects.create(code="SB-0002", station=station)
    with pytest.raises(IntegrityError):
        Rental.objects.create(user=user, bike=other_bike, start_station=station)


def test_bike_can_be_rented_again_after_previous_rental_ends(user, bike, station):
    first = Rental.objects.create(user=user, bike=bike, start_station=station)
    first.status, first.ended_at = Rental.Status.COMPLETED, timezone.now()
    first.save()
    Rental.objects.create(user=make_user("other"), bike=bike, start_station=station)
    assert bike.rentals.count() == 2


def test_completed_rental_needs_end_time(user, bike, station):
    with pytest.raises(IntegrityError):
        Rental.objects.create(user=user, bike=bike, start_station=station, status=Rental.Status.COMPLETED)


def test_rental_cannot_end_before_it_starts(user, bike, station):
    now = timezone.now()
    with pytest.raises(IntegrityError):
        Rental.objects.create(user=user, bike=bike, start_station=station, started_at=now,
                              ended_at=now - timedelta(minutes=1), status=Rental.Status.COMPLETED)


def test_database_refuses_overlapping_slots_for_a_bike(user, bike):
    book(user, bike, hours_from_now=2, hours=2)                       # 2h -> 4h
    with pytest.raises(IntegrityError):
        book(make_user("other"), bike, hours_from_now=3, hours=2)     # 3h -> 5h overlaps


def test_database_refuses_overlapping_slots_for_a_user(user, bike, station):
    book(user, bike, hours_from_now=2, hours=2)
    other_bike = Bike.objects.create(code="SB-0002", station=station)
    with pytest.raises(IntegrityError):
        book(user, other_bike, hours_from_now=3)


def test_back_to_back_and_cancelled_slots_are_allowed(user, bike):
    first = book(user, bike, hours_from_now=2, hours=1)               # 2h -> 3h
    book(make_user("other"), bike, hours_from_now=3, hours=1)         # 3h -> 4h touches, no overlap
    first.status = Reservation.Status.CANCELLED
    first.save()
    book(make_user("third"), bike, hours_from_now=2, hours=1)         # the cancelled slot is free again
    assert bike.reservations.filter(status=Reservation.Status.ACTIVE).count() == 2


def test_paid_payment_needs_paid_at(user, bike, station):
    rental = Rental.objects.create(user=user, bike=bike, start_station=station)
    with pytest.raises(IntegrityError):
        Payment.objects.create(rental=rental, amount=Decimal("2"), status=Payment.Status.PAID)


def test_history_protects_users_and_bikes(user, bike, station):
    Rental.objects.create(user=user, bike=bike, start_station=station)
    with pytest.raises(ProtectedError):
        user.delete()
    with pytest.raises(ProtectedError):
        bike.delete()


# --- Booking rules (services) -----------------------------------------------------------------------

from django.urls import reverse  # noqa: E402

from . import services  # noqa: E402


def slot(hours_from_now=2, hours=1):
    start = anchor() + timedelta(hours=hours_from_now)
    return start, start + timedelta(hours=hours)


def test_price_is_rate_times_booked_time():
    start = anchor()
    assert services.estimate_price(Decimal("2.00"), start, start + timedelta(minutes=90)) == Decimal("3.00")
    assert services.estimate_price(Decimal("1.50"), start, start + timedelta(minutes=30)) == Decimal("0.75")


def test_available_bikes_excludes_booked_out_of_service_and_closed(user, bike, station):
    electric = Bike.objects.create(code="SB-0002", station=station, bike_type=Bike.BikeType.ELECTRIC, battery_level=80)
    Bike.objects.create(code="SB-0003", station=station, status=Bike.Status.MAINTENANCE)
    closed = Station.objects.create(name="Closed", latitude=0, longitude=0, capacity=5, is_active=False)
    Bike.objects.create(code="SB-0004", station=closed)
    book(user, bike, hours_from_now=2, hours=2)

    start, end = slot(hours_from_now=3)
    assert list(services.available_bikes(start, end)) == [electric]
    later_start, later_end = slot(hours_from_now=4)  # after the booking ends: both free
    assert set(services.available_bikes(later_start, later_end)) == {bike, electric}
    assert list(services.available_bikes(later_start, later_end, bike_type="CLASSIC")) == [bike]


def test_reserve_creates_confirmed_booking_with_price(user, bike):
    start, end = slot(hours=2)
    reservation = services.reserve(user, bike, start, end)
    assert reservation.status == Reservation.Status.ACTIVE
    assert reservation.station == bike.station
    assert reservation.estimated_price == Decimal("4.00")  # 2 h x default 2.00


@pytest.mark.parametrize("problem", ["past", "too_far", "bike_taken", "user_busy", "maintenance"])
def test_reserve_refuses_invalid_bookings(user, bike, station, problem):
    start, end = slot()
    if problem == "past":
        start, end = timezone.now() - timedelta(hours=1), timezone.now()
    elif problem == "too_far":
        start = timezone.now() + timedelta(days=services.MAX_DAYS_AHEAD + 1)
        end = start + timedelta(hours=1)
    elif problem == "bike_taken":
        book(make_user("other"), bike, hours_from_now=2)
    elif problem == "user_busy":
        book(user, Bike.objects.create(code="SB-0009", station=station), hours_from_now=2)
    elif problem == "maintenance":
        bike.status = Bike.Status.MAINTENANCE
        bike.save()
    with pytest.raises(services.BookingError):
        services.reserve(user, bike, start, end)


def test_cancel_only_before_the_deadline(user, bike):
    soon = timezone.now() + timedelta(minutes=10)
    too_late = Reservation.objects.create(user=user, bike=bike, station=bike.station, start_at=soon,
                                          end_at=soon + timedelta(hours=1), estimated_price=Decimal("2"))
    with pytest.raises(services.BookingError):
        services.cancel(too_late)

    later = book(make_user("other"), bike, hours_from_now=5)
    services.cancel(later)
    later.refresh_from_db()
    assert later.status == Reservation.Status.CANCELLED and later.cancelled_at is not None
    with pytest.raises(services.BookingError):  # already cancelled
        services.cancel(later)


# --- Pages (US-15 → US-17) ----------------------------------------------------------------------------

def search_params(hours_from_now=2, duration=60, **extra):
    start = anchor() + timedelta(hours=hours_from_now)
    local = timezone.localtime(start)
    return {"date": local.date().isoformat(), "time": local.strftime("%H:%M"), "duration": duration, **extra}


def test_search_lists_free_bikes_with_price(client, user, bike, station):
    book(user, Bike.objects.create(code="SB-0002", station=station), hours_from_now=2)
    response = client.get(reverse("rentals:search"), search_params(station=station.pk))
    assert response.status_code == 200
    assert [b.code for b in response.context["results"]] == ["SB-0001"]
    assert response.context["results"][0].estimated_price == Decimal("2.00")
    assert "SB-0002" not in response.content.decode()


def test_search_rejects_a_time_in_the_past(client):
    yesterday = timezone.localdate() - timedelta(days=1)
    response = client.get(reverse("rentals:search"), {"date": yesterday.isoformat(), "time": "10:00", "duration": 60})
    assert response.context["results"] is None and response.context["form"].errors


def test_search_from_station_page_uses_next_free_slot(client, bike, station):
    response = client.get(reverse("rentals:search"), {"station": station.pk})
    assert response.context["results"] is not None


def test_booking_requires_login(client, bike):
    url = reverse("rentals:reserve", args=[bike.pk])
    response = client.get(url, search_params())
    assert response.status_code == 302 and response.url.startswith(reverse("accounts:login"))


def test_customer_books_and_sees_the_reservation(client, user, bike):
    client.force_login(user)
    url = reverse("rentals:reserve", args=[bike.pk])
    confirm = client.get(url, search_params(duration=120))
    assert confirm.status_code == 200 and confirm.context["price"] == Decimal("4.00")

    response = client.post(url, search_params(duration=120))
    reservation = Reservation.objects.get()
    assert response.status_code == 302 and response.url.endswith(f"?new={reservation.pk}")
    page = client.get(response.url)
    assert list(page.context["upcoming"]) == [reservation]
    assert "Booked!" in page.content.decode()


def test_double_booking_from_the_page_shows_a_message(client, user, bike):
    book(make_user("other"), bike, hours_from_now=2)
    client.force_login(user)
    response = client.post(reverse("rentals:reserve", args=[bike.pk]), search_params(), follow=True)
    assert Reservation.objects.filter(user=user).count() == 0
    assert "isn't free" in response.content.decode() or "just been booked" in response.content.decode()


def test_customer_cancels_own_reservation(client, user, bike):
    reservation = book(user, bike, hours_from_now=5)
    client.force_login(user)
    url = reverse("rentals:reservation_cancel", args=[reservation.pk])
    assert client.get(url).status_code == 200
    client.post(url)
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.CANCELLED
    page = client.get(reverse("rentals:reservation_list") + "?tab=past")
    assert reservation in page.context["past"]


def test_cannot_see_or_cancel_someone_elses_reservation(client, user, bike):
    reservation = book(make_user("other"), bike, hours_from_now=5)
    client.force_login(user)
    url = reverse("rentals:reservation_cancel", args=[reservation.pk])
    assert client.get(url).status_code == 404
    assert client.post(url).status_code == 404
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.ACTIVE


def test_search_everywhere_previews_a_few_bikes_per_station(client, station):
    for n in range(6):
        Bike.objects.create(code=f"SB-01{n}", station=station)
    for n in range(3):
        Bike.objects.create(code=f"SB-02{n}", station=station, bike_type=Bike.BikeType.ELECTRIC, battery_level=90)
    everywhere = client.get(reverse("rentals:search"), search_params()).context["groups"]
    assert len(everywhere) == 1 and everywhere[0]["total"] == 9 and everywhere[0]["hidden"] == 5
    assert [b.bike_type for b in everywhere[0]["bikes"]].count("ELECTRIC") == 2  # both types shown
    one_station = client.get(reverse("rentals:search"), search_params(station=station.pk)).context["groups"]
    assert len(one_station[0]["bikes"]) == 9 and one_station[0]["hidden"] == 0
