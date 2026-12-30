import re

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from apps.catalog.models import Ingredient
from apps.planner.forms import PlannerForm

from .avatars import AVATAR_CHOICES
from .choices import ALLERGEN_CHOICES


def clean_username(value, *, user=None):
    """Validasi format username (3-30 karakter, tanpa @) lalu jadikan huruf kecil; username lama
    milik user boleh tetap, tapi tidak boleh bentrok dengan akun lain tanpa membedakan huruf."""
    value = value.strip()
    if user is None or value != user.username:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", value):
            raise forms.ValidationError(
                "Username 3–30 karakter: huruf Latin, angka, titik, garis bawah atau tanda minus; tanpa @."
            )
        value = value.lower()
    users = get_user_model().objects.filter(username__iexact=value)
    if user is not None:
        users = users.exclude(pk=user.pk)
    if users.exists():
        raise forms.ValidationError("Username sudah dipakai.")
    return value


def clean_email(value, *, user=None):
    """Normalisasi email ke huruf kecil ASCII; tolak bila sudah dipakai sebagai email atau username
    akun lain, karena login menerima keduanya."""
    value = value.strip().lower()
    if not value.isascii():
        raise forms.ValidationError("Gunakan alamat email dengan huruf Latin/ASCII.")
    users = get_user_model().objects
    if user is not None:
        users = users.exclude(pk=user.pk)
    if users.filter(email__iexact=value).exists() or users.filter(username__iexact=value).exists():
        raise forms.ValidationError("Email ini sudah terdaftar. Coba masuk, ya.")
    return value


class SignUpForm(forms.Form):
    """Form pendaftaran akun: nama lengkap, username, email, dan kata sandi dua kali."""

    field_order = ["full_name", "username", "email", "password1", "password2"]

    username = forms.CharField(
        max_length=30,
        label="Username",
        widget=forms.TextInput(
            attrs={"autocomplete": "username", "placeholder": "Contoh: penakar_alfredo"}
        ),
    )
    full_name = forms.CharField(
        max_length=150,
        label="Nama lengkap",
        widget=forms.TextInput(
            attrs={
                "autocomplete": "name",
                "placeholder": "Nama lengkapmu",
            }
        ),
    )
    email = forms.EmailField(
        max_length=150,
        label="Alamat email",
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "contoh@email.com",
            }
        ),
    )
    password1 = forms.CharField(
        strip=False,
        label="Kata sandi",
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "new-password",
                "placeholder": "Buat kata sandi",
                "aria-describedby": "password-help",
            }
        ),
    )
    password2 = forms.CharField(
        strip=False,
        label="Konfirmasi kata sandi",
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "new-password",
                "placeholder": "Ketik ulang kata sandi",
            }
        ),
    )

    def clean_full_name(self):
        """Rapikan nama lengkap: spasi berlebih dipadatkan jadi satu."""
        return " ".join(self.cleaned_data["full_name"].split())

    def clean_email(self):
        """Validasi email baru lewat clean_email modul."""
        return clean_email(self.cleaned_data["email"])

    def clean_username(self):
        """Validasi username baru lewat clean_username modul."""
        return clean_username(self.cleaned_data["username"])

    def clean(self):
        """Pastikan kedua kata sandi sama, lalu jalankan validator kata sandi Django terhadap calon
        user agar aturan kemiripan dengan username/email/nama ikut dicek."""
        cleaned = super().clean()
        password = cleaned.get("password1")
        if password and cleaned.get("password2") and password != cleaned["password2"]:
            self.add_error("password2", "Konfirmasi kata sandi tidak cocok.")
        if password and cleaned.get("email"):
            first_name, _, last_name = cleaned.get("full_name", "").partition(" ")
            candidate = get_user_model()(
                username=cleaned.get("username", ""),
                email=cleaned["email"],
                first_name=first_name,
                last_name=last_name,
            )
            try:
                validate_password(password, user=candidate)
            except ValidationError as error:
                self.add_error("password1", error)
        return cleaned

    def save(self):
        """Buat user baru; nama lengkap dipecah di spasi pertama jadi first_name dan last_name."""
        if not self.is_valid():
            raise ValueError("Formulir pendaftaran belum valid.")
        first_name, _, last_name = self.cleaned_data["full_name"].partition(" ")
        return get_user_model().objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data["email"],
            password=self.cleaned_data["password1"],
            first_name=first_name,
            last_name=last_name,
        )


