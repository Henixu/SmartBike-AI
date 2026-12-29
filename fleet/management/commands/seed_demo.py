"""Load demo data to show every part of SmartBike AI.

    python manage.py seed_demo           # first time
    python manage.py seed_demo --reset   # wipe the previous demo activity and rebuild it

Creates (on top of ``seed_fleet``):
- demo accounts (1 administrator, 3 customers, 5 riders for the live map), passwords below;
- reservations for demo_customer in every state: upcoming (cancellable), starting soon
  (no longer cancellable), finished, cancelled, plus other riders' bookings;
- rides in progress for the live map, and ~30 completed rentals over the last two weeks, with payments;
- maintenance logs (open for bikes in the workshop, and resolved ones);
- 24 hourly demand predictions made by the trained ML model.

All times are relative to now, so the demo always looks current.
"""
import json
import random
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from fleet.models import Bike, MaintenanceLog, Station
from intelligence.models import DemandPrediction
from rentals.models import Payment, Rental, Reservation
from rentals.services import available_bikes, estimate_price

ADMIN_PASSWORD = "SmartBike-Admin-2026"
CUSTOMER_PASSWORD = "SmartBike-Rider-2026"
DEMO_USERS = [
    # username, email, first name, last name, role, password
    ("demo_admin", "demo.admin@smartbike.test", "Demo", "Admin", User.Role.ADMIN, ADMIN_PASSWORD),
    ("demo_customer", "demo.customer@smartbike.test", "Amira", "Ben Ali", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
    ("demo_youssef", "youssef@smartbike.test", "Youssef", "Trabelsi", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
    ("demo_ines", "ines@smartbike.test", "Ines", "Haddad", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
]
# One ride at a time per customer: these accounts only exist to put several bikes on the live map.
LIVE_RIDERS = [
    ("demo_rider1", "rider1@smartbike.test", "Karim", "Mansour", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
    ("demo_rider2", "rider2@smartbike.test", "Leila", "Gharbi", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
    ("demo_rider3", "rider3@smartbike.test", "Sami", "Jaziri", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
    ("demo_rider4", "rider4@smartbike.test", "Nour", "Chebbi", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
    ("demo_rider5", "rider5@smartbike.test", "Walid", "Ayari", User.Role.CUSTOMER, CUSTOMER_PASSWORD),
]
ISSUES = [
    "Flat rear tyre", "Brakes squeaking, pads worn", "Chain keeps slipping", "Front light not working",
    "Bell missing", "Saddle clamp loose", "Gear shifter stuck in 3rd", "Battery not charging",
]


def local(day_offset: int, hour: int, minute: int = 0):
    day = timezone.localdate() + timedelta(days=day_offset)
    return timezone.make_aware(datetime.combine(day, time(hour, minute)))


class Command(BaseCommand):
    help = "Load demo users, reservations, rentals, payments, maintenance and ML predictions."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete the previous demo activity first.")

    @transaction.atomic
    def handle(self, *args, reset=False, **options):
        self.rng = random.Random(7)
        call_command("seed_fleet", stdout=self.stdout)
        users = self.create_users()
        customers = [users[name] for name, *_, role, _ in DEMO_USERS if role == User.Role.CUSTOMER]

        if reset:
            self.reset(users.values())
        elif Payment.objects.filter(transaction_reference__startswith="DEMO-").exists():
            self.stdout.write(self.style.WARNING(
                "Demo activity is already loaded. Run `python manage.py seed_demo --reset` to rebuild it."))
            return

        self.now = timezone.now()
        history = self.completed_rentals(customers)
        riders = [users["demo_youssef"], *(users[name] for name, *_ in LIVE_RIDERS)]
        ride = sum(self.ride_in_progress(rider, started=25 + 7 * i) for i, rider in enumerate(riders))
        bookings = self.reservations(users)
        logs = self.maintenance(users["demo_admin"])
        predictions = self.predictions(users["demo_admin"])

        self.stdout.write(self.style.SUCCESS(
            f"Demo ready: {len(users)} accounts, {bookings} reservations, {history} completed rentals "
            f"(+{ride} in progress) with payments, {logs} maintenance logs, {predictions} ML predictions."))
        self.stdout.write("Log in as demo.customer@smartbike.test / " + CUSTOMER_PASSWORD
                          + "  or  demo.admin@smartbike.test / " + ADMIN_PASSWORD)

    # --- Accounts -------------------------------------------------------------------------------
    def create_users(self) -> dict:
        users = {}
        for username, email, first, last, role, password in DEMO_USERS + LIVE_RIDERS:
            user, created = User.objects.get_or_create(
                username=username, defaults={"email": email, "first_name": first, "last_name": last, "role": role})
            if created:
                user.set_password(password)
                user.save()
            users[username] = user
        return users

    def reset(self, users):
        payments = Payment.objects.filter(rental__user__in=users)
        rentals = Rental.objects.filter(user__in=users)
        # Bikes that were "in use" by a demo ride go back to their station.
        for rental in rentals.filter(status=Rental.Status.ACTIVE).select_related("bike", "start_station"):
            rental.bike.status, rental.bike.station = Bike.Status.AVAILABLE, rental.start_station
            rental.bike.save()
        payments.delete()
        rentals.delete()
        Reservation.objects.filter(user__in=users).delete()
        MaintenanceLog.objects.all().delete()
        DemandPrediction.objects.filter(requested_by__in=users).delete()

    # --- Rentals & payments ------------------------------------------------------------------------
    def completed_rentals(self, customers) -> int:
        stations = list(Station.objects.filter(is_active=True))
        bikes = list(Bike.objects.filter(status=Bike.Status.AVAILABLE).select_related("station"))
        count = 0
        for day in range(14, 0, -1):
            for _ in range(self.rng.randint(1, 3)):
                user, bike = self.rng.choice(customers), self.rng.choice(bikes)
                hour = self.rng.choice([7, 8, 8, 9, 12, 13, 17, 17, 18, 19])
                start = local(-day, hour, self.rng.choice([0, 15, 30, 45]))
                end = start + timedelta(minutes=self.rng.choice([15, 20, 30, 45, 60, 90]))
                price = estimate_price(bike.hourly_rate, start, end)
                rental = Rental.objects.create(
                    user=user, bike=bike, start_station=bike.station, end_station=self.rng.choice(stations),
                    status=Rental.Status.COMPLETED, started_at=start, ended_at=end, total_price=price)
                Payment.objects.create(
                    rental=rental, amount=price, method=self.rng.choice(list(Payment.Method)),
                    status=Payment.Status.PAID, paid_at=end, transaction_reference=f"DEMO-{rental.pk:05d}")
                count += 1
        return count

    def ride_in_progress(self, rider, started: int) -> int:
        """Put ``rider`` on a bike since ``started`` minutes, unless they are already riding."""
        bikes = list(available_bikes(self.now, self.now + timedelta(hours=2)))
        if not bikes or Rental.objects.filter(user=rider, status=Rental.Status.ACTIVE).exists():
            return 0
        bike = self.rng.choice(bikes)
        start_station = bike.station
        bike.status, bike.station = Bike.Status.IN_USE, None
        bike.save()
        rental = Rental.objects.create(user=rider, bike=bike, start_station=start_station,
                                       started_at=self.now - timedelta(minutes=started))
        Payment.objects.create(rental=rental, amount=Decimal("0"), status=Payment.Status.PENDING)
        return 1

    # --- Reservations ----------------------------------------------------------------------------------
    def _book(self, user, station_name, start, minutes, bike_type=None, status=Reservation.Status.ACTIVE):
        end = start + timedelta(minutes=minutes)
        if status == Reservation.Status.ACTIVE and Reservation.objects.filter(
                user=user, status=Reservation.Status.ACTIVE, start_at__lt=end, end_at__gt=start).exists():
            return None  # the user already booked this time (e.g. while trying the site): keep theirs
        station = Station.objects.get(name=station_name)
        bike = available_bikes(start, end, station=station, bike_type=bike_type).first() if start > self.now else \
            Bike.objects.filter(station=station).first()
        if bike is None:
            return None
        return Reservation.objects.create(
            user=user, bike=bike, station=station, start_at=start, end_at=end, status=status,
            estimated_price=estimate_price(bike.hourly_rate, start, end),
            created_at=min(self.now, start) - timedelta(days=1),
            cancelled_at=self.now - timedelta(hours=3) if status == Reservation.Status.CANCELLED else None,
        )

    def reservations(self, users) -> int:
        amira, youssef, ines = users["demo_customer"], users["demo_youssef"], users["demo_ines"]
        soon = (self.now + timedelta(minutes=20)).replace(second=0, microsecond=0)
        soon += timedelta(minutes=(15 - soon.minute % 15) % 15)
        made = [
            # demo_customer: one of each state
            self._book(amira, "Place Barcelone", soon, 60),                                      # starts soon: not cancellable
            self._book(amira, "Avenue Habib Bourguiba", local(1, 8, 30), 90),                    # tomorrow morning
            self._book(amira, "La Marsa Plage", local(3, 17, 0), 120, Bike.BikeType.ELECTRIC),   # weekend ride
            self._book(amira, "Sidi Bou Saïd", local(2, 10, 0), 60, status=Reservation.Status.CANCELLED),
            self._book(amira, "Bab Bhar", local(-4, 18, 0), 45, status=Reservation.Status.CONVERTED),
            self._book(amira, "Les Berges du Lac 1", local(-2, 9, 0), 60),                       # finished
            # other riders: makes some bikes unavailable in searches
            self._book(youssef, "Avenue Habib Bourguiba", local(1, 8, 0), 120),
            self._book(ines, "Avenue Habib Bourguiba", local(1, 8, 30), 60, Bike.BikeType.ELECTRIC),
            self._book(ines, "El Manar University", local(2, 13, 0), 180),
        ]
        converted = next((r for r in made if r and r.status == Reservation.Status.CONVERTED), None)
        if converted:
            rental = Rental.objects.create(
                user=amira, bike=converted.bike, reservation=converted, start_station=converted.station,
                end_station=Station.objects.get(name="Place Barcelone"), status=Rental.Status.COMPLETED,
                started_at=converted.start_at, ended_at=converted.end_at, total_price=converted.estimated_price)
            Payment.objects.create(rental=rental, amount=rental.total_price, method=Payment.Method.CARD,
                                   status=Payment.Status.PAID, paid_at=converted.end_at,
                                   transaction_reference=f"DEMO-{rental.pk:05d}")
        return sum(r is not None for r in made)

    # --- Maintenance ----------------------------------------------------------------------------------
    def maintenance(self, admin) -> int:
        count = 0
        for bike in Bike.objects.filter(status=Bike.Status.MAINTENANCE):
            MaintenanceLog.objects.create(bike=bike, issue=self.rng.choice(ISSUES), reported_by=admin)
            count += 1
        for bike in self.rng.sample(list(Bike.objects.filter(status=Bike.Status.AVAILABLE)), 8):
            log = MaintenanceLog.objects.create(bike=bike, issue=self.rng.choice(ISSUES), reported_by=admin,
                                                cost=Decimal(self.rng.choice(["8.00", "12.50", "20.00", "35.00"])))
            MaintenanceLog.objects.filter(pk=log.pk).update(
                reported_at=self.now - timedelta(days=self.rng.randint(5, 12)),
                resolved_at=self.now - timedelta(days=self.rng.randint(1, 4)))
            count += 1
        return count

    # --- ML predictions ------------------------------------------------------------------------------------
    def predictions(self, admin) -> int:
        try:
            from intelligence.ml.predict import predict_hourly_rentals
        except ImportError:
            return 0
        model_name = "unknown"
        metadata = settings.ML_MODEL_PATH.with_suffix(".json")
        if metadata.exists():
            model_name = json.loads(metadata.read_text(encoding="utf-8")).get("model", model_name)

        first_hour = timezone.localtime(self.now).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        rows = []
        for h in range(24):
            moment = first_hour + timedelta(hours=h)
            # Simulated Tunis weather: mild days, cooler nights, a light shower in the afternoon.
            temp = round(14 + 6 * max(0.0, 1 - abs(moment.hour - 14) / 9), 1)
            rows.append({
                "moment": moment, "season": (moment.month - 1) // 3 + 1, "holiday": False,
                "workingday": moment.weekday() < 5, "weather": 3 if moment.hour in (15, 16) else (2 if moment.hour < 8 else 1),
                "temp": temp, "atemp": round(temp + 2, 1), "humidity": 78 if moment.hour < 9 else 62,
                "windspeed": 12.0 + (moment.hour % 5),
            })
        try:
            counts = predict_hourly_rentals([{"datetime": r["moment"].replace(tzinfo=None), "season": r["season"],
                                      "holiday": int(r["holiday"]), "workingday": int(r["workingday"]),
                                      "weather": r["weather"], "temp": r["temp"], "atemp": r["atemp"],
                                      "humidity": r["humidity"], "windspeed": r["windspeed"]} for r in rows])
        except FileNotFoundError:
            self.stdout.write(self.style.WARNING("No trained model found: run python -m intelligence.ml.pipeline"))
            return 0
        DemandPrediction.objects.bulk_create([
            DemandPrediction(target_datetime=r["moment"], season=r["season"], holiday=r["holiday"],
                             workingday=r["workingday"], weather=r["weather"], temp=r["temp"], atemp=r["atemp"],
                             humidity=r["humidity"], windspeed=r["windspeed"], predicted_count=round(c, 1),
                             model_name=model_name, requested_by=admin)
            for r, c in zip(rows, counts)
        ])
        return len(rows)
