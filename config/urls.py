from django.contrib import admin
from django.urls import include, path

from .views import HomeView, health

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("accounts/", include("accounts.urls")),
    path("fleet/", include("fleet.urls")),
    path("rentals/", include("rentals.urls")),
    path("intelligence/", include("intelligence.urls")),
]
