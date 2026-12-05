"""Database rules for reservations, rentals and payments (US-07), booking rules and pages (US-15 → US-17),
sandbox payments and payment statuses (US-18, US-19) and the admin payment records (US-20)."""
from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from fleet.models import Bike, Station

from .models import Payment, Rental, Reservation
from .payments import normalize_card_number, process_card_payment
from .services import cancel_reservation, expire_unpaid_reservations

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


def test_reserve_holds_the_bike_until_it_is_paid(user, bike):
    start, end = slot(hours=2)
    reservation = services.reserve(user, bike, start, end)
    assert reservation.status == Reservation.Status.PENDING  # confirmed only after payment (US-19)
    assert reservation.station == bike.station
    assert reservation.estimated_price == Decimal("4.00")  # 2 h x default 2.00
    assert timedelta(minutes=14) < reservation.expires_at - timezone.now() <= services.PAYMENT_HOLD
    assert bike not in services.available_bikes(start, end)  # nobody else can take it meanwhile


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
    assert response.status_code == 302 and response.url == reverse("rentals:pay_reservation", args=[reservation.pk])
    assert reservation.status == Reservation.Status.PENDING

    payment = client.post(response.url, {"card_number": "4242 4242 4242 4242"})
    assert payment.status_code == 302
    page = client.get(reverse("rentals:reservation_list"))
    assert list(page.context["upcoming"]) == [reservation]
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.ACTIVE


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


def test_unpaid_reservation_shows_in_the_list_with_a_pay_button(client, user, bike):
    reservation = hold(user, bike, hours_from_now=5)
    client.force_login(user)
    page = client.get(reverse("rentals:reservation_list"))
    assert list(page.context["upcoming"]) == [reservation]
    assert reverse("rentals:pay_reservation", args=[reservation.pk]) in page.content.decode()
    assert "Awaiting payment" in page.content.decode()


# --- Sandbox payment (US-18) and payment statuses (US-19) -------------------------------------------

def hold(user, bike, hours_from_now=2, hours=1):
    """A reservation awaiting payment, held for 15 minutes."""
    start, end = slot(hours_from_now=hours_from_now, hours=hours)
    return services.reserve(user, bike, start, end)


@pytest.fixture
def reservation(user, bike):
    return hold(user, bike, hours_from_now=5, hours=2)  # 2 h x 2.00 = 4.00


def lapse(reservation):
    """Make the 15 minute payment hold run out: the reservation was made 20 minutes ago."""
    now = timezone.now()
    Reservation.objects.filter(pk=reservation.pk).update(created_at=now - timedelta(minutes=20),
                                                         expires_at=now - timedelta(minutes=1))


def pay_url(reservation):
    return reverse("rentals:pay_reservation", args=[reservation.pk])


def test_sandbox_accepts_only_the_test_card():
    assert normalize_card_number("4242 4242 4242 4242") == "4242424242424242"
    assert process_card_payment("4242 4242 4242 4242").success is True
    assert process_card_payment("4111 1111 1111 1111").success is False


def test_payment_page_shows_the_amount_to_pay(client, user, reservation):
    client.force_login(user)
    page = client.get(pay_url(reservation))
    assert page.status_code == 200
    assert "4.00" in page.content.decode() and "4242" in page.content.decode()


def test_successful_card_confirms_the_reservation(client, user, reservation):
    client.force_login(user)
    response = client.post(pay_url(reservation), {"card_number": "4242 4242 4242 4242"})

    assert response.status_code == 302 and response.url == pay_url(reservation)
    reservation.refresh_from_db()
    payment = reservation.payment
    assert reservation.status == Reservation.Status.ACTIVE
    assert reservation.expires_at is None
    assert payment.status == Payment.Status.PAID
    assert payment.amount == reservation.estimated_price == Decimal("4.00")
    assert payment.paid_at is not None and payment.transaction_reference.startswith("SBX-")
    assert "confirmed" in client.get(pay_url(reservation)).content.decode()


