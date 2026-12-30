"""Layanan stok pantry yang berjalan di dalam transaksi database."""

import hashlib
import json
from datetime import date, timedelta
from decimal import ROUND_UP, Decimal, InvalidOperation
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.catalog.categories import food_category
from apps.catalog.models import UnitConversion

from .models import PantryItem, PantryLLMUsage, PantryMovement, PantryOperation


class StockError(Exception):
    """Error operasi stok yang membawa pesan untuk pengguna dan kode status HTTP (default 409)."""

    def __init__(self, message, status=409):
        """Menyimpan pesan error dan status HTTP yang akan dikirim view."""
        super().__init__(message)
        self.status = status


def reserve_llm(user, kind):
    """Mencatat satu percobaan AI berbayar sebelum panggilan dilakukan, termasuk yang nanti gagal.

    Dihitung lintas perangkat per hari WIB; lebih dari 10 per jenis memicu StockError 429.
    """
    if user is None or kind not in {"photo", "names", "shelf"}:
        raise StockError("Akun diperlukan untuk AI.", 400)
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=user.pk)
        usage, _ = PantryLLMUsage.objects.get_or_create(
            user=user, kind=kind, day=timezone.localdate(timezone=ZoneInfo("Asia/Jakarta"))
        )
        updated = PantryLLMUsage.objects.filter(pk=usage.pk, attempts__lt=10).update(
            attempts=F("attempts") + 1
        )
        if not updated:
            raise StockError("Jatah pindai AI hari ini sudah habis. Coba lagi besok, ya.", 429)


def conversion(unit, ingredient_id, pack_weight_g=None):
    """Menentukan (satuan dasar, gram per unit, catatan) dari satuan, berat kemasan, atau katalog.

    Konversi katalog hanya dipakai bila statusnya terverifikasi; jika tidak ada, gram per unit None.
    """
    base = "g" if unit in {"g", "kg"} else "ml" if unit in {"ml", "liter"} else "pcs"
    if unit in {"g", "kg"}:
        return base, Decimal(1 if unit == "g" else 1000), "Satuan berat."
    if pack_weight_g is not None:
        return base, pack_weight_g, "Berat per unit diisi pengguna."
    records = (
        UnitConversion.objects.filter(ingredient_id=ingredient_id, unit=unit).order_by(
            "conversion_code"
        )
        if ingredient_id
        else []
    )
    for record in records:
        if record.conversion_status not in {
            "standard",
            "size_specific",
            "manual_curated",
            "reviewed",
        }:
            continue
        weight = Decimal(str(record.gram_equivalent or 0))
        if weight.is_finite() and 0 < weight < Decimal("1000000"):
            return base, weight, (record.note or f"Konversi katalog: {record.source}")[:255]
    return base, None, "Belum ada konversi berat; tidak dihitung untuk resep."


def refresh_conversion(item):
    """Mengisi ulang base_unit, grams_per_unit, dan conversion_note item (belum disimpan)."""
    item.base_unit, item.grams_per_unit, item.conversion_note = conversion(
        item.unit, item.ingredient_id, item.pack_weight_g
    )


def snapshot(item):
    """Salinan field penting item sebagai string untuk riwayat movement; None jadi ""."""
    return {
        field: str(getattr(item, field)) if getattr(item, field) is not None else ""
        for field in (
            "name",
            "category",
            "source",
            "quantity",
            "unit",
            "base_unit",
            "ingredient_id",
            "location",
            "starting_on",
            "estimated_expires_on",
            "expiry_source",
            "pack_weight_g",
            "grams_per_unit",
            "conversion_note",
            "archived_at",
            "version",
        )
    }


def movement(item, operation, kind, before, *, consumed_grams=None):
    """Mencatat PantryMovement dengan jumlah sebelum/sesudah serta snapshot kondisi item."""
    PantryMovement.objects.create(
        batch=item,
        operation=operation,
        kind=kind,
        quantity_before=Decimal(before.get("quantity") or "0"),
        quantity_after=item.quantity,
        consumed_grams=consumed_grams,
        snapshot={"before": before, "after": snapshot(item)},
    )


def operation(user, key, kind, payload):
    """Mendaftarkan idempotency key aksi; mengembalikan (operation, sudah_pernah_ada).

    Wajib dipanggil di dalam atomic; key sama dengan payload berbeda ditolak.
    """
    try:
        key = UUID(str(key))
    except (ValueError, TypeError, AttributeError) as exc:
        raise StockError("Ada yang nggak beres. Muat ulang halaman lalu coba lagi, ya.", 400) from exc
    get_user_model().objects.select_for_update().get(pk=user.pk)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    event, created = PantryOperation.objects.get_or_create(
        user=user, key=key, defaults={"kind": kind, "payload_hash": digest}
    )
    if event.kind != kind or event.payload_hash != digest:
        raise StockError("Kunci aksi telah dipakai untuk perubahan berbeda.")
    return event, not created


