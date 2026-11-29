from zoneinfo import ZoneInfo

from django.utils import timezone
from rest_framework import serializers

from .models import PantryItem, PantryMovement
from .storage import DEFAULT_LOCATION

SOON_DAYS = 7
EXPIRY_FILTERS = ["all", "expired", "soon", "unknown"]


def today():
    """Tanggal hari ini menurut WIB, acuan semua hitungan kedaluwarsa."""
    return timezone.localdate(timezone=ZoneInfo("Asia/Jakarta"))


class PantryItemSerializer(serializers.ModelSerializer):
    """Satu batch stok untuk Virtual Pantry; `version` wajib dikirim balik saat mengubah atau membuang."""

    quantity = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    ingredient_code = serializers.CharField(source="ingredient_id", default=None)
    days_remaining = serializers.SerializerMethodField()
    expiry_status = serializers.SerializerMethodField()

    class Meta:
        model = PantryItem
        fields = [
            "id",
            "name",
            "category",
            "quantity",
            "unit",
            "location",
            "ingredient_code",
            "source",
            "starting_on",
            "estimated_expires_on",
            "expiry_source",
            "days_remaining",
            "expiry_status",
            "version",
            "updated_at",
        ]

    def get_quantity(self, item) -> float:
        """Jumlah sebagai angka biasa agar mudah dibaca Dart (bukan string desimal 6 digit)."""
        return float(item.quantity)

    def get_location(self, item) -> str:
        """Lokasi simpan; item lama tanpa lokasi dianggap suhu ruang seperti di web."""
        return item.location or DEFAULT_LOCATION

    def get_days_remaining(self, item) -> int | None:
        """Sisa hari sampai tanggal kedaluwarsa (negatif bila lewat); None bila belum diketahui."""
        if not item.estimated_expires_on:
            return None
        return (item.estimated_expires_on - today()).days

    def get_expiry_status(self, item) -> str:
        """expired, soon (0–7 hari), ok, atau unknown; dasar filter di layar Pantry."""
        days = self.get_days_remaining(item)
        if days is None:
            return "unknown"
        if days < 0:
            return "expired"
        return "soon" if days <= SOON_DAYS else "ok"


class PantryMovementSerializer(serializers.ModelSerializer):
    """Satu baris riwayat perubahan stok."""

    kind = serializers.CharField(source="get_kind_display")
    before = serializers.CharField(source="quantity_before")
    after = serializers.CharField(source="quantity_after")

    class Meta:
        model = PantryMovement
        fields = ["kind", "before", "after", "created_at", "snapshot"]


class MovementListSerializer(serializers.Serializer):
    """Bungkus respons riwayat stok (dokumentasi)."""

    movements = PantryMovementSerializer(many=True)

class ItemListQuerySerializer(serializers.Serializer):
    """Query `?filter=` untuk daftar stok."""

    filter = serializers.ChoiceField(
        choices=EXPIRY_FILTERS,
        default="all",
        error_messages={
            "invalid_choice": "filter harus salah satu dari: all, expired, soon, unknown."
        },
    )


class RecipeMatchQuerySerializer(serializers.Serializer):
    """Query `?servings=` untuk ide menu dari stok."""

    servings = serializers.IntegerField(
        min_value=1,
        max_value=10,
        default=1,
        error_messages={
            "invalid": "Porsi harus 1–10.",
            "min_value": "Porsi harus 1–10.",
            "max_value": "Porsi harus 1–10.",
        },
    )

class PantryItemInputSerializer(serializers.Serializer):
    """Satu bahan pada POST /items/. Kategori wajib bila source=manual."""

    name = serializers.CharField(max_length=255)
    category = serializers.ChoiceField(choices=PantryItem.CATEGORY_CHOICES, required=False)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=6, min_value=0)
    unit = serializers.ChoiceField(choices=PantryItem.UNIT_CHOICES)
    location = serializers.ChoiceField(choices=PantryItem.LOCATION_CHOICES, required=False)
    shelf_life_days = serializers.IntegerField(min_value=1, max_value=3650, required=False)
    starting_on = serializers.DateField(required=False, help_text="YYYY-MM-DD, tidak di masa depan.")
    pack_weight_g = serializers.DecimalField(
        max_digits=12, decimal_places=6, required=False, min_value=0
    )
    estimated_expires_on = serializers.DateField(required=False, help_text="YYYY-MM-DD.")
    expiry_source = serializers.ChoiceField(choices=PantryItem.EXPIRY_CHOICES, required=False)
    original_name = serializers.CharField(
        max_length=255, required=False, help_text="Nama asli dari OCR (source=ocr)."
    )
    ingredient_code = serializers.CharField(max_length=100, required=False)
    accepted = serializers.BooleanField(required=False)
    user_edited = serializers.BooleanField(required=False)


class SaveItemsRequestSerializer(serializers.Serializer):
    """Body POST /items/: 1–30 bahan sekaligus, atomik dan idempoten lewat operation_key."""

    source = serializers.ChoiceField(choices=PantryItem.SOURCE_CHOICES)
    operation_key = serializers.UUIDField()
    items = PantryItemInputSerializer(many=True)


class SaveItemsResponseSerializer(serializers.Serializer):
    saved = serializers.IntegerField()
    ids = serializers.ListField(child=serializers.IntegerField())


class UpdateItemRequestSerializer(serializers.Serializer):
    """Body POST /items/<id>/update/. Field yang tidak dikirim memakai nilai item saat ini."""

    version = serializers.IntegerField(min_value=1)
    operation_key = serializers.UUIDField()
    name = serializers.CharField(max_length=255, required=False)
    category = serializers.ChoiceField(choices=PantryItem.CATEGORY_CHOICES, required=False)
    quantity = serializers.DecimalField(
        max_digits=14, decimal_places=6, min_value=0, required=False
    )
    unit = serializers.ChoiceField(choices=PantryItem.UNIT_CHOICES, required=False)
    location = serializers.ChoiceField(choices=PantryItem.LOCATION_CHOICES, required=False)
    estimated_expires_on = serializers.DateField(required=False, allow_null=True)
    expiry_mode = serializers.ChoiceField(choices=["auto", "manual"], required=False)
    expiry_source = serializers.ChoiceField(choices=PantryItem.EXPIRY_CHOICES, required=False)


class UpdateItemResponseSerializer(serializers.Serializer):
    saved = serializers.BooleanField()
    version = serializers.IntegerField()
    location = serializers.CharField()
    estimated_expires_on = serializers.CharField(help_text="YYYY-MM-DD atau kosong.")
    expiry_source = serializers.CharField()
    message = serializers.CharField()


class DiscardItemRequestSerializer(serializers.Serializer):
    """Body POST /items/<id>/delete/."""

    version = serializers.IntegerField(min_value=1)
    operation_key = serializers.UUIDField()


class DiscardItemResponseSerializer(serializers.Serializer):
    deleted = serializers.BooleanField()


class ReceiptScanRequestSerializer(serializers.Serializer):
    """Body multipart POST /receipt/scan/."""

    image = serializers.ImageField(help_text="Foto struk JPG, PNG, atau WebP, maksimal 10 MB.")


class ReceiptScanResponseSerializer(serializers.Serializer):
    items = serializers.ListField(child=serializers.DictField())
    ai_usage = serializers.ListField(child=serializers.DictField())


class RecipeMatchResponseSerializer(serializers.Serializer):
    recipes = serializers.ListField(child=serializers.DictField())
    servings = serializers.IntegerField()