"""Estimasi kedaluwarsa per lokasi simpan; pindah lokasi tidak pernah mereset umur item."""

import re
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.catalog.models import IngredientShelfLife

from .models import ShelfLifeEstimate

JAKARTA = ZoneInfo("Asia/Jakarta")
DEFAULT_LOCATION = "suhu_ruang"
LOCATION_MAP = {
    "kulkas": ("chiller",),
    "freezer": ("freezer",),
    "suhu_ruang": ("suhu_ruang",),
}


AI_LOCATIONS = ("suhu_ruang", "chiller", "freezer")
FRESH_CATEGORIES = {"daging_seafood", "protein_hewani"}
FRESH_NAME = re.compile(
    r"\b(?:ayam|daging|sapi|kambing|bebek|ikan|udang|cumi|kerang|kepiting|salmon|tuna|dori|lele|"
    r"nila|gurame|bandeng|tongkol|fillet|filet|susu)\b",
    re.I,
)
# Produk olahan yang namanya memuat kata di atas tetapi tahan di suhu ruang, mis. "Pop Mie Ayam".
SHELF_STABLE_NAME = re.compile(
    r"\b(?:mi|mie|bihun|kaldu|bumbu|saus|saos|kecap|sambal|telur|telor|kental|bubuk|formula|uht|"
    r"steril|kaleng|sarden|abon|kerupuk|krupuk|keripik|kripik|dendeng|asin|kering|asap|instan|rasa|"
    r"minyak|tepung|sabun|biskuit|permen|kopi|teh|roti|cokelat|coklat|sereal|snack|pakan)\b",
    re.I,
)


def initial_location(name, category):
    """Lokasi awal bila pengguna tidak memilih: kulkas untuk daging, ayam, ikan, dan susu segar.

    AI struk tidak memberi kategori, jadi hasil pindai dikenali dari namanya.
    """
    if SHELF_STABLE_NAME.search(name):
        return DEFAULT_LOCATION
    fresh = category in FRESH_CATEGORIES or FRESH_NAME.search(name)
    return "chiller" if fresh else DEFAULT_LOCATION


def shelf_key(ingredient_code, name):
    """Key cache perkiraan AI: per kode bahan katalog, jika tidak ada per nama ternormalisasi."""
    from .catalog_context import normalize_name

    if ingredient_code:
        return f"ing:{ingredient_code}"
    name = normalize_name(name)
    return f"name:{name}" if name else None


def storage_options(ingredient_code, name=None):
    """Acuan masa simpan per lokasi untuk satu bahan; lihat storage_options_by_key."""
    return storage_options_by_key([(ingredient_code, name)]).get(
        shelf_key(ingredient_code, name), {}
    )


def storage_options_by_key(ingredients):
    """Acuan masa simpan per lokasi untuk banyak (kode bahan, nama) sekaligus, per shelf_key.

    Acuan resmi yang tidak valid dilewati; bahan tanpa acuan resmi memakai perkiraan AI tersimpan.
    """
    ingredients = list(ingredients)
    options_by_key = {
        key: {} for code, name in ingredients if (key := shelf_key(code, name)) is not None
    }
    records = IngredientShelfLife.objects.filter(
        ingredient_id__in={code for code, _ in ingredients if code}
    ).order_by("min_days", "max_days", "shelf_life_code")
    for record in records:
        if not 1 <= record.min_days <= record.max_days <= 3650:
            continue
        if record.starting_event not in {"tanggal_pembelian", "mulai_disimpan"}:
            continue
        for location in LOCATION_MAP.get(record.storage_location, ()):
            options_by_key[shelf_key(record.ingredient_id, None)].setdefault(
                location,
                {
                    "location": location,
                    "min_days": record.min_days,
                    "max_days": record.max_days,
                    "starting_event": record.starting_event,
                    "source": record.source,
                    "source_url": record.source_url,
                    "status": record.shelf_life_status,
                },
            )
    without_reference = [key for key, options in options_by_key.items() if not options]
    for estimate in ShelfLifeEstimate.objects.filter(pk__in=without_reference):
        options_by_key[estimate.pk] = _ai_options(estimate)
    return options_by_key


def _ai_options(estimate):
    """Mengubah ShelfLifeEstimate tersimpan jadi opsi lokasi berformat sama dengan acuan resmi."""
    return {
        location: {
            "location": location,
            "min_days": days,
            "max_days": days,
            "starting_event": "mulai_disimpan",
            "source": "Perkiraan AI",
            "source_url": "",
            "status": "ai_estimate",
        }
        for location in AI_LOCATIONS
        if (days := getattr(estimate, f"{location}_days"))
    }


def expiry_estimate(options, location, starting_on):
    """Menghitung tanggal kedaluwarsa dari batas bawah (min_days) acuan lokasi beserta pesannya.

    Bila lokasi tidak punya acuan, tanggal dikosongkan dan pengguna diminta mengisi manual.
    """
    reference = options.get(location)
    if reference is None:
        return {
            "estimated_expires_on": "",
            "shelf_life_days": None,
            "message": "Acuan masa simpan untuk lokasi ini belum tersedia. Isi manual bila diketahui.",
        }
    return {
        "estimated_expires_on": (starting_on + timedelta(days=reference["min_days"])).isoformat(),
        "shelf_life_days": reference["min_days"],
        "message": (
            f"Perkiraan AI sekitar {reference['min_days']} hari"
            if reference["status"] == "ai_estimate"
            else f"Estimasi dari acuan {reference['min_days']}–{reference['max_days']} hari"
        )
        + f"; dihitung sejak {starting_on.strftime('%d/%m/%Y')}. Bukan jaminan keamanan bahan.",
        "source_url": reference["source_url"],
    }


def shelf_life_duration(starting_on, expires_on):
    """Selisih hari antara dua tanggal; None bila salah satu kosong atau di luar 0 s.d. 3650."""
    days = (expires_on - starting_on).days if expires_on and starting_on else -1
    return days if 0 <= days <= 3650 else None


def transfer_estimate(item, options, location, starting_on):
    """Estimasi kedaluwarsa saat item pindah lokasi; tanggal label/manual/lama dipertahankan.

    Kecuali item baru ditaruh hari ini, hasil tidak boleh lebih lama dari estimasi sebelumnya.
    """
    if item.expiry_source in {"label", "manual", "legacy", "unknown"} and item.estimated_expires_on:
        return {
            "estimated_expires_on": item.estimated_expires_on.isoformat(),
            "shelf_life_days": shelf_life_duration(starting_on, item.estimated_expires_on),
            "message": "Tanggal label/manual/lama dipertahankan; pindah lokasi tidak mereset umur.",
        }
    result = expiry_estimate(options, location, starting_on)
    placed_today = starting_on and starting_on >= timezone.localdate(timezone=JAKARTA)
    if result["estimated_expires_on"] and item.estimated_expires_on and not placed_today:
        result["estimated_expires_on"] = min(
            date.fromisoformat(result["estimated_expires_on"]), item.estimated_expires_on
        ).isoformat()
        result["message"] += " Perpindahan tidak memperpanjang estimasi sebelumnya."
        result["shelf_life_days"] = shelf_life_duration(
            starting_on, date.fromisoformat(result["estimated_expires_on"])
        )
    return result
