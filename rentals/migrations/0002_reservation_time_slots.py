"""Reservations become bookings for a time slot (US-15 → US-17).

Replaces the 15-minute hold (``expires_at``, one active reservation per bike/user)
with ``start_at`` / ``end_at`` / ``estimated_price`` and PostgreSQL exclusion
constraints that forbid overlapping confirmed slots for a bike or a user.
``btree_gist`` is needed so the constraint can combine "same bike" (=) with
"overlapping time range" (&&).
"""
from decimal import Decimal

import django.contrib.postgres.constraints
import django.core.validators
from django.contrib.postgres.operations import BtreeGistExtension
from django.db import migrations, models

import rentals.models


def drop_old_reservations(apps, schema_editor):
    # Old 15-minute holds have no time slot or price and can't be converted (the table was empty).
    # Rentals keep existing: their link to a reservation is SET_NULL.
    apps.get_model("rentals", "Reservation").objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("rentals", "0001_initial"),
    ]

    operations = [
        BtreeGistExtension(),
        migrations.RunPython(drop_old_reservations, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name="reservation", name="reservation_expires_after_creation"),
        migrations.RemoveConstraint(model_name="reservation", name="one_active_reservation_per_bike"),
        migrations.RemoveConstraint(model_name="reservation", name="one_active_reservation_per_user"),
        migrations.RemoveField(model_name="reservation", name="expires_at"),
        migrations.AddField(
            model_name="reservation", name="start_at",
            field=models.DateTimeField(db_index=True, default=None), preserve_default=False,
        ),
        migrations.AddField(
            model_name="reservation", name="end_at",
            field=models.DateTimeField(default=None), preserve_default=False,
        ),
        migrations.AddField(
            model_name="reservation", name="estimated_price",
            field=models.DecimalField(decimal_places=2, default=Decimal("0"), max_digits=8,
                                      validators=[django.core.validators.MinValueValidator(Decimal("0"))]),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="reservation", name="cancelled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="reservation", name="status",
            field=models.CharField(choices=[("ACTIVE", "Confirmed"), ("CONVERTED", "Converted to rental"),
                                            ("CANCELLED", "Cancelled"), ("EXPIRED", "Expired")],
                                   db_index=True, default="ACTIVE", max_length=10),
        ),
        migrations.AlterModelOptions(name="reservation", options={"ordering": ["-start_at"]}),
        migrations.AddConstraint(
            model_name="reservation",
            constraint=models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")),
                                              name="reservation_ends_after_start"),
        ),
        migrations.AddConstraint(
            model_name="reservation",
            constraint=models.CheckConstraint(condition=models.Q(estimated_price__gte=0),
                                              name="reservation_price_not_negative"),
        ),
        migrations.AddConstraint(
            model_name="reservation",
            constraint=django.contrib.postgres.constraints.ExclusionConstraint(
                condition=models.Q(status="ACTIVE"),
                expressions=[(rentals.models.TsTzRange("start_at", "end_at"), "&&"), ("bike", "=")],
                name="no_overlapping_reservations_per_bike",
            ),
        ),
        migrations.AddConstraint(
            model_name="reservation",
            constraint=django.contrib.postgres.constraints.ExclusionConstraint(
                condition=models.Q(status="ACTIVE"),
                expressions=[(rentals.models.TsTzRange("start_at", "end_at"), "&&"), ("user", "=")],
                name="no_overlapping_reservations_per_user",
            ),
        ),
    ]
