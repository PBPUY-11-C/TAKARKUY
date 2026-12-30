from typing import TypedDict

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.catalog.models import Recipe
from apps.planner.forms import PlannerForm

from .models import RecipeFavorite


class PhotoSerializer(serializers.Serializer):
    """Foto resep beserta atribusi yang wajib ditampilkan; bentuk photo_data."""

    image_url = serializers.URLField()
    creator = serializers.CharField(allow_blank=True)
    license_name = serializers.CharField(allow_blank=True)
    license_url = serializers.CharField(allow_blank=True)


class StockIngredient(TypedDict):
    """Bahan di hasil kecocokan stok; `required_grams` hanya ada di `available`."""

    ingredient_code: str
    name: str
    grams: str


class StockMatch(TypedDict):
    """Kecocokan stok pantry dengan satu resep, dihitung stock_matches."""

    recipe_code: str
    name: str
    complete: bool
    max_servings: int
    soon: bool
    coverage: float
    available: list[StockIngredient]
    missing_ingredients: list[StockIngredient]
    missing: list[dict[str, str]]
    unknown_expiry: bool


def photo_data(request, photo):
    """Foto resep (kurasi atau komunitas) beserta atribusinya, dengan URL absolut untuk aplikasi."""
    if not photo:
        return None
    return {
        "image_url": request.build_absolute_uri(photo["image_url"]),
        "creator": photo.get("creator", ""),
        "license_name": photo.get("license_name", ""),
        "license_url": photo.get("license_url", ""),
    }


class RecipeCardSerializer(serializers.ModelSerializer):
    """Kartu hasil pencarian resep: biaya untuk porsi profil, foto, status panduan, dan kecocokan stok.
    Nilai hitungan dikirim lewat context agar dihitung sekali per halaman."""

    guidance = serializers.SerializerMethodField()
    cost = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()
    stock_match = serializers.SerializerMethodField()

    class Meta:
        model = Recipe
        fields = ["recipe_code", "name", "meal_type", "guidance", "cost", "photo", "stock_match"]

    def get_guidance(self, recipe) -> bool:
        """True bila panduan memasak resep layak ditampilkan."""
        return recipe.pk in self.context["guided"]

    def get_cost(self, recipe) -> int | None:
        """Estimasi belanja untuk porsi profil, atau None bila data harga tidak tersedia."""
        return self.context["costs"].get(recipe.pk)

    @extend_schema_field(PhotoSerializer(allow_null=True))
    def get_photo(self, recipe):
        """Foto resep beserta atribusi, atau None."""
        return photo_data(self.context["request"], self.context["photos"].get(recipe.pk))

    def get_stock_match(self, recipe) -> StockMatch | None:
        """Hasil kecocokan stok pantry bila filter stok aktif, selain itu None."""
        return self.context["stock_rows"].get(recipe.pk)


class RecipeFavoriteSerializer(serializers.ModelSerializer):
    """Resep favorit milik user; `available` False bila resep kini tidak sesuai preferensi/alergi."""

    recipe_code = serializers.CharField(source="recipe_id")
    name = serializers.CharField(source="recipe.name")
    available = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()

    class Meta:
        model = RecipeFavorite
        fields = ["recipe_code", "name", "available", "created_at", "photo"]

    def get_available(self, favorite) -> bool:
        """Resep masih lolos aturan halal, alergi, dan pantangan user."""
        return favorite.recipe_id in self.context["available"]

    @extend_schema_field(PhotoSerializer(allow_null=True))
    def get_photo(self, favorite):
        """Foto resep favorit (kurasi atau komunitas) dengan URL absolut, atau None."""
        photos = self.context.get("photos") or {}
        return photo_data(self.context.get("request"), photos.get(favorite.recipe_id))


class RecipePageSerializer(serializers.Serializer):
    """Satu halaman hasil pencarian resep; harga dihitung untuk `servings` porsi."""

    count = serializers.IntegerField()
    page = serializers.IntegerField()
    has_next = serializers.BooleanField()
    servings = serializers.IntegerField()
    results = RecipeCardSerializer(many=True)


class RecipeSearchSerializer(serializers.Serializer):
    """Parameter query pencarian resep."""

    q = serializers.CharField(required=False, help_text="Nama resep atau bahan.")
    meal = serializers.ChoiceField(PlannerForm.MEAL_CHOICES, required=False)
    favorites = serializers.ChoiceField(["1"], required=False)
    guidance = serializers.ChoiceField(["1"], required=False, help_text="Hanya yang punya panduan.")
    max_price = serializers.IntegerField(required=False, min_value=1000, max_value=10_000_000)
    stock = serializers.ChoiceField(["complete", "soon", "best"], required=False)
    page = serializers.IntegerField(default=1, min_value=1, max_value=100000)
    limit = serializers.IntegerField(default=12, min_value=1, max_value=50)


class RecipeIngredientSerializer(serializers.Serializer):
    """Satu bahan resep untuk porsi yang diminta; `missing` gram yang belum ada di pantry."""

    ingredient_code = serializers.CharField()
    name = serializers.CharField()
    grams = serializers.CharField()
    tracked = serializers.BooleanField()
    common_staple = serializers.BooleanField()
    optional = serializers.BooleanField()
    estimated = serializers.BooleanField()
    missing = serializers.CharField()


class NutritionSerializer(serializers.Serializer):
    """Gizi untuk semua porsi; null bila data salah satu bahan belum lengkap."""

    calories = serializers.CharField(allow_null=True)
    protein = serializers.CharField(allow_null=True)
    carbs = serializers.CharField(allow_null=True)
    fat = serializers.CharField(allow_null=True)


class RecipeDetailSerializer(serializers.Serializer):
    """Detail resep untuk `servings` porsi."""

    recipe_code = serializers.CharField()
    name = serializers.CharField()
    meal_type = serializers.CharField()
    photo = PhotoSerializer(allow_null=True)
    servings = serializers.IntegerField()
    cost = serializers.IntegerField(allow_null=True)
    ingredients = RecipeIngredientSerializer(many=True)
    nutrition = NutritionSerializer()
    complete = serializers.BooleanField()
    unknown_expiry = serializers.BooleanField()
    guidance = serializers.BooleanField()
    steps = serializers.ListField(child=serializers.CharField())
    source_url = serializers.CharField(allow_blank=True)
    favorite = serializers.BooleanField()


class SetFavoriteSerializer(serializers.Serializer):
    """Body POST favorit."""

    recipe_code = serializers.CharField()
    favorite = serializers.BooleanField()


class FavoriteStateSerializer(serializers.Serializer):
    """Status favorit setelah perubahan."""

    favorite = serializers.BooleanField()
