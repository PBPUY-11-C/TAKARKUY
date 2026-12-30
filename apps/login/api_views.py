"""Endpoint REST Modul 3 untuk autentikasi token, profil, dan preferensi makanan."""

from functools import wraps

from django.contrib.auth import HASH_SESSION_KEY, get_user_model, update_session_auth_hash
from django.contrib.auth import logout as django_logout
from django.contrib.auth.forms import PasswordChangeForm
from django.db import IntegrityError, transaction
from django.utils.cache import patch_cache_control
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from config.api_auth import create_mobile_token
from config.api_schema import api_schema

from .forms import AccountDetailsForm, EmailOrUsernameAuthenticationForm, PreferenceForm, SignUpForm
from .models import UserProfile
from .preferences import preferences_for, profile_for
from .rate_limits import AuthLimited, reserve_auth_attempt
from .serializers import (
    LoggedInSerializer,
    LoginSerializer,
    PasswordChangeSerializer,
    PreferencesUpdateSerializer,
    ProfileSerializer,
    ProfileUpdateSerializer,
    RegisteredSerializer,
    RegisterSerializer,
    StatusMessageSerializer,
)

CONFLICT_MESSAGE = "Profil berubah di perangkat lain. Muat ulang sebelum menyimpan."
INVALID_BODY = "Format data tidak valid."


