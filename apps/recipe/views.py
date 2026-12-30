import json
import logging
from functools import wraps
from time import perf_counter
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.cache import patch_cache_control
from rest_framework.exceptions import NotAuthenticated

from apps.catalog.models import Recipe
from apps.catalog.recipe_images import recipe_images_for
from apps.login.preferences import effective_allergens, preferences_for
from apps.pantry.services import StockError, plan_consumption
from apps.planner.models import PlannedMeal
from config.api_auth import MobileTokenAuthentication

from .models import RecipeFavorite, RecipeReview
from .services import (
    RecipeBookRateLimit,
    estimated_recipe_cost,
    get_recipe,
    guidance_condition,
    in_code_order,
    recipe_costs,
    recipe_query,
    recipe_requirements,
    reserve_recipe_book_preview,
    search_recipes,
    slot_staple,
    stock_matches,
    with_guidance,
)
from .staples import tracked_staple_codes

PRICE_LIMITS = (10000, 15000, 25000, 50000)
logger = logging.getLogger(__name__)
FILTER_SLOW_MS = 500


def api(view):
    """Decorator endpoint JSON: wajib login, POST, body JSON objek maks 40 KB.
    Error domain diubah jadi respons JSON berstatus sesuai dan hasilnya tidak di-cache."""
    @wraps(view)
    def wrapped(request):
        """Memvalidasi request, memanggil view dengan data JSON, lalu memetakan error ke status HTTP."""
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Sesimu sudah habis. Masuk lagi, ya."}, status=403)
        if request.method != "POST":
            response = JsonResponse({"error": "Ada yang nggak beres. Muat ulang halaman lalu coba lagi, ya."}, status=405)
            response["Allow"] = "POST"
            return response
        if len(request.body) > 40000:
            return JsonResponse({"error": "Data terlalu besar."}, status=413)
        try:
            if request.content_type != "application/json":
                raise ValueError("Ada yang nggak beres. Muat ulang halaman lalu coba lagi, ya.")
            data = json.loads(request.body)
            if not isinstance(data, dict):
                raise ValueError("Data harus berupa objek.")
            response = view(request, data)
        except RecipeBookRateLimit as exc:
            response = JsonResponse({"error": str(exc)}, status=429)
            response["Retry-After"] = str(exc.retry_after)
        except StockError as exc:
            response = JsonResponse({"error": str(exc)}, status=exc.status)
        except (ValueError, TypeError, RecursionError) as exc:
            response = JsonResponse(
                {"error": str(exc) if isinstance(exc, ValueError) else "Data tidak valid."},
                status=400,
            )
        patch_cache_control(response, private=True, no_store=True)
        return response

    return wrapped


@api
@transaction.atomic
def set_favorite(request, data):
    """Menandai atau melepas favorit; menandai hanya untuk resep yang lolos preferensi dan alergi."""
    from django.contrib.auth import get_user_model

    if not isinstance(data.get("recipe_code"), str) or type(data.get("favorite")) is not bool:
        raise ValueError("Kode resep dan pilihan favorit wajib diisi.")
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    recipe = Recipe.objects.filter(pk=data["recipe_code"]).first()
    if recipe is None:
        raise StockError("Resep tidak ditemukan.", 404)
    if data["favorite"]:
        get_recipe(request.user, recipe.pk)
        RecipeFavorite.objects.get_or_create(user=request.user, recipe=recipe)
    else:
        RecipeFavorite.objects.filter(user=request.user, recipe=recipe).delete()
    return JsonResponse({"favorite": data["favorite"]})


@api
def estimate_recipe_cost(request, data):
    """Endpoint estimasi biaya resep untuk 1 sampai 10 porsi; memakai kuota Buku Resep."""
    code = data.get("recipe_code")
    servings = data.get("servings")
    if not isinstance(code, str) or not 1 <= len(code) <= 100:
        raise ValueError("Kode resep tidak valid.")
    if type(servings) is not int or not 1 <= servings <= 10:
        raise ValueError("Porsi harus bilangan bulat antara 1 dan 10.")
    reserve_recipe_book_preview(request.user)
    recipe = get_recipe(request.user, code)
    return JsonResponse({"servings": servings, "cost": estimated_recipe_cost(recipe, servings)})


