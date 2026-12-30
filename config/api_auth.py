"""Autentikasi token untuk API aplikasi mobile."""

from types import SimpleNamespace

from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user
from django.contrib.sessions.backends.db import SessionStore
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated

MOBILE_SESSION_AGE = 365 * 24 * 60 * 60


def create_mobile_token(user):
    """Token baru untuk satu perangkat: kunci session Django bertanda `mobile`, sehingga tiap HP bisa
    keluar sendiri dan semua token lama gugur saat kata sandi berganti."""
    session = SessionStore()
    session["mobile"] = True
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = user.backend
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.set_expiry(MOBILE_SESSION_AGE)
    session.save()
    return session.session_key


class MobileTokenAuthentication(TokenAuthentication):
    """Token per perangkat dengan respons unauthenticated 403 seragam."""

    def authenticate_credentials(self, key):
        """Mencocokkan token per perangkat; token DRF lama dari APK terpasang tetap diterima."""
        session = SessionStore(session_key=key)
        if session.get("mobile"):
            user = get_user(SimpleNamespace(session=session))
            if user.is_authenticated:
                return user, session
        return super().authenticate_credentials(key)

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except AuthenticationFailed as exc:
            raise NotAuthenticated("Token tidak valid atau sudah dicabut.", code="not_authenticated") from exc

    def authenticate_header(self, request):
        return None


class MobileTokenScheme(OpenApiAuthenticationExtension):
    """Skema header token untuk dokumentasi OpenAPI."""

    target_class = "config.api_auth.MobileTokenAuthentication"
    name = "mobileToken"

    def get_security_definition(self, auto_schema):
        return {"type": "apiKey", "in": "header", "name": "Authorization", "description": "Token <token>"}
