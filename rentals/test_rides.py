"""Starting and returning a ride, automatic bike and rental statuses, ride history (US-21 → US-23)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from fleet.models import Bike, Station

from . import services
from .models import Payment, Rental, Reservation

pytestmark = pytest.mark.django_db
PASSWORD = "x-Strong-pass-1"


@pytest.fixture
def station():
    return Station.objects.create(name="Central", latitude=Decimal("36.8"), longitude=Decimal("10.18"), capacity=20)


@pytest.fixture
def other_station():
    return Station.objects.create(name="Lac", latitude=Decimal("36.83"), longitude=Decimal("10.23"), capacity=10)


@pytest.fixture
def bike(station):
    return Bike.objects.create(code="SB-0001", station=station)  # 2.00 / hour


@pytest.fixture
def user():
    return User.objects.create_user(username="amira", email="amira@example.com", password=PASSWORD)


def make_user(name):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password=PASSWORD)


def confirmed(user, bike, begins_in=timedelta(minutes=-5), length=timedelta(hours=1), price="2.00"):
    """A paid (confirmed) reservation whose slot begins ``begins_in`` from now."""
    start = timezone.now() + begins_in
    reservation = Reservation.objects.create(
        user=user, bike=bike, station=bike.station, start_at=start, end_at=start + length,
        estimated_price=Decimal(price), status=Reservation.Status.ACTIVE)
    Payment.objects.create(reservation=reservation, amount=reservation.estimated_price,
                           status=Payment.Status.PAID, paid_at=timezone.now(), transaction_reference="SBX-TEST")
    return reservation


def ride(user, bike, started=None, **kwargs):
    """Put ``user`` on ``bike`` straight away (a ride without a reservation, like the demo data)."""
    started = started or timezone.now() - timedelta(minutes=30)
    start_station = bike.station
    bike.status, bike.station = Bike.Status.IN_USE, None
    bike.save()
    return Rental.objects.create(user=user, bike=bike, start_station=start_station, started_at=started, **kwargs)


# --- Starting a ride (US-21) and the automatic statuses (US-22) ---------------------------------------

def test_starting_a_ride_updates_every_status(user, bike, station):
    reservation = confirmed(user, bike)

    rental = services.start_rental(user, reservation.pk)

    assert rental.status == Rental.Status.ACTIVE and rental.start_station == station
    assert rental.reservation == reservation and rental.ended_at is None
    bike.refresh_from_db(), reservation.refresh_from_db()
    assert bike.status == Bike.Status.IN_USE and bike.station is None  # off its station while it is ridden
    assert reservation.status == Reservation.Status.CONVERTED
    assert services.active_rental(user) == rental


def test_a_bike_in_use_is_not_offered_to_anyone(user, bike, station):
    services.start_rental(user, confirmed(user, bike).pk)
    start = timezone.now() + timedelta(days=1)
    assert bike not in services.available_bikes(start, start + timedelta(hours=1))
    assert bike not in services.available_now()


@pytest.mark.parametrize("minutes_before, allowed", [(14, True), (16, False)])
def test_a_ride_can_start_fifteen_minutes_before_the_slot(user, bike, minutes_before, allowed):
    reservation = confirmed(user, bike, begins_in=timedelta(minutes=minutes_before))
    assert reservation.can_start_ride is allowed
    if allowed:
        services.start_rental(user, reservation.pk)
    else:
        with pytest.raises(services.BookingError, match="opens at"):
            services.start_rental(user, reservation.pk)
        assert not Rental.objects.exists()


def test_cannot_start_an_unpaid_reservation(user, bike):
    reservation = confirmed(user, bike)
    reservation.status = Reservation.Status.PENDING
    reservation.expires_at = timezone.now() + timedelta(minutes=10)
    reservation.save()
    with pytest.raises(services.BookingError, match="Pay"):
        services.start_rental(user, reservation.pk)


def test_cannot_start_the_same_ride_twice(user, bike):
    reservation = confirmed(user, bike)
    services.start_rental(user, reservation.pk)
    with pytest.raises(services.BookingError, match="already been started"):
        services.start_rental(user, reservation.pk)
    assert Rental.objects.count() == 1


def test_cannot_start_after_the_slot_is_over(user, bike):
    reservation = confirmed(user, bike, begins_in=timedelta(hours=-3), length=timedelta(hours=1))
    with pytest.raises(services.BookingError, match="over"):
        services.start_rental(user, reservation.pk)


def test_cannot_start_while_another_ride_is_in_progress(user, bike, station):
    ride(user, Bike.objects.create(code="SB-0002", station=station))
    with pytest.raises(services.BookingError, match="ride in progress"):
        services.start_rental(user, confirmed(user, bike).pk)
    bike.refresh_from_db()
    assert bike.status == Bike.Status.AVAILABLE and bike.station == station


@pytest.mark.parametrize("problem", ["maintenance", "elsewhere"])
def test_cannot_start_when_the_bike_is_not_at_the_station(user, bike, other_station, problem):
    reservation = confirmed(user, bike)
    if problem == "maintenance":
        bike.status = Bike.Status.MAINTENANCE
    else:
        bike.station = other_station
    bike.save()
    with pytest.raises(services.BookingError, match="right now"):
        services.start_rental(user, reservation.pk)
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.ACTIVE and not Rental.objects.exists()


def test_cannot_start_someone_elses_reservation(user, bike):
    reservation = confirmed(make_user("other"), bike)
    with pytest.raises(services.BookingError):
        services.start_rental(user, reservation.pk)


def test_missed_reservations_expire_and_used_ones_do_not(user, bike, station):
    missed = confirmed(user, bike, begins_in=timedelta(hours=-3), length=timedelta(hours=1))
    other_bike = Bike.objects.create(code="SB-0002", station=station)
    used = confirmed(make_user("rider"), other_bike, begins_in=timedelta(hours=-3), length=timedelta(hours=1))
    used.status = Reservation.Status.CONVERTED
    used.save()
    future = confirmed(make_user("later"), Bike.objects.create(code="SB-0003", station=station),
                       begins_in=timedelta(hours=2))

    assert services.expire_missed_reservations() == 1

    for reservation in (missed, used, future):
        reservation.refresh_from_db()
    assert missed.status == Reservation.Status.EXPIRED
    assert used.status == Reservation.Status.CONVERTED and future.status == Reservation.Status.ACTIVE
    assert missed.payment.status == Payment.Status.PAID  # a no-show keeps what was paid


def test_refresh_statuses_releases_unpaid_holds_and_missed_slots(user, bike):
    confirmed(user, bike, begins_in=timedelta(hours=-3))
    assert services.refresh_statuses() == {"unpaid": 0, "missed": 1}


# --- Returning the bike (US-21, US-22) ------------------------------------------------------------------

def test_returning_on_time_docks_the_bike_and_costs_the_booked_price(user, bike, station, other_station):
    reservation = confirmed(user, bike, begins_in=timedelta(minutes=-30), length=timedelta(hours=1))
    rental = services.start_rental(user, reservation.pk)

    done = services.return_rental(user, rental.pk, other_station.pk)

    assert done.status == Rental.Status.COMPLETED and done.ended_at is not None
    assert done.end_station == other_station and done.total_price == Decimal("2.00")
    bike.refresh_from_db()
    assert bike.status == Bike.Status.AVAILABLE and bike.station == other_station  # available where it was left
    assert not Payment.objects.filter(rental=rental).exists()  # nothing to pay on top of the booking
    assert services.active_rental(user) is None
    assert bike in services.available_now(station=other_station) and bike not in services.available_now(station=station)


def test_extra_time_is_charged_on_top_of_the_booking(user, bike, station):
    reservation = confirmed(user, bike, begins_in=timedelta(minutes=-5))
    started = timezone.now()
    rental = services.start_rental(user, reservation.pk, now=started)

    done = services.return_rental(user, rental.pk, station.pk, now=started + timedelta(hours=3))  # 3 h x 2.00 = 6.00

    assert done.total_price == Decimal("6.00")
    extra = Payment.objects.get(rental=rental)
    assert extra.amount == Decimal("4.00") and extra.status == Payment.Status.PAID
    assert extra.paid_at is not None and extra.transaction_reference.startswith("SBX-")
    assert reservation.payment.amount == Decimal("2.00")  # the booking payment is untouched


def test_returning_early_does_not_refund_the_booking(user, bike, station):
    reservation = confirmed(user, bike, begins_in=timedelta(minutes=-5), length=timedelta(hours=4), price="8.00")
    rental = services.start_rental(user, reservation.pk)
    done = services.return_rental(user, rental.pk, station.pk, now=timezone.now() + timedelta(minutes=10))
    assert done.total_price == Decimal("8.00")
    reservation.payment.refresh_from_db()
    assert reservation.payment.status == Payment.Status.PAID


def test_a_ride_without_a_reservation_is_charged_in_full(user, bike, station):
    started = timezone.now() - timedelta(hours=2)
    rental = ride(user, bike, started=started)
    Payment.objects.create(rental=rental, amount=Decimal("0"), status=Payment.Status.PENDING)  # as in the demo data

    done = services.return_rental(user, rental.pk, station.pk, now=started + timedelta(hours=2))

    assert done.total_price == Decimal("4.00")
    payment = Payment.objects.get(rental=rental)
    assert payment.amount == Decimal("4.00") and payment.status == Payment.Status.PAID


def test_a_free_ride_leaves_no_pending_payment_behind(user, bike, station):
    rental = ride(user, bike, started=timezone.now())
    Payment.objects.create(rental=rental, amount=Decimal("0"), status=Payment.Status.PENDING)
    done = services.return_rental(user, rental.pk, station.pk, now=rental.started_at)
    assert done.total_price == Decimal("0.00") and not Payment.objects.exists()


def test_cannot_return_to_a_full_or_closed_station(user, bike, station, other_station):
    rental = ride(user, bike)
    for n in range(other_station.capacity):
        Bike.objects.create(code=f"SB-1{n:03d}", station=other_station)
    with pytest.raises(services.BookingError, match="no free dock"):
        services.return_rental(user, rental.pk, other_station.pk)
    station.is_active = False
    station.save()
    with pytest.raises(services.BookingError, match="open station"):
        services.return_rental(user, rental.pk, station.pk)
    rental.refresh_from_db(), bike.refresh_from_db()
    assert rental.status == Rental.Status.ACTIVE and bike.status == Bike.Status.IN_USE and bike.station is None


def test_stations_with_free_docks_lists_only_open_stations_with_room(station, other_station):
    for n in range(other_station.capacity):
        Bike.objects.create(code=f"SB-2{n:03d}", station=other_station)
    Bike.objects.create(code="SB-3000", station=station)
    closed = Station.objects.create(name="Closed", latitude=0, longitude=0, capacity=5, is_active=False)
    free = list(services.stations_with_free_docks())
    assert free == [station] and free[0].free_docks == station.capacity - 1 and closed not in free


def test_cannot_return_a_finished_or_someone_elses_ride(user, bike, station):
    rental = ride(user, bike)
    with pytest.raises(services.BookingError):
        services.return_rental(make_user("other"), rental.pk, station.pk)
    services.return_rental(user, rental.pk, station.pk)
    with pytest.raises(services.BookingError, match="already finished"):
        services.return_rental(user, rental.pk, station.pk)


def test_the_whole_lifecycle_keeps_one_consistent_state(user, bike, station, other_station):
    """book → pay → start → return, then the same bike can be booked again from where it was left."""
    start = timezone.now() + timedelta(minutes=20)
    reservation = services.reserve(user, bike, start, start + timedelta(hours=1))
    assert reservation.status == Reservation.Status.PENDING
    services.pay_reservation(reservation.pk, "4242 4242 4242 4242")
    Reservation.objects.filter(pk=reservation.pk).update(start_at=timezone.now(), end_at=timezone.now() + timedelta(hours=1))
    rental = services.start_rental(user, reservation.pk)
    services.return_rental(user, rental.pk, other_station.pk)

    later = timezone.now() + timedelta(days=1)
    assert list(services.available_bikes(later, later + timedelta(hours=1), station=other_station)) == [bike]
    assert not list(services.available_bikes(later, later + timedelta(hours=1), station=station))


# --- Pages ---------------------------------------------------------------------------------------------

def test_ride_pages_require_login(client, user, bike):
    reservation = confirmed(user, bike)
    for url in (reverse("rentals:rental_list"), reverse("rentals:rental_return", args=[1]),
                reverse("rentals:rental_detail", args=[1])):
        response = client.get(url)
        assert response.status_code == 302 and response.url.startswith(reverse("accounts:login"))
    response = client.post(reverse("rentals:rental_start", args=[reservation.pk]))
    assert response.status_code == 302 and response.url.startswith(reverse("accounts:login"))


def test_start_button_appears_when_the_ride_is_ready_and_starts_it(client, user, bike):
    reservation = confirmed(user, bike)
    client.force_login(user)
    page = client.get(reverse("rentals:reservation_list"))
    assert reverse("rentals:rental_start", args=[reservation.pk]) in page.content.decode()
    assert list(client.get(reverse("rentals:rental_list")).context["ready"]) == [reservation]

    response = client.post(reverse("rentals:rental_start", args=[reservation.pk]))

    assert response.status_code == 302 and response.url == reverse("rentals:rental_list")
    rental = Rental.objects.get()
    after = client.get(response.url)
    assert after.context["current"] == rental and "Ride in progress" in after.content.decode()
    assert reverse("rentals:rental_return", args=[rental.pk]) in after.content.decode()
    assert "View ride" in client.get(reverse("rentals:reservation_list") + "?tab=past").content.decode()


def test_start_is_post_only_and_refusals_are_shown(client, user, bike):
    reservation = confirmed(user, bike, begins_in=timedelta(hours=2))  # too early
    client.force_login(user)
    assert client.get(reverse("rentals:rental_start", args=[reservation.pk])).status_code == 405
    response = client.post(reverse("rentals:rental_start", args=[reservation.pk]), follow=True)
    assert "opens at" in response.content.decode() and not Rental.objects.exists()


def test_cannot_start_someone_elses_reservation_from_the_page(client, user, bike):
    reservation = confirmed(make_user("other"), bike)
    client.force_login(user)
    assert client.post(reverse("rentals:rental_start", args=[reservation.pk])).status_code == 404
    assert not Rental.objects.exists()


def test_customer_returns_the_bike_from_the_page(client, user, bike, station, other_station):
    reservation = confirmed(user, bike)
    rental = services.start_rental(user, reservation.pk)
    client.force_login(user)
    url = reverse("rentals:rental_return", args=[rental.pk])

    page = client.get(url)
    assert page.status_code == 200
    assert {s.pk for s in page.context["form"].fields["station"].queryset} == {station.pk, other_station.pk}
    assert page.context["form"].initial["station"] == station.pk

    response = client.post(url, {"station": other_station.pk})
    assert response.status_code == 302 and response.url == reverse("rentals:rental_detail", args=[rental.pk])
    rental.refresh_from_db(), bike.refresh_from_db()
    assert rental.status == Rental.Status.COMPLETED and bike.station == other_station
    receipt = client.get(response.url).content.decode()
    assert "Lac" in receipt and "SBX-TEST" in receipt and "2.00" in receipt


def test_return_page_rejects_a_missing_station_and_a_finished_ride(client, user, bike, station):
    rental = ride(user, bike)
    client.force_login(user)
    url = reverse("rentals:rental_return", args=[rental.pk])
    assert client.post(url, {}).status_code == 200  # form error, ride untouched
    assert client.post(url, {"station": 999999}).status_code == 200
    rental.refresh_from_db()
    assert rental.status == Rental.Status.ACTIVE
    client.post(url, {"station": station.pk})
    assert client.get(url).status_code == 302  # already finished: goes to the receipt


def test_other_customers_cannot_open_or_return_my_ride(client, user, bike, station):
    rental = ride(user, bike)
    client.force_login(make_user("other"))
    assert client.get(reverse("rentals:rental_detail", args=[rental.pk])).status_code == 404
    assert client.get(reverse("rentals:rental_return", args=[rental.pk])).status_code == 404
    assert client.post(reverse("rentals:rental_return", args=[rental.pk]), {"station": station.pk}).status_code == 404
    rental.refresh_from_db()
    assert rental.status == Rental.Status.ACTIVE


def completed_ride(user, bike, days_ago, minutes=60, price="2.00"):
    start = timezone.now() - timedelta(days=days_ago)
    return Rental.objects.create(user=user, bike=bike, start_station=bike.station, end_station=bike.station,
                                 status=Rental.Status.COMPLETED, started_at=start,
                                 ended_at=start + timedelta(minutes=minutes), total_price=Decimal(price))


def test_history_lists_my_past_rentals_newest_first_with_totals(client, user, bike):
    old = completed_ride(user, bike, days_ago=5, minutes=30, price="1.00")
    recent = completed_ride(user, bike, days_ago=1, minutes=90, price="3.00")
    completed_ride(make_user("other"), bike, days_ago=2)  # not mine
    client.force_login(user)

    page = client.get(reverse("rentals:rental_list"))

    assert list(page.context["page"]) == [recent, old]
    assert page.context["totals"]["rides"] == 2 and page.context["totals"]["spent"] == Decimal("4.00")
    assert page.context["totals"]["time"] == timedelta(hours=2)
    html = page.content.decode()
    assert "4.00 TND" in html and "2 h" in html and reverse("rentals:rental_detail", args=[recent.pk]) in html


def test_history_is_paginated(client, user, bike):
    for n in range(13):
        completed_ride(user, bike, days_ago=n + 1)
    client.force_login(user)
    first = client.get(reverse("rentals:rental_list"))
    second = client.get(reverse("rentals:rental_list"), {"page": 2})
    assert len(first.context["page"]) == 10 and len(second.context["page"]) == 3
    assert "Older" in first.content.decode() and "Newer" in second.content.decode()


def test_history_is_empty_for_a_new_customer(client, user):
    client.force_login(user)
    page = client.get(reverse("rentals:rental_list"))
    assert page.status_code == 200 and "No rides yet" in page.content.decode()
    assert page.context["current"] is None


def test_receipt_shows_the_booking_and_the_extra_time(client, user, bike, station):
    reservation = confirmed(user, bike)
    started = timezone.now()
    rental = services.start_rental(user, reservation.pk, now=started)
    services.return_rental(user, rental.pk, station.pk, now=started + timedelta(hours=2))  # 4.00 total, 2.00 extra
    client.force_login(user)

    page = client.get(reverse("rentals:rental_detail", args=[rental.pk]))

    assert page.context["booked_price"] == Decimal("2.00") and page.context["extra_price"] == Decimal("2.00")
    assert len(page.context["payments"]) == 2
    assert "Extra time" in page.content.decode() and "4.00 TND" in page.content.decode()


def test_navbar_links_to_my_rentals(client, user):
    client.force_login(user)
    assert reverse("rentals:rental_list") in client.get(reverse("home")).content.decode()
