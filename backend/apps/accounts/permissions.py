from rest_framework.permissions import BasePermission


class IsPlatformAdmin(BasePermission):
    """Allows access only to administrators (BE-14)."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_platform_admin)
