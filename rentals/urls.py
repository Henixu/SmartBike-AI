from django.urls import path

from . import views

app_name = "rentals"

urlpatterns = [
    path("search/", views.BikeSearchView.as_view(), name="search"),
    path("reserve/<int:bike_pk>/", views.ReserveView.as_view(), name="reserve"),
    path("reservations/", views.ReservationListView.as_view(), name="reservation_list"),
    path("reservations/<int:pk>/cancel/", views.ReservationCancelView.as_view(), name="reservation_cancel"),
    path("reservations/<int:pk>/pay/", views.PayReservationView.as_view(), name="pay_reservation"),
    path("reservations/<int:pk>/start/", views.StartRideView.as_view(), name="rental_start"),
    path("rides/", views.RentalListView.as_view(), name="rental_list"),
    path("rides/<int:pk>/", views.RentalDetailView.as_view(), name="rental_detail"),
    path("rides/<int:pk>/return/", views.ReturnRideView.as_view(), name="rental_return"),
    path("scan/", views.ScanView.as_view(), name="scan"),
    path("bikes/<int:pk>/scan/", views.ScanBikeView.as_view(), name="scan_bike"),
    path("notifications/", views.NotificationListView.as_view(), name="notification_list"),
    path("notifications/<int:pk>/", views.NotificationOpenView.as_view(), name="notification_open"),
    path("manage/payments/", views.manage_payments, name="manage_payments"),
]
