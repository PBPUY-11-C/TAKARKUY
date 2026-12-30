"""Tombol "Sudah dimasak": mengurangi stok pantry untuk satu menu rencana, dan pembatalannya."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.catalog.models import Recipe
from apps.pantry.services import (
    consume,
    eligible_stock,
    operation,
    plan_consumption,
    restore_consumption,
)
from apps.recipe.models import CookingHistory
from apps.recipe.services import recipe_requirements
from apps.recipe.staples import tracked_staple_codes

from .models import PlannedMeal
from .planner import meal_staple
from .services import JAKARTA, PlanConflict, cooked_slots, reserved_stock

COOK_AHEAD_DAYS = 1


def can_cook(status, scheduled_on, today):
    """Menu yang belum dimasak boleh ditandai mulai sehari sebelum jadwalnya (masak malam untuk
    besok). Hari lewat tetap boleh; hari yang lebih jauh tidak, agar stok belanjaan yang belum
    dipakai tidak ikut terpotong."""
    return status == "planned" and scheduled_on <= today + timedelta(days=COOK_AHEAD_DAYS)


def can_undo(cooked_at, today):
    """Hanya bisa dibatalkan di hari (WIB) yang sama dengan saat ditandai."""
    return cooked_at is not None and timezone.localdate(cooked_at, JAKARTA) == today


def meal_states(plan):
    """Status tiap menu per (hari, waktu makan) untuk klien. Menu draft tidak bisa ditandai, tetapi
    menu yang sudah dimasak di rencana asalnya tetap tampil dimasak."""
    today = timezone.localdate(timezone=JAKARTA)
    saved = plan.status == "saved"
    cooked = {(meal.day, meal.meal_type) for meal in cooked_slots(plan)}
    states = {}
    for meal in plan.meals.annotate(cooked_at=Max("cookinghistory__cooked_at")):
        slot = (meal.day, meal.meal_type)
        states[slot] = {
            "slot_id": meal.pk,
            "status": "cooked" if slot in cooked else meal.status,
            "cooked_at": meal.cooked_at and timezone.localtime(meal.cooked_at, JAKARTA),
            "can_cook": saved and can_cook(meal.status, meal.scheduled_on, today),
            "can_undo": saved and can_undo(meal.cooked_at, today),
        }
    return states


def _locked_meal(user, meal_id):
    """Menu dari rencana tersimpan milik user, terkunci. Baris user dikunci lebih dulu, urutan yang
    sama dengan semua perubahan rencana dan pantry."""
    get_user_model().objects.select_for_update().get(pk=user.pk)
    return (
        PlannedMeal.objects.select_for_update(of=("self",))
        .select_related("plan")
        .get(pk=meal_id, plan__user=user, plan__status="saved")
    )


def _grams(value):
    """Gram untuk JSON, paling banyak satu angka desimal."""
    return float(round(value, 1))


def _allocate(user, meal, needs, today):
    """Alokasi FEFO untuk stok yang benar-benar boleh dipakai menu ini, beserta kekurangannya.
    Stok yang dipesan rencana tersimpan lain tidak disentuh."""
    stock = defaultdict(Decimal)
    for batch in eligible_stock(user, allow_unknown_expiry=True).filter(ingredient_id__in=needs):
        stock[batch.ingredient_id] += batch.quantity * batch.grams_per_unit
    reserved = reserved_stock(user, meal.plan, today)
    usable = {
        code: min(need, max(Decimal(0), stock[code] - reserved.get(code, 0)))
        for code, need in needs.items()
    }
    allocation = plan_consumption(
        user,
        {code: grams for code, grams in usable.items() if grams},
        allow_unknown_expiry=True,
        lock=True,
    )
    unweighed = {
        batch.ingredient_id
        for batch in plan_consumption(user, needs, allow_unknown_expiry=True)["manual_batches"]
    }
    short = {}
    for code, need in needs.items():
        # Stok belanjaan dicatat per gram utuh; selisih di bawah 1 g bukan kekurangan.
        if need - usable[code] >= 1:
            short[code] = (
                "reserved"
                if stock[code] > usable[code]
                else "unknown_weight"
                if code in unweighed
                else "not_enough"
            )
    return allocation["allocations"], usable, short


@transaction.atomic
def cook_meal(user, meal_id, key, recipe_code):
    """Menandai satu menu sudah dimasak dan mengurangi stok yang ada; bahan yang kurang dilaporkan,
    bukan ditolak. Idempoten: kunci yang sama atau menu yang sudah dimasak mengembalikan hasil yang
    sama tanpa mengurangi stok lagi."""
    meal = _locked_meal(user, meal_id)
    event, replay = operation(user, key, "cook", {"meal": meal_id, "recipe_code": recipe_code})
    if replay:
        if meal.status != "cooked":
            raise PlanConflict("Tanda dimasak ini sudah dibatalkan. Muat ulang rencanamu, ya.")
        return event.response
    if meal.recipe_id != recipe_code:
        raise PlanConflict("Menu ini sudah diganti. Muat ulang rencanamu dulu, ya.")
    if meal.status == "cooked":
        history = (
            CookingHistory.objects.select_related("operation").filter(planned_meal=meal).first()
        )
        if history is None or not history.operation.response:
            raise PlanConflict("Menu ini sudah ditandai dimasak.")
        event.delete()
        return history.operation.response
    today = timezone.localdate(timezone=JAKARTA)
    if meal.status != "planned":
        raise PlanConflict("Menu ini dilewati, jadi tidak bisa ditandai dimasak.")
    if not can_cook(meal.status, meal.scheduled_on, today):
        raise PlanConflict("Menu ini baru bisa ditandai dimasak mulai sehari sebelum jadwalnya.")
    recipe = Recipe.objects.prefetch_related("recipeingredient_set__ingredient").get(
        pk=meal.recipe_id
    )
    needs, ingredients, nutrition = recipe_requirements(
        recipe,
        meal.servings,
        tracked_staples=tracked_staple_codes(user),
        staple=meal_staple(meal.snapshot),
    )
    allocations, usable, short = _allocate(user, meal, needs, today)
    consume(allocations, event)
    names = {row["ingredient_code"]: row["name"] for row in ingredients}
    name = meal.snapshot.get("name") or recipe.name
    history = CookingHistory.objects.create(
        user=user,
        recipe=recipe,
        planned_meal=meal,
        operation=event,
        recipe_name=name,
        servings=meal.servings,
        snapshot={"ingredients": ingredients, "nutrition": nutrition},
    )
    meal.status = "cooked"
    meal.save(update_fields=["status"])
    event.response = {
        "slot_id": meal.pk,
        "plan_id": str(meal.plan_id),
        "recipe_code": recipe.pk,
        "name": name,
        "servings": meal.servings,
        "status": "cooked",
        "cooked_at": timezone.localtime(history.cooked_at, JAKARTA).isoformat(),
        "used": [
            {"ingredient_code": code, "name": names[code], "grams": _grams(grams)}
            for code, grams in usable.items()
            if grams
        ],
        "short": [
            {
                "ingredient_code": code,
                "name": names[code],
                "needed_grams": _grams(needs[code]),
                "short_grams": _grams(needs[code] - usable[code]),
                "reason": reason,
            }
            for code, reason in short.items()
        ],
    }
    event.save(update_fields=["response"])
    return event.response


@transaction.atomic
def undo_cook(user, meal_id):
    """Membatalkan "Sudah dimasak" di hari yang sama: stok kembali ke batch asalnya, riwayat masak
    dihapus, dan menu kembali `planned`. Mengulang pembatalan tidak mengubah apa pun."""
    meal = _locked_meal(user, meal_id)
    if meal.status == "cooked":
        history = (
            CookingHistory.objects.select_related("operation").filter(planned_meal=meal).first()
        )
        today = timezone.localdate(timezone=JAKARTA)
        if history is None or not can_undo(history.cooked_at, today):
            raise PlanConflict(
                "Hanya bisa dibatalkan di hari yang sama saat menu ditandai dimasak."
            )
        event, _ = operation(
            user, uuid5(NAMESPACE_URL, f"takarkuy:uncook:{history.pk}"), "uncook", {"meal": meal_id}
        )
        restore_consumption(history.operation, event)
        history.delete()
        meal.status = "planned"
        meal.save(update_fields=["status"])
    return {"slot_id": meal.pk, "plan_id": str(meal.plan_id), "status": meal.status}
