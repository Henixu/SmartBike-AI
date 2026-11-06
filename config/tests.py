"""Site-wide checks: every model is manageable in Django Admin (US-08)."""
import pytest
from django.apps import apps
from django.contrib import admin
from django.urls import reverse

from accounts.models import User

pytestmark = pytest.mark.django_db

SMARTBIKE_APPS = ["accounts", "fleet", "rentals", "intelligence"]


def test_every_smartbike_model_is_registered_in_admin():
    for app in SMARTBIKE_APPS:
        for model in apps.get_app_config(app).get_models():
            assert admin.site.is_registered(model), f"{model.__name__} is missing from Django Admin"


def test_admin_pages_open_for_an_administrator(client, rf):
    boss = User.objects.create_superuser("boss", "boss@example.com", "x-Strong-pass-1")
    client.force_login(boss)
    request = rf.get("/admin/")
    request.user = boss
    for model, model_admin in admin.site._registry.items():
        if model._meta.app_label not in SMARTBIKE_APPS:
            continue
        info = (model._meta.app_label, model._meta.model_name)
        assert client.get(reverse("admin:%s_%s_changelist" % info)).status_code == 200, info
        # Read-only models (demand predictions) have no add page on purpose.
        expected = 200 if model_admin.has_add_permission(request) else 403
        assert client.get(reverse("admin:%s_%s_add" % info)).status_code == expected, info


def test_customers_cannot_open_admin(client):
    client.force_login(User.objects.create_user("rider", "rider@example.com", "x-Strong-pass-1"))
    response = client.get(reverse("admin:fleet_bike_changelist"))
    assert response.status_code == 302 and "/admin/login/" in response.url


# --- Pages (UI) ---------------------------------------------------------------------

def test_home_shows_real_demand_profile_and_commute_peaks(client):
    response = client.get(reverse("home"))
    assert response.status_code == 200
    bars = response.context["hourly_demand"]
    assert len(bars) == 24
    assert [bar["hour"] for bar in bars if bar["peak"]] == [8, 17]  # morning and evening rush
    assert response.context["model_scores"]["rmsle"] < 0.4


def test_home_counts_only_active_stations_and_available_bikes(client):
    from fleet.models import Bike, Station

    station = Station.objects.create(name="Central", latitude=36.8, longitude=10.18, capacity=10)
    Station.objects.create(name="Closed", latitude=36.8, longitude=10.19, capacity=10, is_active=False)
    Bike.objects.create(code="SB-1", station=station)
    Bike.objects.create(code="SB-2", station=station, status=Bike.Status.MAINTENANCE)
    context = client.get(reverse("home")).context
    assert (context["active_stations"], context["available_bikes"]) == (1, 1)


def test_unknown_page_uses_the_branded_404(client):
    response = client.get("/this-page-does-not-exist/")
    assert response.status_code == 404
    assert b"This page took a wrong turn" in response.content
