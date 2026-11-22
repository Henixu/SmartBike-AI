from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .forms import PaymentForm, PaymentRecordFilterForm
from .models import Payment, Reservation
from .payments import process_card_payment
from .services import (
    confirm_reservation_payment,
    expire_unpaid_reservations,
    fail_reservation_payment,
)


@login_required
def manage_payments(request):
    if not request.user.is_platform_admin:
        raise PermissionDenied

    filter_form = PaymentRecordFilterForm(request.GET or None)
    payments = Payment.objects.select_related(
        "reservation__user",
        "rental__user",
    )
    if filter_form.is_valid():
        filters = filter_form.cleaned_data
        if filters["status"]:
            payments = payments.filter(status=filters["status"])
        if filters["date_from"]:
            payments = payments.filter(created_at__date__gte=filters["date_from"])
        if filters["date_to"]:
            payments = payments.filter(created_at__date__lte=filters["date_to"])
        if filters["customer"]:
            customer = filters["customer"].strip()
            payments = payments.filter(
                Q(reservation__user__username__icontains=customer)
                | Q(reservation__user__email__icontains=customer)
                | Q(reservation__user__first_name__icontains=customer)
                | Q(reservation__user__last_name__icontains=customer)
                | Q(rental__user__username__icontains=customer)
                | Q(rental__user__email__icontains=customer)
                | Q(rental__user__first_name__icontains=customer)
                | Q(rental__user__last_name__icontains=customer)
            )

    revenue = (
        Payment.objects.filter(status=Payment.Status.PAID).aggregate(total=Sum("amount"))["total"]
        or 0
    )
    failed_count = Payment.objects.filter(status=Payment.Status.FAILED).count()
    return render(
        request,
        "rentals/manage_payments.html",
        {
            "filter_form": filter_form,
            "payments": payments,
            "revenue": revenue,
            "failed_count": failed_count,
        },
    )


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
        expire_unpaid_reservations()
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
                    confirm_reservation_payment(
                        locked_reservation.pk,
                        result.transaction_reference,
                    )
                    messages.success(request, "Payment successful. Your reservation is confirmed.")
                else:
                    fail_reservation_payment(
                        locked_reservation.pk,
                        result.transaction_reference,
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