def _photo_request_user(request):
    """Mengembalikan user dari sesi web, atau dari header DRF Token untuk klien mobile."""
    if request.user.is_authenticated:
        return request.user
    if request.META.get("HTTP_AUTHORIZATION"):
        try:
            authenticated = MobileTokenAuthentication().authenticate(request)
        except NotAuthenticated:
            return request.user
        if authenticated is not None:
            return authenticated[0]
    return request.user


def recipe_review_photo_file(request, review_id):
    """Mengirim file foto ulasan; foto berizin yang sudah lolos moderasi dapat diakses klien
    mobile, sedangkan foto belum publik hanya untuk pemilik dan staf (sesi atau DRF token).
    Version usang ditolak, dan hanya foto publik yang boleh di-cache."""
    review = get_object_or_404(RecipeReview, pk=review_id)
    requested_version = request.GET.get("v")
    if requested_version is not None and requested_version != str(review.version):
        response = JsonResponse({"error": "Foto sudah berubah. Muat ulang halaman."}, status=404)
        patch_cache_control(response, private=True, no_store=True)
        return response
    public_photo = bool(
        review.photo
        and review.photo_permission_granted
        and review.photo_consent_at is not None
        and review.photo_moderated_at is not None
        and not review.is_hidden
        and not review.photo_is_hidden
    )
    if not public_photo:
        user = _photo_request_user(request)
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not review.photo:
            return JsonResponse({"error": "Foto tidak tersedia."}, status=404)
        if review.user_id != user.pk and not user.is_staff:
            response = JsonResponse({"error": "Foto belum tersedia untuk publik."}, status=404)
            patch_cache_control(response, private=True, no_store=True)
            return response
    try:
        response = FileResponse(review.photo.open("rb"), content_type="image/jpeg")
    except Exception as exc:
        logger.warning(
            "Recipe review photo unavailable review_id=%s storage_name=%s error=%s",
            review.pk,
            review.photo.name,
            type(exc).__name__,
        )
        return JsonResponse({"error": "Berkas foto tidak ditemukan."}, status=404)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = (
        "private, max-age=3600" if public_photo else "private, no-store"
    )
    return response


MEAL_LABELS = {
    "sarapan": "Sarapan",
    "makan_siang": "Makan siang",
    "makan_malam": "Makan malam",
}
STOCK_LABELS = {
    "best": "Paling cocok stok",
    "complete": "Stok lengkap",
    "soon": "Hampir kedaluwarsa",
}


def _log_filter(name, candidate_count, matched_count, started):
    """Mencatat durasi filter yang mahal; jadi WARNING bila mencapai FILTER_SLOW_MS."""
    duration_ms = (perf_counter() - started) * 1000
    logger.log(
        logging.WARNING if duration_ms >= FILTER_SLOW_MS else logging.INFO,
        "recipe_filter_completed filter=%s candidate_count=%d matched_count=%d duration_ms=%.1f",
        name,
        candidate_count,
        matched_count,
        duration_ms,
    )


def _allergy_counts(profile, groups):
    """Jumlah resep yang disembunyikan karena data alergennya belum ditinjau dan karena alergi."""
    if not groups:
        return {"unknown": 0, "blocked": 0}
    recipes = Recipe.objects.filter(is_active=True, is_plannable=True).distinct()
    if profile.halal_only:
        recipes = recipes.filter(recipetag__tag="halal")
    return recipes.aggregate(
        unknown=Count("pk", filter=Q(allergen_reviewed=False), distinct=True),
        blocked=Count(
            "pk",
            filter=Q(allergen_reviewed=True, allergen_groups__group__in=groups),
            distinct=True,
        ),
    )


def _active_filters(filters, term, max_price, has_profile_limits):
    """Label filter yang sedang aktif untuk ditampilkan di atas daftar resep."""
    labels = []
    if term:
        labels.append(f"Pencarian: {term}")
    if filters.get("meal") in MEAL_LABELS:
        labels.append(f"Waktu makan: {MEAL_LABELS[filters['meal']]}")
    if filters.get("stock") in STOCK_LABELS:
        labels.append(f"Stok: {STOCK_LABELS[filters['stock']]}")
    if max_price is not None:
        labels.append(f"Harga maksimal: Rp{max_price:,}".replace(",", "."))
    if filters.get("favorites") == "1":
        labels.append("Favorit saja")
    if filters.get("guidance") == "1":
        labels.append("Hanya resep dengan panduan")
    if has_profile_limits:
        labels.append("Preferensi profil (alergi/pantangan)")
    return labels


