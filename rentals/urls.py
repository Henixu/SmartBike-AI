from django.urls import path

from .views import manage_payments, pay_reservation

app_name = "rentals"

urlpatterns = [
    path("manage/payments/", manage_payments, name="manage_payments"),
    path(
        "reservations/<int:reservation_id>/pay/",
        pay_reservation,
        name="pay_reservation",
    ),
]
