"""Authentication (US-09), profile (US-10) and user/role management (US-11)."""
import pytest
from django.contrib import admin
from django.urls import reverse

from .models import User

pytestmark = pytest.mark.django_db
PASSWORD = "x-Strong-pass-1"


def make_user(username, role=User.Role.CUSTOMER, **extra):
    return User.objects.create_user(username, f"{username}@example.com", PASSWORD, role=role, **extra)


def signup_data(**overrides):
    data = {"username": "amira", "email": "Amira@Example.com", "first_name": "Amira", "last_name": "B",
            "phone_number": "+216 20 123 456", "password1": PASSWORD, "password2": PASSWORD}
    data.update(overrides)
    return data


# --- US-09: register, log in, log out -------------------------------------------

def test_signup_creates_a_logged_in_customer(client):
    response = client.post(reverse("accounts:signup"), signup_data())
    assert response.status_code == 302 and response.url == reverse("accounts:profile")
    user = User.objects.get(username="amira")
    assert user.role == User.Role.CUSTOMER and not user.is_staff
    assert user.email == "amira@example.com"  # normalised
    assert client.get(reverse("accounts:profile")).context["user"] == user


def test_signup_cannot_choose_its_role(client):
    client.post(reverse("accounts:signup"), signup_data(role="ADMIN", is_staff="on", is_superuser="on"))
    user = User.objects.get(username="amira")
    assert user.role == User.Role.CUSTOMER and not user.is_staff and not user.is_superuser


def test_signup_rejects_duplicate_email_whatever_the_case(client):
    User.objects.create_user("first", "amira@example.com", PASSWORD)
    response = client.post(reverse("accounts:signup"), signup_data(email="AMIRA@example.com"))
    assert response.status_code == 200
    assert "email" in response.context["form"].errors
    assert not User.objects.filter(username="amira").exists()


@pytest.mark.parametrize("field, value", [("password2", "different-Pass-9"), ("password1", "123"),
                                          ("phone_number", "call me")])
def test_signup_validates_input(client, field, value):
    data = signup_data(**{field: value})
    if field == "password1":
        data["password2"] = value
    response = client.post(reverse("accounts:signup"), data)
    assert response.status_code == 200 and response.context["form"].errors
    assert not User.objects.filter(username="amira").exists()


def test_login_and_logout(client):
    make_user("amira")
    response = client.post(reverse("accounts:login"), {"username": "amira", "password": PASSWORD})
    assert response.status_code == 302 and response.url == reverse("home")
    assert "_auth_user_id" in client.session

    assert client.get(reverse("accounts:logout")).status_code == 405  # a link can't log you out
    response = client.post(reverse("accounts:logout"))
    assert response.status_code == 302 and "_auth_user_id" not in client.session


def test_login_rejects_wrong_password(client):
    make_user("amira")
    response = client.post(reverse("accounts:login"), {"username": "amira", "password": "wrong"})
    assert response.status_code == 200 and response.context["form"].non_field_errors()


def test_inactive_user_cannot_log_in(client):
    make_user("amira", is_active=False)
    client.post(reverse("accounts:login"), {"username": "amira", "password": PASSWORD})
    assert "_auth_user_id" not in client.session


def test_login_redirects_to_the_requested_page(client):
    make_user("amira")
    response = client.post(reverse("accounts:login") + "?next=/accounts/profile/edit/",
                           {"username": "amira", "password": PASSWORD, "next": "/accounts/profile/edit/"})
    assert response.url == "/accounts/profile/edit/"


def test_pages_render_for_visitors(client):
    for name in ("home", "accounts:signup", "accounts:login"):
        assert client.get(reverse(name)).status_code == 200, name


# --- US-10: profile ----------------------------------------------------------------

@pytest.mark.parametrize("name", ["accounts:profile", "accounts:profile_edit", "accounts:password_change"])
def test_profile_pages_require_login(client, name):
    response = client.get(reverse(name))
    assert response.status_code == 302 and response.url.startswith(reverse("accounts:login"))


def test_customer_updates_profile(client):
    user = make_user("amira")
    client.force_login(user)
    assert client.get(reverse("accounts:profile")).status_code == 200
    response = client.post(reverse("accounts:profile_edit"), {
        "first_name": "Amira", "last_name": "Ben Ali", "email": "new@example.com", "phone_number": "+21698765432",
        "role": "ADMIN", "username": "hacker",  # not editable: ignored
    })
    assert response.status_code == 302
    user.refresh_from_db()
    assert (user.last_name, user.email, user.phone_number) == ("Ben Ali", "new@example.com", "+21698765432")
    assert user.username == "amira" and user.role == User.Role.CUSTOMER


def test_profile_email_must_stay_unique(client):
    make_user("other")
    client.force_login(make_user("amira"))
    response = client.post(reverse("accounts:profile_edit"), {"email": "OTHER@example.com", "first_name": "",
                                                               "last_name": "", "phone_number": ""})
    assert response.status_code == 200 and "email" in response.context["form"].errors