def _fill_cards(recipes, costs, stock_rows):
    """Menempelkan foto, harga, dan kecocokan stok ke tiap resep yang tampil sebagai kartu."""
    photos = recipe_images_for([recipe.pk for recipe in recipes])
    for recipe in recipes:
        recipe.photo = photos.get(recipe.pk)
        recipe.card_cost = costs.get(recipe.pk)
        match = stock_rows.get(recipe.pk)
        if match:
            recipe.stock_match = {
                **match,
                "coverage_percent": round(match["coverage"] * 100),
                "missing_names": [item["name"] for item in match["missing_ingredients"]],
            }


def _requested_slot(user, slot_id):
    """Slot rencana tersimpan milik user dari parameter `slot`, atau None bila tidak valid."""
    try:
        return (
            PlannedMeal.objects.select_related("plan")
            .filter(pk=int(slot_id), plan__user=user, plan__status="saved")
            .first()
        )
    except (ValueError, OverflowError):
        return None


def _requested_servings(raw, default):
    """Porsi 1 sampai 10 dari query string; nilai lain diganti `default`."""
    try:
        servings = int(raw)
    except (ValueError, TypeError):
        return default
    return servings if 1 <= servings <= 10 else default


def _recipe_detail(user, recipe, servings, slot):
    """Isi panel detail: bahan dan kekurangan stok, gizi, biaya, panduan, dan status favorit."""
    needs, ingredients, nutrition = recipe_requirements(
        recipe,
        servings,
        tracked_staples=tracked_staple_codes(user),
        staple=slot_staple(slot),
    )
    stock = plan_consumption(user, needs, allow_unknown_expiry=True)
    for row in ingredients:
        row["missing"] = str(stock["missing"].get(row["ingredient_code"], 0))
    return {
        "unknown_expiry": any(
            row["batch"].estimated_expires_on is None or row["batch"].expiry_source == "unknown"
            for row in stock["allocations"]
        ),
        "ingredients": ingredients,
        "nutrition": nutrition,
        "servings": servings,
        "cost": estimated_recipe_cost(recipe, servings),
        "source_url": recipe.source_url
        if recipe.source_url.startswith(("https://", "http://"))
        else "",
        "guidance": with_guidance(Recipe.objects.filter(pk=recipe.pk)).exists(),
        "complete": not stock["missing"],
        "favorite": RecipeFavorite.objects.filter(user=user, recipe=recipe).exists(),
        "steps": [line.strip() for line in recipe.instructions.splitlines() if line.strip()],
    }


def _selected_recipe(request, profile):
    """Resep yang dibuka lewat `recipe` atau `slot`: dict selected, detail, slot, selection_error."""
    selection = {"selected": None, "detail": None, "slot": None, "selection_error": None}
    code = request.GET.get("recipe")
    slot = None
    if request.GET.get("slot"):
        slot = selection["slot"] = _requested_slot(request.user, request.GET["slot"])
        if slot is None:
            selection["selection_error"] = "Menu rencana tidak ditemukan."
            return selection
        if not slot.recipe_id:
            selection["selection_error"] = "Menu di rencana ini tidak memiliki resep yang tersedia."
            return selection
        code = slot.recipe_id
    if not code:
        return selection
    try:
        selected = get_recipe(request.user, code, inputs=slot.plan.inputs if slot else None)
        selected.photo = recipe_images_for([selected.pk]).get(selected.pk)
        selection["selected"] = selected
        servings = (
            slot.servings
            if slot
            else _requested_servings(request.GET.get("servings"), profile.servings)
        )
        selection["detail"] = _recipe_detail(request.user, selected, servings, slot)
    except StockError as exc:
        selection["selection_error"] = str(exc)
    return selection


def _favorites(user, allowed_recipes):
    """20 favorit terbaru; `available` False bila resepnya tidak lagi lolos preferensi."""
    favorites = list(
        RecipeFavorite.objects.filter(user=user).select_related("recipe").order_by("-created_at")[:20]
    )
    available = set(
        allowed_recipes.filter(pk__in=[favorite.recipe_id for favorite in favorites]).values_list(
            "pk", flat=True
        )
    )
    for favorite in favorites:
        favorite.available = favorite.recipe_id in available
    return favorites