def test_failed_card_keeps_the_reservation_unconfirmed_and_allows_a_retry(client, user, reservation):
    client.force_login(user)
    client.post(pay_url(reservation), {"card_number": "4111 1111 1111 1111"})

    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.PENDING
    assert reservation.payment.status == Payment.Status.FAILED and reservation.payment.paid_at is None
    assert "declined" in client.get(pay_url(reservation)).content.decode()

    client.post(pay_url(reservation), {"card_number": "4242 4242 4242 4242"})
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.ACTIVE
    assert reservation.payment.status == Payment.Status.PAID
    assert Payment.objects.filter(reservation=reservation).count() == 1  # the same payment record is reused


def test_malformed_card_number_is_rejected_without_a_payment(client, user, reservation):
    client.force_login(user)
    response = client.post(pay_url(reservation), {"card_number": "abc"})
    assert response.status_code == 200 and response.context["form"].errors
    assert not Payment.objects.exists()


def test_customer_cannot_pay_another_users_reservation(client, reservation):
    client.force_login(make_user("other-client"))
    assert client.get(pay_url(reservation)).status_code == 404
    assert client.post(pay_url(reservation), {"card_number": "4242 4242 4242 4242"}).status_code == 404
    assert not Payment.objects.exists()


def test_paying_twice_does_not_charge_twice(client, user, reservation):
    client.force_login(user)
    client.post(pay_url(reservation), {"card_number": "4242 4242 4242 4242"})
    response = client.post(pay_url(reservation), {"card_number": "4242 4242 4242 4242"})
    assert response.status_code == 302
    assert Payment.objects.filter(reservation=reservation).count() == 1


def test_payment_requires_login(client, reservation):
    response = client.get(pay_url(reservation))
    assert response.status_code == 302 and response.url.startswith(reverse("accounts:login"))


def test_expired_hold_cannot_be_paid(client, user, reservation):
    lapse(reservation)
    client.force_login(user)
    client.post(pay_url(reservation), {"card_number": "4242 4242 4242 4242"})
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.EXPIRED
    assert not Payment.objects.exists()


def test_service_refuses_to_pay_a_cancelled_reservation(reservation):
    services.cancel_reservation(reservation.pk)
    with pytest.raises(services.BookingError):
        services.pay_reservation(reservation.pk, "4242 4242 4242 4242")


def test_unpaid_reservation_expires_and_frees_the_bike(user, bike, reservation):
    Payment.objects.create(reservation=reservation, amount=reservation.estimated_price,
                           status=Payment.Status.PENDING)
    lapse(reservation)

    assert services.expire_unpaid_reservations() == 1

    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.EXPIRED
    assert reservation.payment.status == Payment.Status.FAILED
    start, end = slot(hours_from_now=5, hours=2)
    assert bike in services.available_bikes(start, end)
    services.reserve(make_user("next"), bike, start, end)  # the database accepts a new hold on the same slot


def test_a_lapsed_hold_does_not_block_a_new_booking_before_the_sweep_runs(user, bike, reservation):
    lapse(reservation)
    start, end = slot(hours_from_now=5, hours=2)
    assert bike in services.available_bikes(start, end)
    assert services.reserve(make_user("next"), bike, start, end).status == Reservation.Status.PENDING


def test_paid_reservations_are_never_expired(user, bike, reservation):
    services.pay_reservation(reservation.pk, "4242 4242 4242 4242")
    assert services.expire_unpaid_reservations(now=timezone.now() + timedelta(days=1)) == 0
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.ACTIVE


def test_database_refuses_overlapping_slots_while_one_is_awaiting_payment(user, bike, reservation):
    start, end = slot(hours_from_now=6, hours=1)
    with pytest.raises(IntegrityError):
        Reservation.objects.create(user=make_user("other"), bike=bike, station=bike.station, start_at=start,
                                   end_at=end, estimated_price=Decimal("2"), status=Reservation.Status.PENDING,
                                   expires_at=timezone.now() + timedelta(minutes=10))


def test_paid_reservation_cancelled_in_time_is_refunded(user, reservation):
    services.pay_reservation(reservation.pk, "4242 4242 4242 4242")

    cancelled, payment = services.cancel_reservation(reservation.pk)

    assert cancelled.status == Reservation.Status.CANCELLED and cancelled.cancelled_at is not None
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED


