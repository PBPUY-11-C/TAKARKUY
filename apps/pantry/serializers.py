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
