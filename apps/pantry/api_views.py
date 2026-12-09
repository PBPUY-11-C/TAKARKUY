from datetime import timedelta
from functools import wraps

from django.utils.cache import patch_cache_control
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from . import views as web
from .models import PantryItem
from .serializers import (
    SOON_DAYS,
    ItemListQuerySerializer,
    PantryItemSerializer,
    PantryMovementSerializer,
    today,
)


def active_items(request):
    """Stok aktif milik user: belum diarsipkan dan jumlahnya masih lebih dari nol."""
    return PantryItem.objects.filter(user=request.user, archived_at__isnull=True, quantity__gt=0)


def no_store(view):
    """Respons berisi data pribadi tidak boleh di-cache."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        """Menjalankan view lalu menandai respons private, no-store."""
        response = view(request, *args, **kwargs)
        patch_cache_control(response, private=True, no_store=True)
        return response

    return wrapped


def delegate(web_view, request, *args, method=None, **kwargs):
    """Menjalankan view web pada HttpRequest asli (body belum dibaca DRF); `method` menggantikan
    method request sementara karena klien mobile hanya bisa GET/POST."""
    raw = request._request
    original = raw.method
    original_user = raw.user
    raw.user = request.user
    if method:
        raw.method = method
    try:
        return web_view(raw, *args, **kwargs)
    finally:
        raw.method = original
        raw.user = original_user

@api_view(["GET", "POST"])
@no_store
def item_list(request):
    """GET: stok aktif, opsional `?filter=expired|soon|unknown` (default semua). POST: menambah
    1–30 bahan; body `{"source": "manual"|"ocr", "operation_key": <uuid>, "items": [...]}`."""
    if request.method == "POST":
        return delegate(web.save_pantry_items, request)
    query = ItemListQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    mode = query.validated_data["filter"]
    items = active_items(request)
    if mode == "expired":
        items = items.filter(estimated_expires_on__lt=today())
    elif mode == "soon":
        items = items.filter(
            estimated_expires_on__gte=today(),
            estimated_expires_on__lte=today() + timedelta(days=SOON_DAYS),
        )
    elif mode == "unknown":
        items = items.filter(estimated_expires_on__isnull=True)
    return Response(PantryItemSerializer(items, many=True).data)

@api_view(["GET", "PATCH", "DELETE"])
@no_store
def item_detail(request, item_id):
    """GET detail satu stok milik user (milik user lain dianggap tidak ada); PATCH mengubah jumlah,
    satuan, lokasi, atau tanggal; DELETE membuang stok. PATCH/DELETE wajib `version` dan `operation_key`."""
    if request.method == "PATCH":
        return delegate(web.update_pantry_details, request, item_id, method="PATCH")
    if request.method == "DELETE":
        return delegate(web.delete_pantry_item, request, item_id, method="DELETE")
    item = active_items(request).filter(pk=item_id).first()
    if item is None:
        return Response({"error": "Stok tidak ditemukan."}, status=404)
    return Response(PantryItemSerializer(item).data)

@api_view(["POST"])
@no_store
def item_update(request, item_id):
    """Rute lama (deprecated) untuk APK versi awal: setara `PATCH /api/pantry/items/<id>/`."""
    return delegate(web.update_pantry_details, request, item_id, method="PATCH")

@api_view(["POST"])
@no_store
def item_delete(request, item_id):
    """Rute lama (deprecated) untuk APK versi awal: setara `DELETE /api/pantry/items/<id>/`."""
    return delegate(web.delete_pantry_item, request, item_id, method="DELETE")

@api_view(["GET"])
@no_store
def item_movements(request, item_id):
    """Riwayat perubahan stok (maksimal 100 terbaru)."""
    item = PantryItem.objects.filter(pk=item_id, user=request.user).first()
    if item is None:
        return Response({"error": "Stok tidak ditemukan."}, status=404)
    rows = item.movements.order_by("-pk")[:100]
    return Response({"movements": PantryMovementSerializer(rows, many=True).data})

@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@no_store
def receipt_scan(request):
    """Membaca foto struk (multipart, field `image`, maksimal 10 MB) lewat Gemini. Hasilnya belum
    tersimpan: periksa dulu, lalu kirim ke POST /api/pantry/items/ dengan source "ocr"."""
    return delegate(web.fallback_receipt_ocr, request)