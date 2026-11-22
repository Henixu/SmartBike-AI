from django.urls import path

from .views import pay_reservation

app_name = "rentals"

urlpatterns = [
    path(
        "reservations/<int:reservation_id>/pay/",
        pay_reservation,
        name="pay_reservation",
    ),
]
