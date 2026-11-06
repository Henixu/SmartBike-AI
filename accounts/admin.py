"""User and role management in Django Admin (US-11).

Platform administrators (role ADMIN) manage users and roles here. Safeguards:
- ``is_staff`` follows the role and can't be edited by hand.
- Only superusers can edit superusers, or grant superuser status, groups or raw permissions.
- Nobody can demote or deactivate their own account (no accidental lock-out).
"""
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class SmartBikeUserAdmin(UserAdmin):
    list_display = ("username", "email", "first_name", "last_name", "role", "is_active", "last_login", "date_joined")
    list_filter = ("role", "is_active", "is_superuser")
    search_fields = ("username", "email", "first_name", "last_name", "phone_number")
    ordering = ("-date_joined",)
    actions = ["make_administrator", "make_customer", "deactivate", "activate"]

    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "email", "phone_number")}),
        ("Access", {"fields": ("role", "is_active", "is_staff", "is_superuser"),
                    "description": "Administrators can open this admin and manage all SmartBike data. "
                                   "Staff status follows the role automatically."}),
        ("Advanced permissions (superusers only)", {"classes": ("collapse",),
                                                    "fields": ("groups", "user_permissions")}),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",),
                "fields": ("username", "email", "role", "password1", "password2")}),
    )

    def get_readonly_fields(self, request, obj=None):
        readonly = ["is_staff", "last_login", "date_joined"]
        if not request.user.is_superuser:
            readonly += ["is_superuser", "groups", "user_permissions"]
        if obj is not None and obj.pk == request.user.pk:
            readonly += ["role", "is_active"]  # no self-demotion / self-lock-out
        return readonly

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and (obj.pk == request.user.pk or (obj.is_superuser and not request.user.is_superuser)):
            return False
        return super().has_delete_permission(request, obj)

    def _change_users(self, request, queryset, verb, **changes):
        """Apply changes one by one (so ``User.save`` keeps is_staff in sync), skipping protected accounts."""
        changed, skipped = 0, 0
        for user in queryset:
            if user.pk == request.user.pk or (user.is_superuser and not request.user.is_superuser):
                skipped += 1
                continue
            for field, value in changes.items():
                setattr(user, field, value)
            user.save()
            changed += 1
        self.message_user(request, f"{changed} user(s) {verb}.")
        if skipped:
            self.message_user(request, f"{skipped} user(s) skipped: your own account or a superuser.",
                              level=messages.WARNING)

    @admin.action(description="Make selected users administrators")
    def make_administrator(self, request, queryset):
        self._change_users(request, queryset, "made administrators", role=User.Role.ADMIN)

    @admin.action(description="Make selected users customers")
    def make_customer(self, request, queryset):
        self._change_users(request, queryset.filter(is_superuser=False), "made customers", role=User.Role.CUSTOMER)

    @admin.action(description="Deactivate selected users (they can no longer log in)")
    def deactivate(self, request, queryset):
        self._change_users(request, queryset, "deactivated", is_active=False)

    @admin.action(description="Reactivate selected users")
    def activate(self, request, queryset):
        self._change_users(request, queryset, "reactivated", is_active=True)
