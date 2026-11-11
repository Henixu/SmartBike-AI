"""Create the simulated SmartBike network in Tunis: 12 stations and their bikes.

    python manage.py seed_fleet

The Kaggle data only has city-wide demand, so stations and bikes are simulated.
Coordinates are approximate. The command is idempotent: existing stations are
kept, and only stations without any bike get new bikes. Random choices use a
fixed seed, so every run on an empty database gives the same fleet.
"""
import random
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from fleet.models import Bike, Station

# name, address, latitude, longitude, capacity
STATIONS = [
    ("Avenue Habib Bourguiba", "Avenue Habib Bourguiba, Tunis", "36.800100", "10.186000", 30),
    ("Place Barcelone", "Place Barcelone, Tunis", "36.795300", "10.181000", 24),
    ("Bab Bhar", "Place de la Victoire, Tunis", "36.799600", "10.178600", 20),
    ("Parc du Belvédère", "Avenue Taïeb Mhiri, Tunis", "36.823300", "10.173300", 18),
    ("Cité des Sciences", "Avenue de la République, Tunis", "36.827700", "10.195300", 16),
    ("El Manar University", "Campus El Manar, Tunis", "36.835000", "10.147000", 26),
    ("El Menzah 6", "Avenue Hédi Nouira, Ariana", "36.846000", "10.172000", 16),
    ("Les Berges du Lac 1", "Rue du Lac Windermere, Tunis", "36.832500", "10.233000", 22),
    ("Les Berges du Lac 2", "Rue du Lac Turkana, Tunis", "36.846000", "10.272000", 18),
    ("Carthage Hannibal", "Avenue Habib Bourguiba, Carthage", "36.853000", "10.323000", 14),
    ("Sidi Bou Saïd", "Place Sidi Bou Saïd", "36.870000", "10.341000", 12),
    ("La Marsa Plage", "Corniche de La Marsa", "36.878000", "10.325000", 20),
]

CLASSIC_RATE = Decimal("1.50")
ELECTRIC_RATE = Decimal("3.00")
FILL_RATE = 0.65          # share of docks filled with bikes
ELECTRIC_SHARE = 0.30
MAINTENANCE_SHARE = 0.06  # bikes sent to the workshop (not docked)


class Command(BaseCommand):
    help = "Create the simulated SmartBike stations in Tunis and fill them with bikes."

    @transaction.atomic
    def handle(self, *args, **options):
        rng = random.Random(42)
        last_code = Bike.objects.filter(code__startswith="SB-").order_by("-code").values_list("code", flat=True).first()
        next_number = int(last_code[3:]) + 1 if last_code and last_code[3:].isdigit() else 1
        created_stations = created_bikes = 0

        for name, address, lat, lng, capacity in STATIONS:
            station, created = Station.objects.get_or_create(
                name=name,
                defaults={"address": address, "latitude": Decimal(lat), "longitude": Decimal(lng), "capacity": capacity},
            )
            created_stations += created
            if station.bikes.exists():
                continue
            for _ in range(round(station.capacity * FILL_RATE)):
                electric = rng.random() < ELECTRIC_SHARE
                in_workshop = rng.random() < MAINTENANCE_SHARE
                Bike.objects.create(
                    code=f"SB-{next_number:04d}",
                    bike_type=Bike.BikeType.ELECTRIC if electric else Bike.BikeType.CLASSIC,
                    status=Bike.Status.MAINTENANCE if in_workshop else Bike.Status.AVAILABLE,
                    station=None if in_workshop else station,
                    battery_level=rng.randint(15, 100) if electric else None,
                    hourly_rate=ELECTRIC_RATE if electric else CLASSIC_RATE,
                )
                next_number += 1
                created_bikes += 1

        self.stdout.write(self.style.SUCCESS(
            f"{created_stations} station(s) and {created_bikes} bike(s) created. "
            f"Network: {Station.objects.count()} stations, {Bike.objects.count()} bikes."
        ))