def check_version(item, version):
    """Menolak edit bila version bukan int positif (400) atau sudah berbeda dari item (409)."""
    if type(version) is not int or version < 1:
        raise StockError("Ada yang nggak beres. Muat ulang halaman lalu coba lagi, ya.", 400)
    if item.version != version:
        raise StockError("Data ini baru saja berubah di perangkat lain. Muat ulang dulu, ya.")


def eligible_stock(user, *, allow_unknown_expiry=False):
    """Query stok aktif user yang tertaut katalog, punya konversi gram, dan belum kedaluwarsa.

    Tanpa allow_unknown_expiry, stok dengan tanggal kedaluwarsa tidak diketahui ikut dikecualikan.
    """
    today = timezone.localdate(timezone=ZoneInfo("Asia/Jakarta"))
    query = PantryItem.objects.filter(
        user=user,
        archived_at__isnull=True,
        quantity__gt=0,
        ingredient__isnull=False,
        grams_per_unit__gt=0,
    ).exclude(estimated_expires_on__lt=today)
    if not allow_unknown_expiry:
        query = query.filter(estimated_expires_on__isnull=False).exclude(expiry_source="unknown")
    return query


def stock_for_planning(user):
    """Daftar [(ingredient_id, gram, expires_on/None)] urut FEFO; stok tanpa tanggal di akhir."""
    if user is None or not getattr(user, "is_authenticated", False):
        return []
    rows = [
        (
            batch.ingredient_id,
            batch.quantity * batch.grams_per_unit,
            None if batch.expiry_source == "unknown" else batch.estimated_expires_on,
            batch.pk,
        )
        for batch in eligible_stock(user, allow_unknown_expiry=True)
    ]
    rows.sort(key=lambda row: (row[2] is None, row[2] or date.max, row[3]))
    return [row[:3] for row in rows]


def plan_consumption(
    user, requirements, *, manual=None, allow_unknown_expiry=False, lock=False, preview_batches=None
):
    """Satu algoritme alokasi untuk preview dan eksekusi; preview tidak memesan stok apa pun.

    Pilihan batch manual diproses dulu, sisa kebutuhan diambil FEFO; hasil memuat stok yang kurang.
    """
    if not isinstance(requirements, dict) or len(requirements) > 100:
        raise StockError("Kebutuhan bahan tidak valid.", 400)
    try:
        needs = {code: Decimal(str(value)) for code, value in requirements.items()}
        if any(
            not isinstance(code, str) or not n.is_finite() or not 0 < n <= 100000000
            for code, n in needs.items()
        ):
            raise ValueError
    except (ValueError, InvalidOperation, TypeError) as exc:
        raise StockError("Kebutuhan gram tidak valid.", 400) from exc
    manual = manual if manual is not None else []
    if not isinstance(manual, list) or len(manual) > 100:
        raise StockError("Pilihan batch tidak valid.", 400)
    today = timezone.localdate(timezone=ZoneInfo("Asia/Jakarta"))
    if preview_batches is not None:
        if lock:
            raise ValueError("Eksekusi wajib membaca ulang stok terkunci.")
        batches = [
            b
            for b in preview_batches
            if (
                b.user_id == user.pk
                and b.ingredient_id in needs
                and b.archived_at is None
                and b.quantity > 0
                and (b.estimated_expires_on is None or b.estimated_expires_on >= today)
                and (
                    allow_unknown_expiry
                    or (b.estimated_expires_on is not None and b.expiry_source != "unknown")
                )
            )
        ]
    else:
        query = PantryItem.objects.filter(
            user=user, archived_at__isnull=True, quantity__gt=0, ingredient_id__in=needs
        ).exclude(estimated_expires_on__lt=today)
        if not allow_unknown_expiry:
            query = query.filter(estimated_expires_on__isnull=False).exclude(
                expiry_source="unknown"
            )
        query = query.order_by(F("estimated_expires_on").asc(nulls_last=True), "pk")
        batches = list(query.select_for_update() if lock else query)
    by_id = {batch.pk: batch for batch in batches}
    allocations, selected = [], set()
    for row in manual:
        if not isinstance(row, dict) or type(row.get("batch_id")) is not int:
            raise StockError("Pilihan batch tidak valid.", 400)
        batch = by_id.get(row["batch_id"])
        if batch is None or batch.pk in selected:
            raise StockError("Batch pilihan sudah berubah/tidak tersedia. Muat ulang.")
        check_version(batch, row.get("version"))
        try:
            taken = Decimal(str(row.get("quantity")))
            weight = Decimal(str(row.get("grams_per_unit")))
            if (
                not taken.is_finite()
                or not weight.is_finite()
                or not Decimal("0.000001") <= weight <= 1000000
                or not 0 < taken <= batch.quantity
                or taken.as_tuple().exponent < -6
            ):
                raise ValueError
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise StockError(
                "Jumlah/berat batch manual tidak valid (maksimal 6 desimal).", 400
            ) from exc
        if batch.grams_per_unit and weight != batch.grams_per_unit:
            raise StockError("Konversi katalog tidak boleh ditimpa saat memasak.", 400)
        grams = taken * weight
        if grams > needs[batch.ingredient_id] + weight * Decimal("0.000001"):
            raise StockError("Pemakaian manual melebihi kebutuhan resep.", 400)
        needs[batch.ingredient_id] -= grams
        selected.add(batch.pk)
        allocations.append({"batch": batch, "quantity": taken, "grams": grams, "manual": True})
    for batch in batches:
        remaining = needs[batch.ingredient_id]
        if batch.pk in selected or remaining <= 0 or not batch.grams_per_unit:
            continue
        taken = min(
            batch.quantity,
            (remaining / batch.grams_per_unit).quantize(Decimal("0.000001"), rounding=ROUND_UP),
        )
        grams = taken * batch.grams_per_unit
        needs[batch.ingredient_id] -= grams
        allocations.append({"batch": batch, "quantity": taken, "grams": grams, "manual": False})
    return {
        "allocations": allocations,
        "missing": {code: grams for code, grams in needs.items() if grams > 0},
        "manual_batches": [batch for batch in batches if not batch.grams_per_unit],
    }


