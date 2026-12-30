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


class ItemListQuerySerializer(serializers.Serializer):
    """Query `?filter=` untuk daftar stok."""

    filter = serializers.ChoiceField(
        choices=EXPIRY_FILTERS,
        default="all",
        error_messages={
            "invalid_choice": "Filter tidak dikenal."
        },
    )


class NewItemSerializer(serializers.Serializer):
    """Satu bahan baru. `original_name`, `ingredient_code`, `accepted`, `user_edited` hanya untuk
    hasil pindai struk (source "ocr")."""

    name = serializers.CharField(min_length=2, max_length=255)
    category = serializers.ChoiceField(PantryItem.MANUAL_CATEGORY_CHOICES)
    quantity = serializers.FloatField(help_text="Lebih dari 0, maksimal 6 desimal.")
    unit = serializers.ChoiceField(PantryItem.MANUAL_UNIT_CHOICES)
    location = serializers.ChoiceField(PantryItem.LOCATION_CHOICES, required=False)
    shelf_life_days = serializers.IntegerField(required=False, min_value=1, max_value=3650)
    starting_on = serializers.DateField(required=False)
    pack_weight_g = serializers.FloatField(required=False)
    estimated_expires_on = serializers.DateField(required=False)
    expiry_source = serializers.ChoiceField(PantryItem.EXPIRY_CHOICES, required=False)
    original_name = serializers.CharField(required=False)
    ingredient_code = serializers.CharField(required=False)
    accepted = serializers.BooleanField(required=False)
    user_edited = serializers.BooleanField(required=False)


class NewItemsSerializer(serializers.Serializer):
    """Body tambah stok; `operation_key` baru untuk tiap simpan, dipakai ulang saat mengulang."""

    operation_key = serializers.UUIDField()
    source = serializers.ChoiceField(["manual", "ocr"])
    items = NewItemSerializer(many=True, help_text="1 sampai 30 bahan.")


class SavedItemsSerializer(serializers.Serializer):
    """Jumlah dan id stok yang tersimpan."""

    saved = serializers.IntegerField()
    ids = serializers.ListField(child=serializers.IntegerField())


class DiscardItemSerializer(serializers.Serializer):
    """Body membuang stok."""

    operation_key = serializers.UUIDField()
    version = serializers.IntegerField(min_value=1)


class EditItemSerializer(DiscardItemSerializer):
    """Body mengubah stok; field yang tidak dikirim memakai nilai lama."""

    name = serializers.CharField(required=False, min_length=2, max_length=255)
    category = serializers.ChoiceField(PantryItem.CATEGORY_CHOICES, required=False)
    quantity = serializers.FloatField(required=False, min_value=0)
    unit = serializers.ChoiceField(PantryItem.UNIT_CHOICES, required=False)
    location = serializers.ChoiceField(PantryItem.LOCATION_CHOICES, required=False)
    starting_on = serializers.DateField(required=False)
    pack_weight_g = serializers.FloatField(required=False)
    estimated_expires_on = serializers.DateField(required=False, allow_null=True)
    expiry_source = serializers.ChoiceField(PantryItem.EXPIRY_CHOICES, required=False)
    expiry_mode = serializers.ChoiceField(["auto", "manual"], required=False)
    ingredient_code = serializers.CharField(required=False)


class EditedItemSerializer(serializers.Serializer):
    """Hasil perubahan stok; tanggal kosong berupa teks kosong."""

    saved = serializers.BooleanField()
    version = serializers.IntegerField()
    location = serializers.CharField()
    estimated_expires_on = serializers.CharField(allow_blank=True)
    expiry_source = serializers.CharField()
    message = serializers.CharField(allow_blank=True)


class DiscardedItemSerializer(serializers.Serializer):
    """Stok berhasil dibuang."""

    deleted = serializers.BooleanField()


class MovementListSerializer(serializers.Serializer):
    """Riwayat perubahan stok, terbaru dulu."""

    movements = PantryMovementSerializer(many=True)


class ReceiptPhotoSerializer(serializers.Serializer):
    """Foto struk JPG, PNG, atau WebP, maksimal 10 MB."""

    image = serializers.FileField()


class ReceiptItemSerializer(serializers.Serializer):
    """Satu bahan hasil baca struk; jumlah atau satuan yang tidak terbaca berupa teks kosong."""

    raw = serializers.CharField()
    name = serializers.CharField()
    quantity = serializers.CharField(allow_blank=True)
    unit = serializers.CharField(allow_blank=True)
    ingredient_code = serializers.CharField(allow_null=True)
    method = serializers.CharField()


class ReceiptScanSerializer(serializers.Serializer):
    """Hasil baca struk, belum tersimpan."""

    items = ReceiptItemSerializer(many=True)
    ai_usage = serializers.ListField(child=serializers.DictField())
