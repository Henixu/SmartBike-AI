from django.urls import path

from . import views

app_name = "fleet"

urlpatterns = [
    # Customers (US-14)
    path("stations/", views.StationListView.as_view(), name="station_list"),
    path("stations/<int:pk>/", views.StationDetailView.as_view(), name="station_detail"),
    # Administrators (US-12, US-13)
    path("manage/", views.FleetDashboardView.as_view(), name="manage"),
    path("manage/stations/new/", views.StationCreateView.as_view(), name="station_create"),
    path("manage/stations/<int:pk>/edit/", views.StationUpdateView.as_view(), name="station_edit"),
    path("manage/stations/<int:pk>/delete/", views.StationDeleteView.as_view(), name="station_delete"),
    path("manage/live/", views.LiveMapView.as_view(), name="live_map"),
    path("manage/live/data/", views.LiveDataView.as_view(), name="live_data"),
    path("manage/transfers/", views.TransferView.as_view(), name="transfers"),
    path("manage/bikes/qr/", views.BikeLabelsView.as_view(), name="bike_labels"),
    path("manage/bikes/", views.BikeListView.as_view(), name="bike_list"),
    path("manage/bikes/new/", views.BikeCreateView.as_view(), name="bike_create"),
    path("manage/bikes/<int:pk>/edit/", views.BikeUpdateView.as_view(), name="bike_edit"),
    path("manage/bikes/<int:pk>/delete/", views.BikeDeleteView.as_view(), name="bike_delete"),
    path("manage/bikes/<int:pk>/status/", views.BikeStatusUpdateView.as_view(), name="bike_status"),
]
