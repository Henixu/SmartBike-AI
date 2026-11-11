from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from rest_framework.permissions import BasePermission


class IsPlatformAdmin(BasePermission):
    """Allows access only to administrators (BE-14)."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_platform_admin)


class PlatformAdminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Website pages for administrators: visitors are sent to log in, customers get a 403 page."""

    def test_func(self):
        return self.request.user.is_platform_admin
