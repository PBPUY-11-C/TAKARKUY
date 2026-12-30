"""Query, biaya, dan kecocokan stok untuk Buku Resep."""

from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from math import ceil
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from apps.catalog.allergens import recipe_allowed
from apps.catalog.models import Ingredient, IngredientAlias, Recipe
from apps.login.choices import ALLERGEN_KEYS
from apps.login.preferences import effective_allergens, preferences_for
from apps.pantry.serializers import SOON_DAYS
from apps.pantry.services import (
    StockError,
    eligible_stock,
    plan_consumption,
)
from apps.planner.planner import (
    MEALS,
    RICE_CODE,
    load_planner_catalog,
    meal_staple,
    purchase_grams,
    quote_schedule,
)

from .models import RecipeBookPreviewQuota
from .staples import ALL_STAPLE_CODES, tracked_staple_codes

JAKARTA = ZoneInfo("Asia/Jakarta")


class RecipeBookRateLimit(StockError):
    """Error 429 saat kuota 60 pemeriksaan Buku Resep per 10 menit habis."""
    def __init__(self, retry_after):
        """Menyimpan retry_after minimal 1 detik dan menyertakannya dalam pesan error."""
        self.retry_after = max(1, retry_after)
        super().__init__(
            f"Batas 60 pemeriksaan resep per 10 menit tercapai. Coba lagi dalam {self.retry_after} detik.",
            429,
        )


@transaction.atomic
def reserve_recipe_book_preview(user, *, now=None):
    """Membatasi pemeriksaan Buku Resep (60 per 10 menit) terpisah dari kuota preview Planner."""
    now = now or timezone.now()
    get_user_model().objects.select_for_update().get(pk=user.pk)
    quota, _ = RecipeBookPreviewQuota.objects.get_or_create(
        user=user, defaults={"window_started_at": now}
    )
    end = quota.window_started_at + timedelta(minutes=10)
    if now >= end:
        quota.window_started_at, quota.attempts = now, 0
        end = now + timedelta(minutes=10)
    if quota.attempts >= 60:
        raise RecipeBookRateLimit(ceil((end - now).total_seconds()))
    quota.attempts += 1
    quota.save(update_fields=["window_started_at", "attempts"])


def estimated_recipe_cost(recipe, servings):
    """Estimasi biaya satu resep, atau None bila data harga atau gizinya belum lengkap."""
    return recipe_costs(servings, {recipe.pk}).get(recipe.pk)


def recipe_costs(servings, codes):
    """Biaya per kode resep memakai kuotasi keranjang Planner, termasuk pembulatan buah utuh.
    Resep yang data harga atau gizinya belum lengkap tidak ada di hasil."""
    try:
        catalog = load_planner_catalog(MEALS, servings, [], halal_only=False, recipe_codes=codes)
    except ValueError:
        return {}
    costs = {}
    for meal, items in catalog.candidates.items():
        meal_catalog = catalog._replace(candidates={meal: items})
        for item in items:
            code = item["recipe"].pk
            quote = quote_schedule(
                [{meal: code}], servings=servings, targets=[], catalog=meal_catalog
            )
            costs[code] = quote["total"]
    return costs


def recipe_query(user, *, allergens=None, preference=None, avoided_ingredient_ids=None):
    """Queryset resep aktif yang sesuai preferensi halal, alergi, dan bahan yang dihindari pengguna.
    Bila ada alergi, hanya resep yang alergennya sudah ditinjau yang lolos."""
    preference = preference or preferences_for(user)
    query = Recipe.objects.filter(
        is_active=True, is_plannable=True
    ).distinct()
    if preference.halal_only:
        query = query.filter(recipetag__tag="halal")
    groups = (
        effective_allergens(user, preference=preference) if allergens is None else allergens
    )
    if not set(groups) <= ALLERGEN_KEYS:
        raise ValueError("Kelompok alergi tidak valid.")
    if groups:
        query = query.filter(allergen_reviewed=True).exclude(allergen_groups__group__in=groups)
    if avoided_ingredient_ids is None:
        avoided_ingredient_ids = preference.avoided_ingredients.values_list("pk", flat=True)
    if avoided_ingredient_ids:
        query = query.exclude(recipeingredient__ingredient_id__in=avoided_ingredient_ids)
    return query