class EmailOrUsernameAuthenticationForm(AuthenticationForm):
    """Form login yang menerima email atau username, dengan pesan error berbahasa Indonesia."""

    error_messages = {
        "invalid_login": "Gagal masuk. Cek lagi username dan kata sandimu.",
        "inactive": "Akun ini dinonaktifkan.",
    }
    username = forms.CharField(
        label="Email atau username",
        widget=forms.TextInput(
            attrs={
                "autocomplete": "username",
                "placeholder": "Email atau username",
            }
        )
    )
    password = forms.CharField(
        strip=False,
        label="Kata sandi",
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "placeholder": "Kata sandi",
            }
        ),
    )

    def clean_username(self):
        """Buang spasi tepi; bila berupa email (ada @), jadikan huruf kecil."""
        identifier = self.cleaned_data["username"].strip()
        return identifier.lower() if "@" in identifier else identifier


class AccountDetailsForm(forms.Form):
    """Form ubah detail akun (avatar, nama, username, email) dengan field version untuk cek bentrok."""

    avatar = forms.ChoiceField(
        choices=AVATAR_CHOICES, required=False, label="Avatar", widget=forms.RadioSelect
    )
    full_name = forms.CharField(max_length=150, label="Nama lengkap")
    username = forms.CharField(max_length=150, label="Username")
    email = forms.EmailField(max_length=150, label="Email")
    current_password = forms.CharField(
        required=False,
        strip=False,
        label="Kata sandi saat ini (wajib untuk mengganti email)",
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def __init__(self, *args, user, **kwargs):
        """Simpan user yang diedit, pasang id "account-version" pada field version, isi avatar awal."""
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["version"].widget.attrs["id"] = "account-version"
        self.current_avatar = getattr(getattr(user, "userprofile", None), "avatar", "initials")
        self.fields["avatar"].initial = self.current_avatar

    def clean_avatar(self):
        """Bila avatar tidak dipilih, pertahankan avatar yang sedang dipakai."""
        return self.cleaned_data["avatar"] or self.current_avatar

    def clean_username(self):
        """Validasi username; username lama milik user sendiri tetap diterima."""
        return clean_username(self.cleaned_data["username"], user=self.user)

    def clean_email(self):
        """Validasi email; email lama milik user sendiri tetap diterima."""
        return clean_email(self.cleaned_data["email"], user=self.user)

    def clean(self):
        """Mengganti email mewajibkan kata sandi saat ini; kesalahannya menempel di field sandi."""
        data = super().clean()
        if data.get("email", self.user.email) != self.user.email:
            password = data.get("current_password", "")
            if not password:
                self.add_error(
                    "current_password", "Masukkan kata sandi saat ini untuk mengganti email."
                )
            elif not self.user.check_password(password):
                self.add_error("current_password", "Kata sandi saat ini salah.")
        return data


class IngredientChoiceField(forms.ModelMultipleChoiceField):
    """Pilihan banyak bahan yang labelnya hanya nama bahan."""

    def label_from_instance(self, ingredient):
        """Tampilkan nama bahan sebagai label pilihan."""
        return ingredient.name


class PreferenceForm(forms.Form):
    """Form preferensi makan: target, waktu makan, porsi, alergi, dan bahan yang dihindari."""

    def __init__(self, *args, **kwargs):
        """Pasang id "preference-version" pada field version tersembunyi."""
        super().__init__(*args, **kwargs)
        self.fields["version"].widget.attrs["id"] = "preference-version"

    targets = forms.MultipleChoiceField(
        choices=PlannerForm.TARGET_CHOICES,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "preference-chips"}),
        label="Target gizi",
    )
    meal_types = forms.MultipleChoiceField(
        choices=PlannerForm.MEAL_CHOICES,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "preference-chips"}),
        label="Waktu makan",
    )
    servings = forms.IntegerField(min_value=1, max_value=10, label="Jumlah orang")
    allergens = forms.MultipleChoiceField(
        choices=ALLERGEN_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "preference-chips"}),
        label="Alergi",
    )
    avoided_ingredients = IngredientChoiceField(
        queryset=Ingredient.objects.order_by("name"),
        required=False,
        label="Bahan yang ingin dihindari (bukan alergi)",
        help_text="Pilih maksimal 10 bahan. Gunakan pencarian untuk menemukan bahan.",
        widget=forms.CheckboxSelectMultiple(attrs={"class": "preference-chips ingredient-options"}),
    )
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def clean_targets(self):
        """Tolak kombinasi "seimbang" dengan target lain."""
        values = self.cleaned_data["targets"]
        if "seimbang" in values and len(values) > 1:
            raise forms.ValidationError("Seimbang tidak dapat digabung dengan target lain.")
        return values

    def clean_avoided_ingredients(self):
        """Batasi maksimal 10 bahan dan total nama 250 karakter (batas exclude_ingredients planner)."""
        values = self.cleaned_data["avoided_ingredients"]
        if len(values) > 10 or len(", ".join(row.name for row in values)) > 250:
            raise forms.ValidationError(
                "Pilih maksimal 10 bahan (total nama maksimal 250 karakter)."
            )
        return values
