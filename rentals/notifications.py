"""What customers are told about their reservations and payments.

``rentals/services.py`` calls these inside its transactions, so a notification exists only if the event happened.
"""
from django.conf import settings
from django.utils import timezone

from .models import Notification, Payment, Rental, Reservation

Kind = Notification.Kind
RECENT = 5


def _slot(reservation: Reservation) -> str:
    start = timezone.localtime(reservation.start_at)
    return f"{reservation.bike.code} at {reservation.station.name}, {start:%a %d %b, %H:%M}"


def _money(amount) -> str:
    return f"{amount:.2f} {settings.CURRENCY}"


def _notify(reservation: Reservation, kind, title: str, body: str) -> None:
    Notification.objects.create(user_id=reservation.user_id, reservation=reservation, kind=kind, title=title, body=body)


def reservation_held(reservation: Reservation) -> None:
    until = timezone.localtime(reservation.expires_at)
    _notify(reservation, Kind.RESERVATION, "Bike held, payment needed",
            f"{_slot(reservation)}. Pay before {until:%H:%M} to confirm.")


def payment_succeeded(reservation: Reservation, payment: Payment) -> None:
    _notify(reservation, Kind.PAYMENT, "Payment received",
            f"{_money(payment.amount)} paid, reference {payment.transaction_reference}.")
    _notify(reservation, Kind.RESERVATION, "Reservation confirmed",
            f"{_slot(reservation)}. Scan the QR code on the bike to start your ride.")


def payment_declined(reservation: Reservation, payment: Payment) -> None:
    _notify(reservation, Kind.PAYMENT, "Payment declined",
            f"{_money(payment.amount)} for {reservation.bike.code} was not charged. You can try again.")


def reservation_cancelled(reservation: Reservation, refund: Payment | None) -> None:
    _notify(reservation, Kind.RESERVATION, "Reservation cancelled", f"{_slot(reservation)}.")
    if refund is not None:
        _notify(reservation, Kind.PAYMENT, "Payment refunded",
                f"{_money(refund.amount)} refunded, reference {refund.transaction_reference}.")


def reservation_unpaid(reservation: Reservation) -> None:
    _notify(reservation, Kind.RESERVATION, "Reservation expired",
            f"{_slot(reservation)}. It wasn't paid in time, so the bike was released.")


def reservation_missed(reservation: Reservation) -> None:
    _notify(reservation, Kind.RESERVATION, "Reservation missed",
            f"{_slot(reservation)}. The time slot ended without a ride.")


def extra_time_charged(rental: Rental, payment: Payment) -> None:
    Notification.objects.create(
        user_id=rental.user_id, rental=rental, kind=Kind.PAYMENT, title="Ride payment received",
        body=f"{_money(payment.amount)} charged for your ride on {rental.bike.code}, "
             f"reference {payment.transaction_reference}.")


def context(request) -> dict:
    """Context processor: ``notification_summary`` (unread count and latest ones), queried only when it is used."""
    def notification_summary():
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return {"unread": 0, "recent": []}
        mine = Notification.objects.filter(user=user)
        return {"unread": mine.filter(read_at__isnull=True).count(), "recent": list(mine[:RECENT])}

    return {"notification_summary": notification_summary}