def private(view):
    """Menandai respons agar tidak di-cache karena berisi data akun."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        """Menjalankan view lalu memasang Cache-Control private, no-store."""
        response = view(request, *args, **kwargs)
        patch_cache_control(response, private=True, no_store=True)
        return response

    return wrapped


def first_error(form):
    """Pesan error pertama dari form, untuk ditampilkan langsung di aplikasi."""
    return next(iter(form.errors.values()))[0]


def form_errors(form):
    """Respons 400 berisi error pertama dan error per field, sama seperti API planner."""
    return Response(
        {"error": first_error(form), "fields": form.errors.get_json_data()},
        status=status.HTTP_400_BAD_REQUEST,
    )


def invalid_body():
    """Respons 400 untuk body yang bukan objek (misalnya list JSON)."""
    return Response({"error": INVALID_BODY}, status=status.HTTP_400_BAD_REQUEST)


def profile_response(user_pk):
    """Profil terbaru user dari database, termasuk preferensi makan."""
    user = get_user_model().objects.get(pk=user_pk)
    profile_for(user)
    preferences_for(user)
    return Response(ProfileSerializer(user).data)


@api_schema({200: LoggedInSerializer}, 400, 401, 429, public=True, request=LoginSerializer)
@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request):
    """Login email/username dan terbitkan token khusus perangkat ini untuk aplikasi mobile."""
    if not isinstance(request.data, dict):
        return Response({"status": False, "message": INVALID_BODY}, status=status.HTTP_400_BAD_REQUEST)
    form = EmailOrUsernameAuthenticationForm(request, data=request.data)
    if not form.is_valid():
        incomplete = "username" in form.errors or "password" in form.errors
        return Response(
            {"status": False, "message": first_error(form)},
            status=status.HTTP_400_BAD_REQUEST if incomplete else status.HTTP_401_UNAUTHORIZED,
        )
    user = form.get_user()
    return Response({
        "status": True,
        "username": user.username,
        "token": create_mobile_token(user),
        "message": "Berhasil masuk.",
    })


@api_schema({204: None}, request=None)
@api_view(["POST"])
def logout_view(request):
    """Cabut token perangkat ini atau akhiri sesi web yang sedang digunakan."""
    if request.auth is not None:
        request.auth.delete()
    else:
        django_logout(request)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_schema({201: RegisteredSerializer}, 400, 429, public=True, request=RegisterSerializer)
@api_view(["POST"])
@permission_classes([AllowAny])
def register_view(request):
    """Daftar akun baru beserta profil dan preferensi dalam satu transaksi (body JSON), tanpa login
    otomatis; aplikasi lanjut ke endpoint login."""
    if not isinstance(request.data, dict):
        return Response({"status": False, "message": INVALID_BODY}, status=status.HTTP_400_BAD_REQUEST)
    form = SignUpForm(request.data)
    if form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                profile_for(user)
                preferences_for(user)
        except IntegrityError:
            form.add_error(None, "Username atau email sudah terdaftar. Cek lagi, ya.")
        else:
            return Response(
                {"status": True, "username": user.username, "message": "Akun berhasil dibuat! Yuk, masuk sekarang."},
                status=status.HTTP_201_CREATED,
            )
    return Response(
        {"status": False, "message": first_error(form), "fields": form.errors.get_json_data()},
        status=status.HTTP_400_BAD_REQUEST,
    )


@api_schema({200: ProfileSerializer}, methods=["GET"])
@api_schema({200: ProfileSerializer}, 400, 409, methods=["PATCH"], request=ProfileUpdateSerializer)
@api_view(["GET", "PATCH"])
@private
def profile_view(request):
    """GET detail akun dan preferensi makan (`version` dipakai saat menyimpan); PATCH mengubah profil."""
    if request.method == "PATCH":
        return update_profile(request)
    return profile_response(request.user.pk)


@api_schema({200: ProfileSerializer}, 400, 409, request=ProfileUpdateSerializer, deprecated=True)
@api_view(["POST"])
@private
def profile_update(request):
    """Rute lama (deprecated) untuk APK versi awal: setara `PATCH /api/auth/profile/`."""
    return update_profile(request)


@api_schema({200: ProfileSerializer}, 400, 409, request=PreferencesUpdateSerializer)
@api_view(["PATCH"])
@private
def preferences_view(request):
    """Mengubah preferensi makan (setara rute lama `POST /api/auth/preferences/update/`)."""
    return update_preferences(request)


def update_profile(request):
    """Simpan nama, username, email, dan avatar; baris user dan profil dikunci, version dicek (409 bila
    berubah di perangkat lain), dan ganti email wajib `current_password`."""
    if not isinstance(request.data, dict):
        return invalid_body()
    profile = profile_for(request.user)
    form = AccountDetailsForm(request.data, user=request.user)
    if not form.is_valid():
        return form_errors(form)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            locked = get_user_model().objects.select_for_update().get(pk=request.user.pk)
            current = UserProfile.objects.select_for_update().get(pk=profile.pk)
            if current.version != data["version"]:
                return Response({"error": CONFLICT_MESSAGE}, status=status.HTTP_409_CONFLICT)
            # Cek ulang di dalam kunci: email bisa berubah di perangkat lain setelah form divalidasi.
            if data["email"] != locked.email and not locked.check_password(data["current_password"]):
                return Response({"error": "Kata sandi saat ini tidak cocok."}, status=status.HTTP_409_CONFLICT)
            first, _, last = " ".join(data["full_name"].split()).partition(" ")
            locked.first_name, locked.last_name = first, last
            locked.username, locked.email = data["username"], data["email"]
            locked.save(update_fields=["first_name", "last_name", "username", "email"])
            current.avatar = data["avatar"]
            current.version += 1
            current.save(update_fields=["version", "avatar"])
    except IntegrityError:
        return Response(
            {"error": "Username atau email sudah dipakai. Periksa kembali."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return profile_response(request.user.pk)


@api_schema(
    {200: ProfileSerializer}, 400, 409, request=PreferencesUpdateSerializer, deprecated=True
)
@api_view(["POST"])
@private
def preferences_update(request):
    """Rute lama (deprecated) untuk APK versi awal: setara `PATCH /api/auth/preferences/`."""
    return update_preferences(request)


def update_preferences(request):
    """Simpan preferensi makan dengan cek version (409 bila bentrok); halal_only selalu True seperti web.
    `avoided_ingredients` berisi kode bahan (maksimal 10)."""
    if not isinstance(request.data, dict):
        return invalid_body()
    profile = profile_for(request.user)
    form = PreferenceForm(request.data)
    if not form.is_valid():
        return form_errors(form)
    try:
        with transaction.atomic():
            locked = get_user_model().objects.select_for_update().get(pk=request.user.pk)
            current = UserProfile.objects.select_for_update().get(pk=profile.pk)
            if current.version != form.cleaned_data["version"]:
                return Response({"error": CONFLICT_MESSAGE}, status=status.HTTP_409_CONFLICT)
            food = preferences_for(locked)
            for field in ("targets", "meal_types", "servings", "allergens"):
                setattr(food, field, form.cleaned_data[field])
            food.halal_only = True
            food.save()
            food.avoided_ingredients.set(form.cleaned_data["avoided_ingredients"])
            current.version += 1
            current.save(update_fields=["version"])
    except IntegrityError:
        return Response(
            {"error": "Preferensi gagal disimpan. Muat ulang lalu coba lagi, ya."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return profile_response(request.user.pk)


@api_schema({200: StatusMessageSerializer}, 400, 429, request=PasswordChangeSerializer)
@api_view(["POST"])
@private
def password_change(request):
    """Ganti kata sandi (old_password, new_password1, new_password2) dengan baris user terkunci,
    naikkan version profil, dan keluarkan semua perangkat selain yang dipakai sekarang."""
    if getattr(request._request, "_auth_rate_limited_account", None) != request.user.pk:
        try:
            reserve_auth_attempt(request._request, "password", f"account:{request.user.pk}")
        except AuthLimited as error:
            response = Response(
                {"status": False, "message": str(error), "retry_after": error.retry_after},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
            response["Retry-After"] = str(error.retry_after)
            return response
    if not isinstance(request.data, dict):
        return invalid_body()
    with transaction.atomic():
        locked = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        form = PasswordChangeForm(locked, request.data)
        if not form.is_valid():
            return form_errors(form)
        user = form.save()
        profile = UserProfile.objects.select_for_update().get_or_create(user=locked)[0]
        profile.version += 1
        profile.save(update_fields=["version"])
        Token.objects.filter(user=user).delete()
    if request.auth is None:
        update_session_auth_hash(request, user)
    elif not isinstance(request.auth, Token):
        request.auth[HASH_SESSION_KEY] = user.get_session_auth_hash()
        request.auth.save()
    return Response({"status": True, "message": "Kata sandi berhasil diperbarui."})