def test_customer_changes_password_and_stays_logged_in(client):
    user = make_user("amira")
    client.force_login(user)
    response = client.post(reverse("accounts:password_change"), {
        "old_password": PASSWORD, "new_password1": "an0ther-Strong-pass", "new_password2": "an0ther-Strong-pass"})
    assert response.status_code == 302
    user.refresh_from_db()
    assert user.check_password("an0ther-Strong-pass")
    assert client.get(reverse("accounts:profile")).status_code == 200


# --- US-11: users and roles ----------------------------------------------------------

def test_role_controls_admin_access():
    admin_user, customer = make_user("boss", role=User.Role.ADMIN), make_user("rider")
    assert admin_user.is_staff and not customer.is_staff
    assert admin_user.has_perm("fleet.change_bike") and admin_user.has_perm("accounts.change_user")
    assert not customer.has_perm("fleet.change_bike")
    # Django's own security settings stay with superusers.
    assert not admin_user.has_perm("auth.change_group")


def test_demoting_an_admin_removes_admin_access():
    user = make_user("boss", role=User.Role.ADMIN)
    user.role = User.Role.CUSTOMER
    user.save()
    assert not user.is_staff and not user.has_perm("fleet.change_bike")


def test_deactivated_admin_loses_permissions():
    user = make_user("boss", role=User.Role.ADMIN, is_active=False)
    assert not user.has_perm("fleet.change_bike")


def test_admin_role_manages_users_in_django_admin(client):
    boss = make_user("boss", role=User.Role.ADMIN)
    rider = make_user("rider")
    client.force_login(boss)
    assert client.get(reverse("admin:index")).status_code == 200
    assert client.get(reverse("admin:accounts_user_changelist")).status_code == 200
    assert client.get(reverse("admin:accounts_user_change", args=[rider.pk])).status_code == 200
    assert client.get(reverse("admin:fleet_bike_changelist")).status_code == 200
    assert client.get(reverse("admin:auth_group_changelist")).status_code == 403


def test_admin_role_cannot_grant_superuser_or_touch_superusers(rf):
    boss = make_user("boss", role=User.Role.ADMIN)
    root = User.objects.create_superuser("root", "root@example.com", PASSWORD)
    model_admin = admin.site._registry[User]
    request = rf.get("/")
    request.user = boss
    assert {"is_superuser", "groups", "user_permissions", "is_staff"} <= set(model_admin.get_readonly_fields(request))
    assert not model_admin.has_change_permission(request, root)
    assert not model_admin.has_delete_permission(request, root)
    # On their own account: no self-demotion or self-deactivation.
    assert {"role", "is_active"} <= set(model_admin.get_readonly_fields(request, boss))


def test_role_actions_skip_own_account_and_superusers(client):
    boss = make_user("boss", role=User.Role.ADMIN)
    rider, other_admin = make_user("rider"), make_user("helper", role=User.Role.ADMIN)
    root = User.objects.create_superuser("root", "root@example.com", PASSWORD)
    client.force_login(boss)
    url = reverse("admin:accounts_user_changelist")
    ids = [str(u.pk) for u in (boss, rider, other_admin, root)]

    client.post(url, {"action": "make_administrator", "_selected_action": [str(rider.pk)]})
    client.post(url, {"action": "make_customer", "_selected_action": [str(other_admin.pk), str(boss.pk)]})
    client.post(url, {"action": "deactivate", "_selected_action": ids})

    for user in (boss, rider, other_admin, root):
        user.refresh_from_db()
    assert rider.role == User.Role.ADMIN and rider.is_staff and not rider.is_active
    assert other_admin.role == User.Role.CUSTOMER and not other_admin.is_staff
    assert boss.role == User.Role.ADMIN and boss.is_active      # own account untouched
    assert root.is_superuser and root.is_active                 # superuser untouched


# --- Login with username or email ---------------------------------------------------

@pytest.mark.parametrize("identifier", ["amira", "amira@example.com", "  AMIRA@Example.com "])
def test_login_accepts_username_or_email(client, identifier):
    make_user("amira")
    response = client.post(reverse("accounts:login"), {"username": identifier, "password": PASSWORD})
    assert response.status_code == 302 and "_auth_user_id" in client.session


def test_login_with_email_still_checks_the_password(client):
    make_user("amira")
    response = client.post(reverse("accounts:login"), {"username": "amira@example.com", "password": "wrong"})
    assert "_auth_user_id" not in client.session
    assert "Incorrect username/email or password" in response.content.decode()


def test_login_form_says_email_is_accepted(client):
    assert "Username or email" in client.get(reverse("accounts:login")).content.decode()


def test_admin_login_accepts_email(client):
    make_user("boss", role=User.Role.ADMIN)
    client.post(reverse("admin:login"), {"username": "boss@example.com", "password": PASSWORD, "next": "/admin/"})
    assert client.get(reverse("admin:index")).status_code == 200


def test_signup_rejects_username_that_looks_like_an_email(client):
    response = client.post(reverse("accounts:signup"), signup_data(username="amira@mail.com"))
    assert response.status_code == 200 and "username" in response.context["form"].errors
