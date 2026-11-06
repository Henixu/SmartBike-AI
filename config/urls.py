from django.contrib import admin
from django.urls import include, path

from .views import HomeView, health

admin.site.site_header = "SmartBike AI administration"
admin.site.site_title = "SmartBike AI admin"
admin.site.index_title = "Manage stations, bikes, rentals and predictions"

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("accounts/", include("accounts.urls")),
    path("fleet/", include("fleet.urls")),
    path("rentals/", include("rentals.urls")),
    path("intelligence/", include("intelligence.urls")),
]
