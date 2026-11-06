"""Database rules for reservations, rentals and payments (US-07)."""
from datetime import timedelta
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


def test_full_rental_flow(user, bike, station):
    reservation = Reservation.objects.create(user=user, bike=bike, station=station,
                                             expires_at=timezone.now() + timedelta(minutes=15))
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


def test_one_active_reservation_per_bike(user, bike, station):
    expires = timezone.now() + timedelta(minutes=15)
    Reservation.objects.create(user=user, bike=bike, station=station, expires_at=expires)
    with pytest.raises(IntegrityError):
        Reservation.objects.create(user=make_user("other"), bike=bike, station=station, expires_at=expires)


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
