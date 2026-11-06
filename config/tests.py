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
