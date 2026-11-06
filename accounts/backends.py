from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class UsernameOrEmailBackend(ModelBackend):
    """Log in with the username or the email address (email is case-insensitive).

    Used by the website login and by Django Admin.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        if username is None:
            username = kwargs.get(User.USERNAME_FIELD)
        if not username or password is None:
            return None
        identifier = username.strip()
        candidates = User._default_manager.filter(Q(username=identifier) | Q(email__iexact=identifier))
        for user in candidates:
            if user.check_password(password) and self.user_can_authenticate(user):
                return user
        if not candidates:
            # Hash anyway so "unknown account" and "wrong password" take the same time.
            User().set_password(password)
        return None