def search_recipes(query, term):
    """Menyaring resep yang nama, bahan, atau alias bahannya (yang sudah ditinjau) memuat `term`."""
    alias_ingredients = IngredientAlias.objects.filter(
        raw_name__icontains=term, mapping_status__in=["reviewed", "manual_curated"]
    ).values("ingredient_id")
    return query.filter(
        Q(name__icontains=term)
        | Q(recipeingredient__ingredient__name__icontains=term)
        | Q(recipeingredient__ingredient_id__in=alias_ingredients)
    ).distinct()


def in_code_order(query, codes):
    """Menyaring queryset ke `codes` dan mengurutkannya sesuai urutan list itu."""
    codes = list(codes)
    return query.filter(pk__in=codes).order_by(
        Case(
            *[When(pk=code, then=Value(rank)) for rank, code in enumerate(codes)],
            default=Value(len(codes)),
            output_field=IntegerField(),
        )
    )


def with_guidance(query):
    """Menyaring queryset ke resep yang panduan memasaknya layak ditampilkan."""
    return query.filter(guidance_condition())


def guidance_condition():
    """Kondisi Q untuk panduan layak: status sumber valid atau sudah ditinjau dan instruksi terisi.
    Resep RCP-MDL- dan panduan buatan tim wajib punya catatan atau tanggal tinjauan."""
    return (
        Q(instruction_status__in=["source_ok", "authored_reviewed"])
        & ~Q(instructions="")
        & ~Q(recipe_code__startswith="RCP-MDL-", instruction_review_note="")
        & ~Q(instruction_status="authored_reviewed", instruction_reviewed_on__isnull=True)
        & ~Q(recipe_code__startswith="RCP-MDL-", instruction_reviewed_on__isnull=True)
    )


def stock_matches(user, servings, *, query=None):
    """Resep yang sebagian atau seluruh bahannya tercukupi pantry; satu aturan untuk Modul 2 dan 4.
    Diurutkan dari cakupan stok tertinggi, berisi bahan tersedia, kurang, dan porsi maksimal."""
    if type(servings) is not int or not 1 <= servings <= 10:
        raise StockError("Porsi harus bilangan bulat 1–10.", 400)
    inventory = sorted(
        eligible_stock(user, allow_unknown_expiry=True),
        key=lambda b: (
            b.estimated_expires_on is None or b.expiry_source == "unknown",
            b.estimated_expires_on or date.max,
            b.pk,
        ),
    )
    if not inventory:
        return []
    configured_staples = tracked_staple_codes(user)
    available_grams = {}
    for batch in inventory:
        available_grams[batch.ingredient_id] = available_grams.get(
            batch.ingredient_id, Decimal(0)
        ) + Decimal(batch.quantity) * Decimal(batch.grams_per_unit)
    query = with_guidance(recipe_query(user)) if query is None else query
    soon = timezone.localdate(timezone=JAKARTA) + timedelta(days=SOON_DAYS)
    rows = []
    for recipe in (
        query.filter(recipeingredient__ingredient_id__in={b.ingredient_id for b in inventory})
        .distinct()
        .prefetch_related("recipeingredient_set__ingredient")
    ):
        try:
            needs, ingredients, _ = recipe_requirements(
                recipe, servings, tracked_staples=configured_staples
            )
            allocation = plan_consumption(
                user, needs, allow_unknown_expiry=True, preview_batches=inventory
            )
        except StockError:
            continue
        if not needs:
            continue
        missing = allocation["missing"]
        coverage = sum((grams - missing.get(code, 0)) / grams for code, grams in needs.items())
        if coverage <= 0:
            continue
        ingredient_names = {
            item["ingredient_code"]: item["name"]
            for item in ingredients
            if item["tracked"]
        }
        available = [
            {
                "ingredient_code": code,
                "name": ingredient_names.get(code, code),
                "grams": format((grams - missing.get(code, Decimal(0))).normalize(), "f"),
                "required_grams": format(grams.normalize(), "f"),
            }
            for code, grams in needs.items()
            if grams - missing.get(code, Decimal(0)) > 0
        ]
        missing_ingredients = [
            {
                "ingredient_code": code,
                "name": ingredient_names.get(code, code),
                "grams": format(grams.normalize(), "f"),
            }
            for code, grams in missing.items()
        ]
        max_servings = 10
        for code, grams in needs.items():
            per_serving = grams / Decimal(servings)
            possible = int(
                (available_grams.get(code, Decimal(0)) / per_serving).to_integral_value(
                    rounding=ROUND_FLOOR
                )
            )
            max_servings = min(max_servings, possible)
        if not missing:
            max_servings = max(max_servings, servings)
        used = [row["batch"] for row in allocation["allocations"]]
        undated = [
            b for b in used if b.estimated_expires_on is None or b.expiry_source == "unknown"
        ]
        rows.append(
            {
                "recipe_code": recipe.pk,
                "name": recipe.name,
                "complete": not missing,
                "max_servings": max(0, max_servings),
                "soon": any(b.estimated_expires_on <= soon for b in used if b not in undated),
                "coverage": float(coverage / len(needs)),
                "available": available,
                "missing_ingredients": missing_ingredients,
                "missing": [
                    {"ingredient_code": code, "grams": format(grams.normalize(), "f")}
                    for code, grams in missing.items()
                ],
                "unknown_expiry": bool(undated),
            }
        )
    return sorted(rows, key=lambda row: (-row["coverage"], row["name"]))