def test_paid_reservation_cancelled_too_late_is_not_refunded(user, reservation):
    services.pay_reservation(reservation.pk, "4242 4242 4242 4242")
    reservation.refresh_from_db()
    too_late = reservation.start_at - timedelta(minutes=29)

    cancelled, payment = services.cancel_reservation(reservation.pk, now=too_late)

    assert cancelled.status == Reservation.Status.CANCELLED
    payment.refresh_from_db()
    assert payment.status == Payment.Status.PAID


def test_customer_cancelling_a_paid_reservation_sees_the_refund(client, user, reservation):
    client.force_login(user)
    client.post(pay_url(reservation), {"card_number": "4242 4242 4242 4242"})
    url = reverse("rentals:reservation_cancel", args=[reservation.pk])
    assert "refunded" in client.get(url).content.decode()
    client.post(url)
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.CANCELLED
    assert reservation.payment.status == Payment.Status.REFUNDED


def test_customer_can_drop_an_unpaid_hold_at_any_time(client, user, bike):
    start = timezone.now() + timedelta(minutes=10)  # starts within the 30 minute cancellation window
    reservation = services.reserve(user, bike, start, start + timedelta(hours=1))
    client.force_login(user)
    client.post(reverse("rentals:reservation_cancel", args=[reservation.pk]))
    reservation.refresh_from_db()
    assert reservation.status == Reservation.Status.CANCELLED


# --- Payment records (US-20) --------------------------------------------------------------------------

def make_admin(name="payments-admin"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="x-Strong-pass-1",
                                    role=User.Role.ADMIN)


def test_payment_records_redirect_visitors_to_login(client):
    response = client.get(reverse("rentals:manage_payments"))
    assert response.status_code == 302 and response.url.startswith(reverse("accounts:login"))


def test_payment_records_forbid_customers(client, user):
    client.force_login(user)
    assert client.get(reverse("rentals:manage_payments")).status_code == 403


def test_admin_can_filter_payment_records_and_view_totals(client, user, bike, station, reservation):
    client.force_login(make_admin())
    paid = Payment.objects.create(reservation=reservation, amount=Decimal("8.50"), method=Payment.Method.CARD,
                                  status=Payment.Status.PAID, transaction_reference="SBX-PAID-001",
                                  paid_at=timezone.now())
    second_user = make_user("failed-customer")
    failed_reservation = hold(second_user, Bike.objects.create(code="SB-0002", station=station), hours_from_now=9)
    failed = Payment.objects.create(reservation=failed_reservation, amount=Decimal("3.00"),
                                    method=Payment.Method.WALLET, status=Payment.Status.FAILED,
                                    transaction_reference="SBX-FAILED-001")
    Payment.objects.filter(pk=failed.pk).update(created_at=timezone.now() - timedelta(days=2))
    url = reverse("rentals:manage_payments")

    everything = client.get(url)
    assert set(everything.context["payments"]) == {paid, failed}
    assert b"SBX-PAID-001" in everything.content and b"Total revenue (paid)" in everything.content

    outside_dates = client.get(url, {"status": Payment.Status.FAILED, "customer": "failed-customer",
                                     "date_from": (timezone.localdate() - timedelta(days=1)).isoformat(),
                                     "date_to": timezone.localdate().isoformat()})
    assert outside_dates.status_code == 200 and list(outside_dates.context["payments"]) == []
    assert outside_dates.context["revenue"] == Decimal("8.50")
    assert outside_dates.context["failed_count"] == 1

    only_failed = client.get(url, {"status": Payment.Status.FAILED, "customer": "failed-customer"})
    assert list(only_failed.context["payments"]) == [failed]
    assert b"SBX-FAILED-001" in only_failed.content


def test_payment_filter_rejects_an_inverted_date_range(client):
    client.force_login(make_admin())
    response = client.get(reverse("rentals:manage_payments"), {"date_from": "2026-12-10", "date_to": "2026-12-01"})
    assert response.status_code == 200 and response.context["filter_form"].errors


def test_admin_navigation_includes_payment_records(client):
    client.force_login(make_admin("navigation-admin"))
    response = client.get(reverse("home"))
    assert response.status_code == 200
    assert reverse("rentals:manage_payments").encode() in response.content
    assert reverse("fleet:manage").encode() in response.content
