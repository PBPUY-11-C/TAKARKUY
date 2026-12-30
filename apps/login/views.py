from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.utils.cache import patch_cache_control
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods
from rest_framework.authtoken.models import Token

from .forms import AccountDetailsForm, PreferenceForm, SignUpForm
from .models import UserProfile
from .preferences import preferences_for, profile_for


def landing_menu():
    """Resep halal aktif beserta harga satu porsi, dikelompokkan per waktu makan untuk landing page."""
    from apps.catalog.models import Recipe
    from apps.recipe.services import recipe_costs

    recipes = Recipe.objects.filter(
        is_active=True, is_plannable=True, recipetag__tag="halal"
    ).distinct()
    names = {recipe.pk: (recipe.meal_type, recipe.name) for recipe in recipes}
    menu = {}
    for code, cost in recipe_costs(1, set(names)).items():
        meal, name = names[code]
        menu.setdefault(meal, []).append([round(cost), name])
    for items in menu.values():
        items.sort()
    return menu


def landing_view(request):
    """Landing page untuk tamu (user login dialihkan); menu contoh di-cache selama satu jam."""
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    from apps.catalog.models import Recipe

    return render(request, "landing.html", {
        "landing_menu": cache.get_or_set("landing-menu", landing_menu, 3600),
        "recipe_count": Recipe.objects.filter(is_active=True, is_plannable=True).count(),
    })


@require_http_methods(["GET", "POST"])
def signup_view(request):
    """Daftar akun baru beserta profil dan preferensi dalam satu transaksi, lalu login otomatis;
    parameter next hanya dipakai bila mengarah ke host yang sama."""
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    form = SignUpForm(request.POST if request.method == "POST" else None)
    next_url = request.POST.get("next") or request.GET.get("next", "")
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = ""
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                profile_for(user)
                preferences_for(user)
        except IntegrityError:
            form.add_error(None, "Username atau email sudah terdaftar. Cek lagi, ya.")
        else:
            login(request, user)
            return redirect(next_url or settings.LOGIN_REDIRECT_URL)
    return render(request, "login/signup.html", {"form": form, "next": next_url})


class AccountLoginView(LoginView):
    """Halaman login dengan opsi "ingat saya"."""

    template_name = "login/login.html"

    def form_valid(self, form):
        """Login lalu atur umur session: default bila "ingat saya" dicentang, selain itu habis saat
        browser ditutup."""
        response = super().form_valid(form)
        self.request.session.set_expiry(None if self.request.POST.get("remember_me") else 0)
        return response


@login_required
@require_http_methods(["GET", "POST"])
def profile_view(request):
    """Tampilkan dan simpan detail akun; baris user dan profil dikunci, version dicek (409 bila
    berubah di tab lain), dan ganti email wajib kata sandi saat ini."""
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    account = AccountDetailsForm(
        user=request.user,
        initial={
            "full_name": request.user.get_full_name() or request.user.username,
            "username": request.user.username,
            "email": request.user.email,
            "version": profile.version,
        },
    )
    status, error = 200, None
    if request.method == "POST":
        if request.POST.get("action") != "account":
            status, error = 400, "Aksi tidak valid."
        else:
            account = AccountDetailsForm(request.POST, user=request.user)
            if account.is_valid():
                try:
                    with transaction.atomic():
                        locked = get_user_model().objects.select_for_update().get(pk=request.user.pk)
                        current = UserProfile.objects.select_for_update().get(pk=profile.pk)
                        if current.version != account.cleaned_data["version"]:
                            raise ValueError("Profilmu baru saja diubah dari perangkat lain. Muat ulang dulu, ya.")
                        data = account.cleaned_data
                        if data["email"] != locked.email and not locked.check_password(
                            data["current_password"]
                        ):
                            raise ValueError("Kata sandi saat ini tidak cocok.")
                        first, _, last = " ".join(data["full_name"].split()).partition(" ")
                        locked.first_name, locked.last_name = first, last
                        locked.username, locked.email = data["username"], data["email"]
                        locked.save(update_fields=["first_name", "last_name", "username", "email"])
                        current.avatar = data["avatar"]
                        current.version += 1
                        current.save(update_fields=["version", "avatar"])
                    messages.success(request, "Perubahan tersimpan.")
                    return redirect("login:show_profile")
                except IntegrityError:
                    account.add_error(None, "Username atau email sudah dipakai. Periksa kembali.")
                    status = 400
                except ValueError as exc:
                    account.add_error(None, str(exc))
                    status = 409
            else:
                status = 400
    response = render(
        request, "login/profile.html", {"account_form": account, "error": error}, status=status
    )
    patch_cache_control(response, private=True, no_store=True)
    return response


@login_required
@require_http_methods(["GET", "POST"])
def food_preferences_view(request):
    """Tampilkan dan simpan preferensi makan dengan cek version (409 bila bentrok);
    halal_only selalu disetel True saat menyimpan."""
    profile = profile_for(request.user)
    food = preferences_for(request.user)
    form = PreferenceForm(
        request.POST if request.method == "POST" else None,
        initial={
            "targets": food.targets,
            "meal_types": food.meal_types,
            "servings": food.servings,
            "allergens": food.allergens,
            "avoided_ingredients": food.avoided_ingredients.all(),
            "version": profile.version,
        },
    )
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    locked = get_user_model().objects.select_for_update().get(pk=request.user.pk)
                    current = UserProfile.objects.select_for_update().get(pk=profile.pk)
                    if current.version != form.cleaned_data["version"]:
                        raise ValueError("Profilmu baru saja diubah dari perangkat lain. Muat ulang dulu, ya.")
                    food = preferences_for(locked)
                    for field in ("targets", "meal_types", "servings", "allergens"):
                        setattr(food, field, form.cleaned_data[field])
                    food.halal_only = True
                    food.save()
                    food.avoided_ingredients.set(form.cleaned_data["avoided_ingredients"])
                    current.version += 1
                    current.save(update_fields=["version"])
                messages.success(request, "Perubahan tersimpan.")
                return redirect("login:food_preferences")
            except IntegrityError:
                form.add_error(None, "Preferensi gagal disimpan. Muat ulang lalu coba lagi, ya.")
                status = 400
            except ValueError as exc:
                form.add_error(None, str(exc))
                status = 409
        else:
            status = 400
    response = render(
        request, "login/food_preferences.html", {"preference_form": form}, status=status
    )
    patch_cache_control(response, private=True, no_store=True)
    return response


@login_required
@require_http_methods(["GET", "POST"])
def password_change_view(request):
    """Ganti kata sandi dengan baris user terkunci, naikkan version profil, dan pertahankan session
    aktif lewat update_session_auth_hash; perangkat lain, termasuk aplikasi mobile, harus masuk lagi."""
    form = PasswordChangeForm(request.user)
    status = 200
    if request.method == "POST":
        with transaction.atomic():
            locked = get_user_model().objects.select_for_update().get(pk=request.user.pk)
            form = PasswordChangeForm(locked, request.POST)
            if form.is_valid():
                user = form.save()
                profile, _ = UserProfile.objects.select_for_update().get_or_create(user=locked)
                profile.version += 1
                profile.save(update_fields=["version"])
                Token.objects.filter(user=user).delete()
            else:
                status = 400
        if status == 200:
            update_session_auth_hash(request, user)
            messages.success(request, "Kata sandi berhasil diperbarui.")
            return redirect("login:show_profile")
    response = render(request, "login/password_change.html", {"password_form": form}, status=status)
    patch_cache_control(response, private=True, no_store=True)
    return response
