"""Database rules for stations and bikes (US-07)."""
from decimal import Decimal

import pytest
from django.db import IntegrityError

from .models import Bike, Station

pytestmark = pytest.mark.django_db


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