def consume(allocations, event):
    """Mengurangi stok sesuai alokasi plan_consumption(lock=True) dan mencatat movement "consume"
    per batch; pemanggil memegang lock akun dan transaksi."""
    for row in allocations:
        batch = row["batch"]
        before = snapshot(batch)
        batch.quantity -= row["quantity"]
        batch.version += 1
        batch.save(update_fields=["quantity", "version", "updated_at"])
        movement(batch, event, "consume", before, consumed_grams=row["grams"])


def restore_consumption(consumed, event):
    """Mengembalikan stok yang dikurangi `consumed` (operasi masak) ke batch asalnya, dicatat
    sebagai koreksi. Batch yang satuannya sudah diganti dikembalikan lewat gramnya."""
    for row in consumed.pantrymovement_set.filter(kind="consume").order_by("batch_id"):
        batch = PantryItem.objects.select_for_update().get(pk=row.batch_id)
        before = snapshot(batch)
        taken = row.snapshot["before"]
        if (before["unit"], before["grams_per_unit"]) == (taken["unit"], taken["grams_per_unit"]):
            quantity = row.quantity_before - row.quantity_after
        elif batch.grams_per_unit:
            quantity = (row.consumed_grams / batch.grams_per_unit).quantize(Decimal("0.000001"))
        else:
            raise StockError(f"Satuan stok {batch.name} sudah diganti. Tambahkan stoknya manual, ya.")
        batch.quantity += quantity
        batch.archived_at = None
        batch.version += 1
        batch.save(update_fields=["quantity", "archived_at", "version", "updated_at"])
        movement(batch, event, "correction", before)


def session_scope(user):
    """Nilai session_id deterministik untuk batch milik user; otorisasi tetap memakai FK user."""
    return uuid5(NAMESPACE_URL, f"takarkuy:pantry-user:{user.pk}").hex


PURCHASE_CATEGORY = {
    "sayur": "sayur_buah",
    "buah": "sayur_buah",
    "karbohidrat": "beras_karbohidrat",
    "bumbu": "bumbu_minyak",
    "lemak": "bumbu_minyak",
}
FRESH_LOCATIONS = ("chiller", "freezer", "suhu_ruang")


def purchase_category(ingredient):
    """Memetakan kategori bahan katalog ke kategori pantry; protein dipilah dari kode bahannya."""
    category = food_category(ingredient)
    if category == "protein":
        code = ingredient.pk
        if any(word in code for word in ("TAHU", "TEMPE", "KACANG")):
            return "tahu_tempe_kacang"
        return "lainnya" if "TELUR" in code else "daging_seafood"
    return PURCHASE_CATEGORY.get(category, "lainnya")


def add_purchases(user, rows, event):
    """Membuat satu batch (dalam gram) per bahan katalog yang dibeli, seperti input manual.

    Lokasi dipilih dari acuan masa simpan yang tersedia; bahan segar mengutamakan kulkas.
    """
    from .catalog_context import everyday_ingredient_name
    from .storage import DEFAULT_LOCATION, expiry_estimate, shelf_life_duration, storage_options

    today = timezone.localdate(timezone=ZoneInfo("Asia/Jakarta"))
    items = []
    for ingredient, grams in rows:
        options = storage_options(ingredient.pk)
        order = (
            FRESH_LOCATIONS
            if ingredient.category in {"protein", "sayur", "buah"}
            else (DEFAULT_LOCATION, "chiller", "freezer")
        )
        location = next((place for place in order if place in options), DEFAULT_LOCATION)
        days = expiry_estimate(options, location, today)["shelf_life_days"]
        expires_on = today + timedelta(days=days) if days is not None else None
        item = PantryItem(
            user=user,
            session_id=session_scope(user),
            source="manual",
            name=everyday_ingredient_name(ingredient.name),
            category=purchase_category(ingredient),
            quantity=grams,
            unit="g",
            location=location,
            ingredient_id=ingredient.pk,
            starting_on=today,
            estimated_expires_on=expires_on,
            expiry_source="estimate" if expires_on else "unknown",
            shelf_life_days=shelf_life_duration(today, expires_on),
        )
        refresh_conversion(item)
        item.save()
        movement(item, event, "in", {})
        items.append(item)
    return items
