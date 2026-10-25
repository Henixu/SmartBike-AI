from django.contrib import admin
from django.urls import path

from apps.core.views import HomeView, health

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
]
