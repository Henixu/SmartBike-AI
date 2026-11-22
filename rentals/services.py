from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import Payment, Reservation


UNPAID_RESERVATION_TIMEOUT = 15
FREE_CANCELLATION_NOTICE = 30


@transaction.atomic
def confirm_reservation_payment(reservation_id, payment_reference):
    """Mark a payment paid and confirm its reservation in one transaction."""
    reservation = (
        Reservation.objects.select_for_update()
        .select_related("bike")
        .get(pk=reservation_id)
    )
    payment = Payment.objects.select_for_update().filter(reservation=reservation).first()
    if payment is None:
        raise ValueError("The reservation has no payment.")

    if reservation.status in {
        Reservation.Status.CANCELLED,
        Reservation.Status.EXPIRED,
        Reservation.Status.CONVERTED,
    }:
        raise ValueError("The reservation can no longer be confirmed.")

    payment.status = Payment.Status.PAID
    payment.paid_at = timezone.now()
    payment.transaction_reference = payment_reference
    payment.amount = reservation.estimated_amount
    payment.save(
        update_fields=[
            "status",
            "paid_at",
            "transaction_reference",
            "amount",
        ]
    )
    reservation.status = Reservation.Status.CONFIRMED
    reservation.save(update_fields=["status"])
    return payment, reservation


@transaction.atomic
def fail_reservation_payment(reservation_id, payment_reference):
    """Record a failed payment without changing the reservation to CONFIRMED."""
    reservation = (
        Reservation.objects.select_for_update()
        .select_related("bike")
        .get(pk=reservation_id)
    )
    payment = Payment.objects.select_for_update().filter(reservation=reservation).first()
    if payment is None:
        raise ValueError("The reservation has no payment.")

    if reservation.status in {
        Reservation.Status.CANCELLED,
        Reservation.Status.EXPIRED,
        Reservation.Status.CONVERTED,
    }:
        raise ValueError("The reservation can no longer be paid.")

    payment.status = Payment.Status.FAILED
    payment.paid_at = None
    payment.transaction_reference = payment_reference
    payment.amount = reservation.estimated_amount
    payment.save(
        update_fields=[
            "status",
            "paid_at",
            "transaction_reference",
            "amount",
        ]
    )
    if reservation.status == Reservation.Status.CONFIRMED:
        reservation.status = Reservation.Status.ACTIVE
        reservation.save(update_fields=["status"])
    return payment, reservation


@transaction.atomic
def expire_unpaid_reservations(now=None):
    """Cancel unpaid reservations once their 15-minute hold has expired."""
    now = now or timezone.now()
    reservations = (
        Reservation.objects.select_for_update()
        .filter(
            status__in=[
                Reservation.Status.ACTIVE,
                Reservation.Status.CONFIRMED,
            ],
            expires_at__lte=now,
        )
    )
    cancelled = 0
    for reservation in reservations:
        payment = Payment.objects.select_for_update().filter(reservation=reservation).first()
        if payment is not None and payment.status == Payment.Status.PAID:
            continue

        reservation.status = Reservation.Status.CANCELLED
        reservation.save(update_fields=["status"])
        if payment is not None:
            payment.status = Payment.Status.FAILED
            payment.paid_at = None
            payment.save(update_fields=["status", "paid_at"])
        cancelled += 1
    return cancelled


@transaction.atomic
def cancel_reservation(reservation_id, now=None):
    """Cancel a reservation and refund a paid reservation outside the 30-minute window."""
    now = now or timezone.now()
    reservation = Reservation.objects.select_for_update().select_related("bike").get(pk=reservation_id)
    if reservation.status in {
        Reservation.Status.CANCELLED,
        Reservation.Status.EXPIRED,
        Reservation.Status.CONVERTED,
    }:
        return reservation, None

    payment = Payment.objects.select_for_update().filter(reservation=reservation).first()
    if (
        payment is not None
        and payment.status == Payment.Status.PAID
        and reservation.starts_at is not None
        and reservation.starts_at - now >= timedelta(minutes=FREE_CANCELLATION_NOTICE)
    ):
        payment.status = Payment.Status.REFUNDED
        payment.save(update_fields=["status"])

    reservation.status = Reservation.Status.CANCELLED
    reservation.save(update_fields=["status"])
    return reservation, payment