def get_recipe(user, code, *, inputs=None):
    """Mengambil resep yang boleh untuk pengguna sesuai preferensi dan alergi efektif.
    Gagal bila resep tidak tersedia atau data alergennya berubah atau belum lengkap."""
    groups = effective_allergens(user, inputs or {})
    recipe = (
        recipe_query(user, allergens=groups)
        .prefetch_related("recipeingredient_set__ingredient", "recipetag_set")
        .filter(pk=code)
        .first()
    )
    if recipe is None:
        raise StockError("Resep tidak tersedia atau tidak sesuai preferensi/alergi.", 404)
    if not recipe_allowed(recipe, list(recipe.recipeingredient_set.all()), groups):
        raise StockError("Data alergen berubah atau belum lengkap. Periksa profil.")
    return recipe


def recipe_requirements(recipe, servings, *, tracked_staples=(), staple=None):
    """Kebutuhan stok (gram) per bahan, daftar bahan, dan gizi untuk porsi yang diminta.
    Bumbu dasar hanya dihitung bila grupnya dipilih untuk dilacak; makanan pokok slot ikut dihitung."""
    if type(servings) is not int or not 1 <= servings <= 10:
        raise StockError("Porsi harus bilangan bulat 1–10.", 400)
    if not recipe.base_servings:
        raise StockError("Porsi dasar resep belum tersedia.", 400)
    needs, ingredients = {}, []
    nutrition = {key: Decimal(0) for key in ("calories", "protein", "carbs", "fat")}
    side = Ingredient.objects.filter(pk=staple["ingredient_code"]).first() if staple else None
    if side is not None:
        grams = Decimal(staple["grams"] * servings)
        ingredients.append(
            {
                "ingredient_code": side.pk,
                "name": f"{side.name} ({'nasi ' if side.pk == RICE_CODE else ''}pendamping)",
                "grams": str(grams),
                "tracked": True,
                "optional": False,
                "estimated": False,
            }
        )
        needs[side.pk] = grams
        for key in nutrition:
            value = getattr(side, f"{key}_per_100g")
            nutrition[key] = None if value is None else grams * Decimal(str(value)) / 100
    for link in recipe.recipeingredient_set.all():
        try:
            grams = purchase_grams(link) * Decimal(servings) / Decimal(recipe.base_servings)
            if link.unit != "g" or not grams.is_finite() or grams <= 0:
                raise ValueError
        except (ValueError, TypeError, InvalidOperation) as exc:
            raise StockError("Takaran resep belum dapat dikonversi ke gram.", 400) from exc
        is_common_staple = link.ingredient_id in ALL_STAPLE_CODES
        tracked = not link.is_optional and (
            not is_common_staple or link.ingredient_id in tracked_staples
        )
        ingredients.append(
            {
                "ingredient_code": link.ingredient_id,
                "name": link.ingredient.name,
                "grams": str(grams),
                "tracked": tracked,
                "common_staple": is_common_staple,
                "optional": link.is_optional,
                "estimated": link.quantity_status == "estimated",
            }
        )
        if tracked:
            needs[link.ingredient_id] = needs.get(link.ingredient_id, Decimal(0)) + grams
        for key in nutrition:
            value = getattr(link.ingredient, f"{key}_per_100g")
            if value is None:
                nutrition[key] = None
            elif nutrition[key] is not None:
                edible = Decimal(str(link.quantity)) * Decimal(servings) / recipe.base_servings
                nutrition[key] += edible * Decimal(str(value)) / 100
    return (
        needs,
        ingredients,
        {
            k: str(v.quantize(Decimal("0.1"))) if v is not None else None
            for k, v in nutrition.items()
        },
    )


def slot_staple(slot):
    """Makanan pokok pendamping dari snapshot slot rencana, atau None bila tanpa slot."""
    return meal_staple(slot.snapshot) if slot else None
