from typing import TypedDict

from django.contrib.auth import get_user_model
from rest_framework import serializers

from apps.catalog.models import Ingredient
from apps.planner.forms import PlannerForm

from .avatars import AVATAR_KEYS
from .choices import ALLERGEN_CHOICES
from .models import FoodPreference


class NamedIngredient(TypedDict):
    """Bahan yang dihindari."""

    code: str
    name: str


class IngredientChoice(TypedDict):
    """Pilihan bahan katalog."""

    ingredient_code: str
    name: str


class FoodPreferenceSerializer(serializers.ModelSerializer):
    """Preferensi makan tersimpan; bahan dihindari dikirim sebagai kode beserta namanya."""

    targets = serializers.ListField(child=serializers.CharField())
    meal_types = serializers.ListField(child=serializers.CharField())
    allergens = serializers.ListField(child=serializers.CharField())
    avoided_ingredients = serializers.SerializerMethodField()

    class Meta:
        model = FoodPreference
        fields = ["targets", "meal_types", "servings", "allergens", "avoided_ingredients", "halal_only"]

    def get_avoided_ingredients(self, preference) -> list[NamedIngredient]:
        """Daftar {code, name} bahan yang dihindari, urut nama."""
        return [
            {"code": code, "name": name}
            for code, name in preference.avoided_ingredients.order_by("name").values_list(
                "ingredient_code", "name"
            )
        ]


class ProfileSerializer(serializers.ModelSerializer):
    """Detail akun untuk halaman profil: nama, username, email, avatar, version, preferensi makan,
    dan pilihan bahan katalog untuk pantangan."""

    full_name = serializers.SerializerMethodField()
    avatar = serializers.CharField(source="userprofile.avatar")
    version = serializers.IntegerField(source="userprofile.version")
    preferences = FoodPreferenceSerializer(source="foodpreference")
    ingredient_choices = serializers.SerializerMethodField()

    class Meta:
        model = get_user_model()
        fields = [
            "username",
            "full_name",
            "email",
            "avatar",
            "version",
            "preferences",
            "ingredient_choices",
        ]

    def get_full_name(self, user) -> str:
        """Nama lengkap, atau username bila nama belum diisi (sama seperti form profil web)."""
        return user.get_full_name() or user.username

    def get_ingredient_choices(self, user) -> list[IngredientChoice]:
        """Daftar {ingredient_code, name} bahan katalog urut nama, sama dengan PreferenceForm."""
        return [
            {"ingredient_code": code, "name": name}
            for code, name in Ingredient.objects.order_by("name").values_list(
                "ingredient_code", "name"
            )
        ]


class LoginSerializer(serializers.Serializer):
    """Body login."""

    username = serializers.CharField(help_text="Username atau email.")
    password = serializers.CharField()


class RegisterSerializer(serializers.Serializer):
    """Body pendaftaran."""

    full_name = serializers.CharField(max_length=150)
    username = serializers.CharField(max_length=30)
    email = serializers.EmailField(max_length=150)
    password1 = serializers.CharField()
    password2 = serializers.CharField()


class PasswordChangeSerializer(serializers.Serializer):
    """Body ganti kata sandi."""

    old_password = serializers.CharField()
    new_password1 = serializers.CharField()
    new_password2 = serializers.CharField()


class StatusMessageSerializer(serializers.Serializer):
    """Balasan berhasil dengan pesan siap tampil."""

    status = serializers.BooleanField()
    message = serializers.CharField()


class RegisteredSerializer(StatusMessageSerializer):
    """Balasan pendaftaran."""

    username = serializers.CharField()


class LoggedInSerializer(RegisteredSerializer):
    """Balasan login; `token` khusus perangkat ini, kirim di header Authorization."""

    token = serializers.CharField()


class ProfileUpdateSerializer(serializers.Serializer):
    """Body ubah profil; `version` dari GET profil terakhir."""

    full_name = serializers.CharField(max_length=150)
    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=150)
    avatar = serializers.ChoiceField(AVATAR_KEYS, required=False)
    current_password = serializers.CharField(
        required=False, help_text="Wajib bila email diganti."
    )
    version = serializers.IntegerField(min_value=1)


class PreferencesUpdateSerializer(serializers.Serializer):
    """Body ubah preferensi makan; `version` dari GET profil terakhir."""

    targets = serializers.MultipleChoiceField(choices=PlannerForm.TARGET_CHOICES)
    meal_types = serializers.MultipleChoiceField(choices=PlannerForm.MEAL_CHOICES)
    servings = serializers.IntegerField(min_value=1, max_value=10)
    allergens = serializers.MultipleChoiceField(choices=ALLERGEN_CHOICES, required=False)
    avoided_ingredients = serializers.ListField(
        child=serializers.CharField(), required=False, max_length=10, help_text="Kode bahan."
    )
    version = serializers.IntegerField(min_value=1)