@login_required
def book_page(request):
    """Halaman Buku Resep: daftar resep dengan filter cari, waktu makan, harga, stok, dan favorit,
    plus detail resep terpilih atau slot rencana."""
    profile = preferences_for(request.user)
    groups = effective_allergens(request.user, preference=profile)
    avoided_ingredient_ids = list(profile.avoided_ingredients.values_list("pk", flat=True))
    allergy_counts = _allergy_counts(profile, groups)
    allowed_recipes = query = recipe_query(
        request.user,
        allergens=groups,
        preference=profile,
        avoided_ingredient_ids=avoided_ingredient_ids,
    )
    term = request.GET.get("q", "").strip()[:100]
    if term:
        query = search_recipes(query, term)
    meal = request.GET.get("meal", "")
    if meal in MEAL_LABELS:
        query = query.filter(meal_type=meal)
    if request.GET.get("favorites") == "1":
        query = query.filter(recipefavorite__user=request.user)
    guidance_counts = query.aggregate(
        total=Count("pk", distinct=True),
        guided=Count("pk", filter=guidance_condition(), distinct=True),
    )
    if request.GET.get("guidance") == "1":
        query = with_guidance(query)
    try:
        max_price = int(request.GET.get("max_price", ""))
    except ValueError:
        max_price = None
    if max_price not in PRICE_LIMITS:
        max_price = None
    price_candidate_count = price_unavailable_count = 0
    costs = None  # diisi filter harga; dipakai ulang untuk harga kartu
    if max_price is not None:
        started = perf_counter()
        codes = set(query.values_list("pk", flat=True))
        costs = recipe_costs(profile.servings, codes)
        price_candidate_count = len(codes)
        price_unavailable_count = len(codes) - len(costs)
        matched_codes = [code for code, cost in costs.items() if cost <= max_price]
        query = query.filter(pk__in=matched_codes)
        _log_filter("price", len(codes), len(matched_codes), started)
    stock_filter = request.GET.get("stock", "")
    stock_rows = {}
    if stock_filter in STOCK_LABELS:
        candidate_count = query.count()
        started = perf_counter()
        rows = stock_matches(request.user, profile.servings, query=query)
        _log_filter(f"stock_{stock_filter}", candidate_count, len(rows), started)
        if stock_filter == "best":
            stock_rows = {row["recipe_code"]: row for row in rows}
            query = in_code_order(query, stock_rows)
        else:
            query = query.filter(pk__in=[row["recipe_code"] for row in rows if row[stock_filter]])
    if stock_filter != "best":
        query = query.order_by("name")
    page = Paginator(query.prefetch_related("recipeingredient_set__ingredient"), 12).get_page(
        request.GET.get("page")
    )
    if costs is None:
        page_codes = {recipe.pk for recipe in page.object_list}
        costs = recipe_costs(profile.servings, page_codes) if page_codes else {}
    _fill_cards(page.object_list, costs, stock_rows)
    selection = _selected_recipe(request, profile)
    params = request.GET.copy()
    for name in ("page", "slot", "recipe", "held"):
        params.pop(name, None)
    response = render(
        request,
        "recipe/recipe.html",
        {
            **selection,
            "recipes": page,
            "favorites": _favorites(request.user, allowed_recipes),
            "unknown_count": allergy_counts["unknown"],
            "allergen_count": allergy_counts["blocked"],
            "held_count": guidance_counts["total"] - guidance_counts["guided"],
            "available_recipe_count": allowed_recipes.count(),
            "active_filters": _active_filters(
                request.GET, term, max_price, bool(groups or avoided_ingredient_ids)
            ),
            "price_unavailable_count": price_unavailable_count,
            "price_candidate_count": price_candidate_count,
            "guidance_only": request.GET.get("guidance") == "1",
            "q": term,
            "meal": meal,
            "max_price": max_price,
            "price_limits": PRICE_LIMITS,
            "profile_servings": profile.servings,
            "staple": slot_staple(selection["slot"]),
            "filters": request.GET,
            "query_params": urlencode(params, doseq=True),
        },
    )
    patch_cache_control(response, private=True, no_store=True)
    return response
