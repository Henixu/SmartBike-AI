"""Scanning a bike's QR code, and reservation and payment notifications (customers)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from fleet.models import Bike, Station

from . import services
from .models import Notification, Payment, Rental, Reservation
from .payments import SUCCESS_CARD_NUMBER

pytestmark = pytest.mark.django_db


def make_user(name):
    return User.objects.create_user(name, f"{name}@example.com", "x-Strong-pass-1")


@pytest.fixture
def user():
    return make_user("amira")


@pytest.fixture
def station():
    return Station.objects.create(name="Central", latitude=Decimal("36.8"), longitude=Decimal("10.18"), capacity=20)


@pytest.fixture
def bike(station):
    return Bike.objects.create(code="SB-0001", station=station)


def hold(user, bike, begins_in=timedelta(hours=3)):
    start = timezone.now() + begins_in
    return services.reserve(user, bike, start, start + timedelta(hours=1))


def titles(user):
    return list(user.notifications.order_by("pk").values_list("title", flat=True))


def state(user, bike):
    bike = Bike.objects.select_related("station").get(pk=bike.pk)
    return services.scan_actions(user, bike)["state"]


# --- QR codes ---------------------------------------------------------------------------------------------

def test_scan_book_pay_start_return(client, user, bike, station):
    """The whole rental, only by scanning the bike."""
    client.force_login(user)
    scan = reverse("rentals:scan_bike", args=[bike.pk])
    page = client.get(scan)
    assert page.context["state"] == "book" and len(page.context["options"]) == 4
    start = timezone.localtime(page.context["start"])
    slot = {"date": f"{start:%Y-%m-%d}", "time": f"{start:%H:%M}", "duration": 30}
    assert client.get(reverse("rentals:reserve", args=[bike.pk]), slot).status_code == 200
    client.post(reverse("rentals:reserve", args=[bike.pk]), slot)
    reservation = Reservation.objects.get()

    page = client.get(scan)
    assert page.context["state"] == "pay"
    client.post(reverse("rentals:pay_reservation", args=[reservation.pk]), {"card_number": SUCCESS_CARD_NUMBER})
    page = client.get(scan)
    assert page.context["state"] == "start"  # straight after paying, no waiting for the slot
    client.post(reverse("rentals:rental_start", args=[reservation.pk]))
    page = client.get(scan)
    assert page.context["state"] == "riding"
    assert reverse("rentals:rental_return", args=[Rental.objects.get().pk]) in page.content.decode()


def test_scan_states_for_other_situations(client, user, bike, station):
    second = Bike.objects.create(code="SB-0002", station=station)
    reservation = hold(user, bike)
    services.pay_reservation(reservation.pk, SUCCESS_CARD_NUMBER)
    assert state(user, bike) == "upcoming"
    second.station, second.status = None, Bike.Status.IN_USE
    second.save()
    Rental.objects.create(user=user, bike=second, start_station=station)
    assert state(user, bike) == "busy"
    assert state(make_user("ines"), second) == "unavailable"
    client.force_login(user)
    assert client.get(reverse("rentals:scan_bike", args=[bike.pk])).status_code == 200
    client.force_login(User.objects.get(username="ines"))
    assert client.get(reverse("rentals:scan_bike", args=[second.pk])).status_code == 200


def test_scan_only_offers_durations_that_fit_before_the_next_booking(user, bike):
    hold(make_user("ines"), bike, begins_in=timedelta(minutes=80))
    actions = services.scan_actions(user, bike)
    assert [option["minutes"] for option in actions["options"]] == [30, 60]


def test_scan_page_finds_a_typed_code(client, user, bike):
    url = reverse("rentals:scan")
    assert client.get(url).status_code == 302  # log in first
    client.force_login(user)
    assert client.get(url).status_code == 200
    assert client.get(url, {"code": " sb-0001 "}).url == reverse("rentals:scan_bike", args=[bike.pk])
    assert "No bike has the code" in client.get(url, {"code": "nope"}).content.decode()


# --- Notifications ----------------------------------------------------------------------------------------

def test_booking_and_payment_notifications(user, bike):
    reservation = hold(user, bike)
    services.pay_reservation(reservation.pk, "4000 0000 0000 0002")
    services.pay_reservation(reservation.pk, SUCCESS_CARD_NUMBER)
    reservation.refresh_from_db()
    services.cancel(reservation)
    assert titles(user) == ["Bike held, payment needed", "Payment declined", "Payment received", "Reservation confirmed",
                            "Reservation cancelled", "Payment refunded"]
    assert "2.00 TND" in user.notifications.get(title="Payment refunded").body


def test_unpaid_cancellation_has_no_refund(user, bike):
    services.cancel(hold(user, bike))
    assert titles(user) == ["Bike held, payment needed", "Reservation cancelled"]


def test_expired_and_missed_are_notified_once(user, bike):
    hold(user, bike)
    later = timezone.now() + timedelta(hours=1)
    services.refresh_statuses(later)
    services.refresh_statuses(later)
    missed = hold(user, bike)
    services.pay_reservation(missed.pk, SUCCESS_CARD_NUMBER)
    services.refresh_statuses(timezone.now() + timedelta(days=1))
    assert titles(user).count("Reservation expired") == titles(user).count("Reservation missed") == 1


def test_extra_ride_time_is_notified(user, bike, station):
    rental = Rental.objects.create(user=user, bike=bike, start_station=station,
                                   started_at=timezone.now() - timedelta(hours=1))
    bike.station, bike.status = None, Bike.Status.IN_USE
    bike.save()
    services.return_rental(user, rental.pk, station.pk)
    note = user.notifications.get()
    assert note.kind == Notification.Kind.PAYMENT
    assert Payment.objects.get().transaction_reference in note.body
    assert note.get_absolute_url() == reverse("rentals:rental_detail", args=[rental.pk])


def test_bell_open_and_mark_all_read(client, user, bike):
    reservation = hold(user, bike)
    services.pay_reservation(reservation.pk, SUCCESS_CARD_NUMBER)
    client.force_login(user)
    assert "Notifications, 3 unread" in client.get(reverse("home")).content.decode()
    note = user.notifications.first()
    response = client.get(reverse("rentals:notification_open", args=[note.pk]))
    assert response.url == reverse("rentals:pay_reservation", args=[reservation.pk])
    assert user.notifications.filter(read_at__isnull=True).count() == 2
    client.post(reverse("rentals:notification_list"))
    assert not user.notifications.filter(read_at__isnull=True).exists()
    assert "unread" not in client.get(reverse("rentals:notification_list")).content.decode()


def test_notifications_are_private(client, user, bike):
    hold(user, bike)
    client.force_login(make_user("ines"))
    assert client.get(reverse("rentals:notification_open", args=[user.notifications.get().pk])).status_code == 404
    assert "Bike held" not in client.get(reverse("rentals:notification_list")).content.decode()
    client.post(reverse("rentals:notification_list"))
    assert user.notifications.get().read_at is None
