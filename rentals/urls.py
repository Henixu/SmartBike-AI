from django.urls import path

from . import views

app_name = "rentals"

urlpatterns = [
    path("search/", views.BikeSearchView.as_view(), name="search"),
    path("reserve/<int:bike_pk>/", views.ReserveView.as_view(), name="reserve"),
    path("reservations/", views.ReservationListView.as_view(), name="reservation_list"),
    path("reservations/<int:pk>/cancel/", views.ReservationCancelView.as_view(), name="reservation_cancel"),
    path("reservations/<int:pk>/pay/", views.PayReservationView.as_view(), name="pay_reservation"),
    path("manage/payments/", views.manage_payments, name="manage_payments"),
]
