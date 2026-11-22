from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .forms import PaymentForm
from .models import Payment, Reservation
from .payments import process_card_payment


@login_required
def pay_reservation(request, reservation_id):
    reservation = get_object_or_404(
        Reservation.objects.select_related("bike", "station", "user"),
        pk=reservation_id,
        user=request.user,
    )

    if reservation.status in {
        Reservation.Status.CANCELLED,
        Reservation.Status.EXPIRED,
        Reservation.Status.CONVERTED,
    }:
        messages.error(request, "This reservation can no longer be paid.")
        return redirect("home")

    if reservation.expires_at <= timezone.now() and reservation.status == Reservation.Status.ACTIVE:
        reservation.status = Reservation.Status.EXPIRED
        reservation.save(update_fields=["status"])
        messages.error(request, "This reservation has expired.")
        return redirect("home")

    if request.method == "POST":
        form = PaymentForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                locked_reservation = (
                    Reservation.objects.select_for_update()
                    .select_related("bike")
                    .get(pk=reservation.pk)
                )
                if locked_reservation.status == Reservation.Status.CONFIRMED:
                    messages.info(request, "This reservation has already been paid.")
                    return redirect("rentals:pay_reservation", reservation_id=reservation.pk)

                payment = (
                    Payment.objects.select_for_update()
                    .filter(reservation=locked_reservation)
                    .first()
                )
                if payment is None:
                    payment = Payment(
                        reservation=locked_reservation,
                        amount=locked_reservation.estimated_amount,
                        method=Payment.Method.CARD,
                    )

                payment.status = Payment.Status.PENDING
                payment.paid_at = None
                payment.transaction_reference = ""
                payment.amount = locked_reservation.estimated_amount
                payment.save()

                result = process_card_payment(form.cleaned_data["card_number"])
                if result.success:
                    payment.status = Payment.Status.PAID
                    payment.paid_at = timezone.now()
                    payment.transaction_reference = result.transaction_reference
                    payment.save(
                        update_fields=["status", "paid_at", "transaction_reference", "amount"]
                    )
                    locked_reservation.status = Reservation.Status.CONFIRMED
                    locked_reservation.save(update_fields=["status"])
                    messages.success(request, "Payment successful. Your reservation is confirmed.")
                else:
                    payment.status = Payment.Status.FAILED
                    payment.paid_at = None
                    payment.transaction_reference = result.transaction_reference
                    payment.save(
                        update_fields=["status", "paid_at", "transaction_reference", "amount"]
                    )
                    messages.error(request, "Payment failed. Try the sandbox card 4242 4242 4242 4242.")

            return redirect("rentals:pay_reservation", reservation_id=reservation.pk)
    else:
        form = PaymentForm()

    payment = Payment.objects.filter(reservation=reservation).first()
    return render(
        request,
        "rentals/pay_reservation.html",
        {
            "reservation": reservation,
            "payment": payment,
            "form": form,
        },
    )
