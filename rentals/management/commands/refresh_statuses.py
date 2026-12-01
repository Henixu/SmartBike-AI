"""Release unpaid reservations and expire missed ones (US-19, US-22).

The pages already do this when a customer opens them. Run this command on a schedule (every few minutes,
e.g. cron or Task Scheduler) so the fleet availability stays accurate even when nobody is browsing.
"""
from django.core.management.base import BaseCommand

from rentals import services


class Command(BaseCommand):
    help = "Release unpaid reservation holds and expire confirmed reservations that were never used."

    def handle(self, *args, **options):
        done = services.refresh_statuses()
        self.stdout.write(f"{done['unpaid']} unpaid hold(s) released, {done['missed']} missed reservation(s) expired.")
