from django.contrib.auth.models import AbstractUser
from django.db import models

# Apps whose data platform administrators manage in Django Admin.
SMARTBIKE_APPS = {"accounts", "fleet", "rentals", "intelligence"}


class User(AbstractUser):
    """Platform user. Access to the platform follows ``role``:

    - CUSTOMER: uses the website only.
    - ADMIN: also opens Django Admin and has every permission on the SmartBike
      apps (users, fleet, rentals, predictions). It does not grant Django's own
      settings (groups, raw permissions): that stays with superusers.
    """

    class Role(models.TextChoices):
        CUSTOMER = "CUSTOMER", "Customer"
        ADMIN = "ADMIN", "Administrator"

    email = models.EmailField("email address", unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CUSTOMER, db_index=True)
    phone_number = models.CharField(max_length=20, blank=True)

    REQUIRED_FIELDS = ["email"]

    @property
    def initials(self) -> str:
        """Two letters for avatars: first + last name, otherwise the username."""
        letters = (self.first_name[:1] + self.last_name[:1]) or self.username[:2]
        return letters.upper()

    @property
    def is_platform_admin(self) -> bool:
        return self.role == self.Role.ADMIN or self.is_superuser

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.role = self.Role.ADMIN
        # The role is the single source of truth for admin access.
        self.is_staff = self.role == self.Role.ADMIN
        if self.email:
            self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def has_perm(self, perm, obj=None):
        if self.is_active and self.role == self.Role.ADMIN and perm.split(".", 1)[0] in SMARTBIKE_APPS:
            return True
        return super().has_perm(perm, obj)

    def has_module_perms(self, app_label):
        if self.is_active and self.role == self.Role.ADMIN and app_label in SMARTBIKE_APPS:
            return True
        return super().has_module_perms(app_label)
