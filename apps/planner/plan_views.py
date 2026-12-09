import json
import secrets
from copy import deepcopy
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal
from functools import wraps
from uuid import UUID

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.text import slugify
from django.views.decorators.http import require_GET

from apps.catalog.allergens import unsafe_schedule
from apps.catalog.recipe_images import recipe_images_for
from apps.login.preferences import (
    effective_allergens,
    effective_preferences,
    non_halal_schedule,
    planner_defaults,
)

from .forms import PlanMetadataForm, PlannerForm
from .models import BudgetPlan, PlanPreview
from .planner import MEALS, build_plan, replacement_options
from .services import (
    JAKARTA,
    MAX_START_DAYS,
    PlanConflict,
    PreviewRateLimit,
    account_recent_recipe_codes,
    apply_preview,
    check_draft_state,
    check_version,
    clean_inputs,
    cooked_slots,
    draft_is_clean,
    expiring_stock_codes,
    make_preview,
    purchases_to_pantry,
    reserve_preview,
    save_plan,
    schedule_codes,
    stock_context,
    stored_inputs,
    write_draft,
)
from .shopping_pdf import shopping_list_pdf
from .snapshots import net_total, thaw

NUTRITION_RINGS = (
    ("calories", "kkal", "", Decimal(2150), "energy"),
    ("protein", "protein", " g", Decimal(60), "protein"),
    ("carbs", "karbo", " g", Decimal(325), "carbs"),
    ("fat", "lemak", " g", Decimal(67), "fat"),
)


def nutrition_rings(nutrition):
    """Nilai gizi harian per orang beserta persentasenya terhadap acuan ALG, maksimal 100%."""
    return [
        {
            "key": key,
            "label": label,
            "value": f"{nutrition[field]}{unit}",
            "reference": f"{reference}{unit}",
            "percent": min(100, int(Decimal(str(nutrition[field])) * 100 / reference)),
        }
        for field, label, unit, reference, key in NUTRITION_RINGS
    ]


SHOPPING_SUMMARY = (
    ("protein", "Protein"),
    ("karbohidrat", "Karbohidrat"),
    ("sayur", "Sayur"),
    ("buah", "Buah"),
    ("lainnya", "Bumbu & Lainnya"),
)


def shopping_summary(groups):
    """Jumlah item dan subtotal per kategori ringkasan, urut sesuai SHOPPING_SUMMARY; kategori
    yang tidak dikenal masuk "lainnya"."""
    keys = {key for key, _ in SHOPPING_SUMMARY}
    totals = {}
    for group in groups:
        key = group["name"].casefold()
        key = key if key in keys else "lainnya"
        count, subtotal = totals.get(key, (0, Decimal(0)))
        totals[key] = (count + len(group["items"]), subtotal + group["subtotal"])
    return [
        {"key": key, "label": label, "count": totals[key][0], "subtotal": totals[key][1]}
        for key, label in SHOPPING_SUMMARY
        if key in totals
    ]


def annotated_groups(user, plan, result, display_schedule):
    """Kelompok belanja dengan info pantry terkini dan subtotal per kelompok, plus total hemat."""
    groups, saving = pantry_annotations(user, plan, result, display_schedule)
    for group in groups:
        group["subtotal"] = sum(Decimal(str(item["cost"])) for item in group["items"])
    return groups, saving


NOT_FOUND_MESSAGE = "Rencana tidak ditemukan atau sudah diganti. Muat ulang halaman."


def owned_plan(request, plan_id):
    """Mengambil rencana milik user yang login; rencana user lain diperlakukan sebagai 404."""
    return get_object_or_404(BudgetPlan, pk=plan_id, user=request.user)


def required_version(data, field="version"):
    """Membaca nomor versi wajib dari data form; harus string angka ASCII, selain itu ValueError."""
    value = data.get(field)
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError("Versi rencana wajib dikirim. Muat ulang halaman sebelum melanjutkan.")
    return int(value)


def preview_data(preview):
    """Menyusun JSON preview untuk dialog: total sebelum dan sesudah, selisih, kelebihan budget,
    jadwal, ringkasan belanja, dan gizi."""
    previous, result = thaw(preview.plan.snapshot), thaw(preview.snapshot)
    budget = int(preview.inputs["budget"])
    return {
        "id": str(preview.pk),
        "apply_url": reverse("planner:apply_preview", args=[preview.pk]),
        "before": int(result.get("previous_net_total", net_total(previous))),
        "after": int(net_total(result)),
        "delta": int(net_total(result) - result.get("previous_net_total", net_total(previous))),
        "budget": budget,
        "over_budget": max(0, int(net_total(result)) - budget),
        "title": preview.plan.title,
        "days": preview.inputs["days"],
        "servings": preview.inputs["servings"],
        "previous_days": preview.plan.inputs.get("days"),
        "previous_servings": preview.plan.inputs.get("servings"),
        "schedule": result["schedule"],
        "summary": [
            {"key": row["key"], "label": row["label"], "count": row["count"]}
            for row in shopping_summary(
                {**group, "subtotal": sum(Decimal(str(item["cost"])) for item in group["items"])}
                for group in result["shopping_groups"]
            )
        ],
        "shopping_groups": result["shopping_groups"],
        "nutrition": result["nutrition"],
        "nutrition_targets_set": bool(result.get("protein_floor") or result.get("calorie_cap")),
        "preference_notes": result.get("preference_notes", []),
    }


def pantry_annotations(user, plan, result, display_schedule):
    """Info pantry terkini (stok terpakai, sisa beli, bahan hampir kedaluwarsa) hanya untuk tampilan;
    tidak pernah ditulis ke snapshot rencana."""
    from apps.catalog.models import RecipeIngredient
    from apps.pantry.services import stock_for_planning

    context = stock_context(user, plan) if plan is not None else None
    live = context["stock"] if context else stock_for_planning(user)
    stock, undated = {}, set()
    for code, grams, expires in live:
        stock[code] = stock.get(code, Decimal(0)) + grams
        if expires is None:
            undated.add(code)
    if plan is not None and live:
        try:
            quote = build_plan(
                **clean_inputs(
                    {**plan.inputs, **effective_preferences(user, plan.inputs)}
                ).cleaned_data,
                fixed_schedule=schedule_codes(result),
                **context,
            )
            stock = {
                row["ingredient_code"]: Decimal(row["from_stock"])
                for group in quote["shopping_groups"]
                for row in group["items"]
            }
        except ValueError:
            pass
    added = {
        item.ingredient_id: item.added_to_pantry_at
        for item in (plan.shopping_items.all() if plan else ())
    }
    groups, saving = deepcopy(result["shopping_groups"]), 0
    for group in groups:
        for item in group["items"]:
            need = Decimal(str(item["quantity"]))
            have = min(stock.get(item["ingredient_code"], Decimal(0)), need)
            item["in_pantry"] = int(have)
            item["unknown_expiry"] = have > 0 and item["ingredient_code"] in undated
            item["to_buy"] = max(0, int((need - have).to_integral_value(rounding=ROUND_CEILING)))
            item["added_to_pantry"] = bool(added.get(item["ingredient_code"]))
            if have > 0 and need > 0:
                saving += int(Decimal(item["cost"]) * have / need)
    priority = expiring_stock_codes(user)
    codes = {meal["recipe_code"] for day in display_schedule for meal in day["meals"]}
    uses = {}
    for link in RecipeIngredient.objects.filter(
        recipe_id__in=codes, ingredient_id__in=priority
    ).select_related("ingredient"):
        uses.setdefault(link.recipe_id, []).append(link.ingredient.name)
    for day in display_schedule:
        for meal in day["meals"]:
            meal["expiring_stock"] = sorted(uses.get(meal["recipe_code"], []))
    return groups, saving // 100 * 100


def landing_prefill(query):
    """Budget, hari, orang, dan waktu makan yang dibawa dari kalkulator landing page; nilai bukan
    angka diabaikan."""
    raw = {key: query.get(key, "") for key in ("budget", "days", "servings")}
    raw["budget"] = raw["budget"].replace(".", "")
    values = {key: int(text) for key, text in raw.items() if text.isascii() and text.isdigit()}
    meals = [meal for meal in query.getlist("meal_types") if meal in MEALS]
    if meals:
        values["meal_types"] = meals
    return values


REMEMBERED_PLAN = "planner_plan"


def remembered_plan(request):
    """Rencana terakhir yang dibuka user (dicatat di session), atau None jika tidak ada atau
    bukan miliknya."""
    plan_id = request.session.get(REMEMBERED_PLAN)
    if not plan_id:
        return None
    return BudgetPlan.objects.filter(pk=plan_id, user=request.user).first()


def remember_plan(request, plan):
    """Mencatat id rencana yang sedang dibuka di session; None menghapus catatan tersebut."""
    if plan is None:
        request.session.pop(REMEMBERED_PLAN, None)
    else:
        request.session[REMEMBERED_PLAN] = str(plan.pk)


def account_page(request, builder):
    """Halaman utama planner: GET menampilkan rencana, POST membuat draft baru atau preview untuk
    rencana tersimpan; versi dan draft dicek agar tidak menimpa perubahan lain."""
    plan = None
    prefill = landing_prefill(request.GET) if request.method == "GET" else {}
    requested = request.POST.get("plan_id") if request.method == "POST" else request.GET.get("plan")
    starts_fresh = request.GET.get("new") == "1" or prefill or request.GET.get("hilang") == "1"
    remembered = (
        remembered_plan(request)
        if request.method == "GET" and not requested and not starts_fresh
        else None
    )
    if requested:
        try:
            plan = owned_plan(request, UUID(requested))
        except (ValueError, TypeError, Http404):
            return redirect(reverse("planner:show_planner") + "?hilang=1")
    plan_inputs = {"rice": "no", **plan.inputs} if plan else None
    initial = (
        plan_inputs
        if plan
        else {
            "budget": 150000,
            "days": 3,
            "servings": 2,
            "meal_types": ["sarapan", "makan_siang", "makan_malam"],
            "targets": ["seimbang"],
            **planner_defaults(request.user),
            **prefill,
        }
    )
    form = PlannerForm(
        request.POST if request.method == "POST" else plan_inputs,
        initial=initial,
    )
    result = thaw(plan.snapshot) if plan else None
    if result:
        result.setdefault("net_total", result["total"])
    if plan and request.method == "GET":
        form.is_valid()
    error, pending = None, None
    status, retry_after = 200, None
    if request.method == "POST" and form.is_valid():
        form.cleaned_data.update(
            effective_preferences(request.user, plan.inputs if plan else {}, form.cleaned_data)
        )
        try:
            expected = required_version(request.POST) if plan else None
            draft_id, draft_version, replace_draft = None, None, False
            if plan is None:
                raw_id = request.POST.get("replace_draft_id")
                if raw_id:
                    try:
                        draft_id = UUID(raw_id)
                    except ValueError:
                        raise PlanConflict(
                            "Draft sudah berubah. Muat ulang halaman sebelum melanjutkan."
                        ) from None
                    draft_version = required_version(request.POST, "replace_draft_version")
                existing = BudgetPlan.objects.filter(user=request.user, status="draft").first()
                replace_draft = request.POST.get("replace_draft") == "1"
                if existing and draft_is_clean(existing):
                    # Draft tersembunyi (sudah tersimpan tanpa perubahan) boleh diganti langsung.
                    draft_id, draft_version, replace_draft = existing.pk, existing.version, True
                check_draft_state(existing, draft_id, draft_version)
                if existing and not replace_draft:
                    raise PlanConflict(
                        "Setujui penggantian draft atau simpan draft terlebih dahulu."
                    )
            if plan:
                check_version(plan, expected)
            if plan and plan.status == "saved":
                pending = preview_data(
                    make_preview(
                        plan,
                        expected,
                        {
                            "action": "parameters",
                            "inputs": stored_inputs(form),
                        },
                    )
                )
                form = clean_inputs(plan.inputs)
            else:
                prior = schedule_codes(result) if result else []
                recent = account_recent_recipe_codes(request.user)
                with transaction.atomic():
                    reserve_preview(request.user)
                candidate = builder(
                    **form.cleaned_data,
                    recent_recipe_codes=recent,
                    prior_slot_recipes={
                        meal: [slots.get(meal) for slots in prior]
                        for meal in form.cleaned_data["meal_types"]
                    },
                    seed=secrets.randbits(32),
                    **stock_context(request.user, plan),
                )
                result = candidate
                if candidate["within_budget"]:
                    plan = write_draft(
                        request.user,
                        stored_inputs(form),
                        candidate,
                        previous=plan,
                        expected_version=expected,
                        source=plan.source_plan if plan and plan.status == "draft" else None,
                        replace_draft=replace_draft,
                        expected_draft_id=draft_id,
                        expected_draft_version=draft_version,
                    )
                    response = redirect(reverse("planner:show_planner") + f"?plan={plan.pk}#hasil")
                    patch_cache_control(response, private=True, no_store=True)
                    return response
        except PreviewRateLimit as exc:
            error, status = str(exc), 429
            retry_after = exc.retry_after
        except PlanConflict as exc:
            error, status = str(exc), 409
        except ValueError as exc:
            error = str(exc)
            status = 400
    display_schedule = deepcopy(result["schedule"]) if result else []
    display_recipe_codes = [
        meal["recipe_code"]
        for day in display_schedule
        for meal in day["meals"]
    ]
    display_photos = recipe_images_for(display_recipe_codes)
    for day in display_schedule:
        for meal in day["meals"]:
            meal["photo"] = display_photos.get(meal["recipe_code"])
    if result and plan:
        for day in display_schedule:
            day["date"] = plan.starts_on + timedelta(days=day["number"] - 1)
        slots = {(item.day, item.meal_type): item for item in plan.meals.all()}
        cooked = {(item.day, item.meal_type) for item in cooked_slots(plan)}
        for day in display_schedule:
            for meal in day["meals"]:
                item = slots.get((day["number"], meal["type"]))
                if item:
                    meal["planned_meal_id"] = item.pk if plan.status == "saved" else None
                    meal["cooked"] = (item.day, item.meal_type) in cooked
                    meal["skipped"] = item.status == "skipped"
    shopping_groups, pantry_saving = (
        annotated_groups(request.user, plan, result, display_schedule)
        if result and result.get("within_budget")
        else (None, 0)
    )
    rice_value = form["rice"].value() or "no"
    legacy_rice = dict(PlannerForm.LEGACY_RICE_CHOICES)
    staple_options = [
        *([(rice_value, legacy_rice[rice_value])] if rice_value in legacy_rice else []),
        *PlannerForm.STAPLE_CHOICES,
    ]
    avoid_terms = [
        term.strip() for term in str(form["exclude_ingredients"].value() or "").split(",")
    ]
    today = timezone.localdate(timezone=JAKARTA)
    response = render(
        request,
        "planner/planner.html",
        {
            "form": form,
            "result": result,
            "display_schedule": display_schedule,
            "shopping_groups": shopping_groups,
            "pantry_saving": pantry_saving,
            "staple_options": staple_options,
            "rice_value": rice_value,
            "avoid_count": len([term for term in avoid_terms if term]),
            "item_count": sum(len(group["items"]) for group in shopping_groups or ()),
            "start_value": plan.starts_on
            if plan and (plan.status == "saved" or plan.source_plan_id)
            else max(today, plan.starts_on if plan else today),
            "start_min": min(today, plan.starts_on) if plan else today,
            "plan_missing": request.GET.get("hilang") == "1",
            "remembered_url": reverse("planner:show_planner") + f"?plan={remembered.pk}#hasil"
            if remembered
            else "",
            "start_max": today + timedelta(days=MAX_START_DAYS),
            "date_locked": bool(plan and cooked_slots(plan)),
            "shopping_summary": shopping_summary(shopping_groups or ()),
            "pantry_items": [
                item
                for group in shopping_groups or ()
                for item in group["items"]
                if not item["added_to_pantry"] and item["to_buy"] != 0
            ],
            "nutrition_rings": nutrition_rings(result["nutrition"])
            if result and result.get("within_budget")
            else [],
            "error": error,
            "plan": plan,
            "pending_preview": pending,
            "saved_plans": [
                setattr(saved, "net_total", net_total(thaw(saved.snapshot))) or saved
                for saved in BudgetPlan.objects.filter(user=request.user, status="saved")
            ],
            "active_draft": active_draft
            if (active_draft := BudgetPlan.objects.filter(user=request.user, status="draft").first())
            and not draft_is_clean(active_draft)
            else None,
            "allergy_warning": bool(
                result
                and unsafe_schedule(
                    schedule_codes(result),
                    effective_allergens(request.user, plan.inputs if plan else {}),
                )
            ),
            "halal_warning": bool(
                result
                and effective_preferences(request.user)["halal_only"]
                and non_halal_schedule(schedule_codes(result))
            ),
        },
        status=status,
    )
    patch_cache_control(response, private=True, no_store=True)
    if retry_after is not None:
        response["Retry-After"] = str(retry_after)
    if request.method == "GET" and remembered is None:
        remember_plan(request, plan)
    return response


def plan_api(view):
    """Decorator endpoint JSON rencana: wajib login, POST, dan body JSON maks 8000 byte; error
    layanan diubah jadi respons JSON dengan status yang sesuai."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        """Memvalidasi request, memanggil view dengan payload, lalu memetakan exception ke
        401/405/415/413/429/409/404/400."""
        if not request.user.is_authenticated:
            return JsonResponse(
                {
                    "error": "Masuk dulu untuk mengatur rencana makan, ya.",
                    "login_url": reverse("login:login") + "?next=" + reverse("planner:show_planner"),
                },
                status=401,
            )
        if request.method != "POST":
            response = JsonResponse({"error": "Ada yang nggak beres. Muat ulang halaman lalu coba lagi, ya."}, status=405)
            response["Allow"] = "POST"
            return response
        if request.content_type != "application/json":
            return JsonResponse({"error": "Kirim sebagai JSON."}, status=415)
        if len(request.body) > 8000:
            return JsonResponse({"error": "Data terlalu besar."}, status=413)
        try:
            payload = json.loads(request.body)
            if not isinstance(payload, dict):
                raise ValueError("Format data tidak valid.")
            response = view(request, payload, *args, **kwargs)
        except PreviewRateLimit as exc:
            response = JsonResponse({"error": str(exc), "retry_after": exc.retry_after}, status=429)
            response["Retry-After"] = str(exc.retry_after)
        except PlanConflict as exc:
            response = JsonResponse({"error": str(exc)}, status=409)
        except (Http404, BudgetPlan.DoesNotExist, PlanPreview.DoesNotExist):
            response = JsonResponse({"error": NOT_FOUND_MESSAGE}, status=404)
        except (ValueError, UnicodeDecodeError) as exc:
            response = JsonResponse(
                {
                    "error": str(exc)
                    if not isinstance(exc, json.JSONDecodeError)
                    else "JSON tidak valid."
                },
                status=400,
            )
        patch_cache_control(response, private=True, no_store=True)
        return response

    return wrapped


@plan_api
def preview_plan(request, payload, plan_id):
    """Endpoint: membuat preview perubahan rencana dari payload dan mengembalikan datanya."""
    plan = owned_plan(request, plan_id)
    preview = make_preview(plan, payload.get("version"), payload)
    return JsonResponse(preview_data(preview))


@plan_api
def apply_plan_preview(request, payload, preview_id):
    """Endpoint: menerapkan preview milik user menjadi draft (opsional dengan budget baru) dan
    mengembalikan URL draft tersebut."""
    get_object_or_404(PlanPreview, pk=preview_id, plan__user=request.user)
    draft = apply_preview(request.user, preview_id, new_budget=payload.get("new_budget"))
    return JsonResponse({"url": reverse("planner:show_planner") + f"?plan={draft.pk}#hasil"})


@plan_api
def save_account_plan(request, payload, plan_id):
    """Endpoint: memvalidasi judul dan tanggal mulai lalu menyimpan rencana; `replace_original`
    menentukan apakah rencana asal ditimpa."""
    owned_plan(request, plan_id)
    if not isinstance(payload.get("title"), str):
        raise ValueError("Judul harus berupa teks.")
    form = PlanMetadataForm(payload)
    if not form.is_valid():
        return JsonResponse(
            {
                "error": next(iter(form.errors.values()))[0],
                "fields": form.errors.get_json_data(),
            },
            status=400,
        )
    replace = payload.get("replace_original", False)
    if not isinstance(replace, bool):
        raise ValueError("Pilihan penyimpanan tidak valid.")
    plan = save_plan(
        request.user, plan_id, payload.get("version"), **form.cleaned_data, replace_original=replace
    )
    return JsonResponse({"url": reverse("planner:show_planner") + f"?plan={plan.pk}#hasil", "id": str(plan.pk)})


@plan_api
def add_plan_purchases(request, payload, plan_id):
    """Endpoint: memasukkan item belanja yang dipilih ke pantry dan mengembalikan status 201."""
    owned_plan(request, plan_id)
    response = purchases_to_pantry(
        request.user, plan_id, payload.get("version"), payload.get("items")
    )
    return JsonResponse({**response, "pantry_url": reverse("pantry:show_pantry")}, status=201)


@plan_api
def delete_account_plan(request, payload, plan_id):
    """Endpoint: menghapus rencana setelah versi dicek; baris user dan rencana dikunci agar tidak
    bentrok dengan request lain."""
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        plan = get_object_or_404(
            BudgetPlan.objects.select_for_update(), pk=plan_id, user=request.user
        )
        check_version(plan, payload.get("version"))
        plan.delete()
    return JsonResponse({"url": reverse("planner:show_planner") + "#rencana-saya"})


@login_required
@require_GET
def shopping_list_download(request, plan_id):
    """Mengunduh daftar belanja rencana sebagai PDF; rencana yang melebihi budget dianggap 404."""
    plan = owned_plan(request, plan_id)
    result = thaw(plan.snapshot)
    if not result.get("within_budget"):
        raise Http404("Rencana belum memenuhi budget.")
    schedule = deepcopy(result["schedule"])
    groups, _ = annotated_groups(request.user, plan, result, schedule)
    response = HttpResponse(
        shopping_list_pdf(plan, result, groups, schedule), content_type="application/pdf"
    )
    filename = f"belanja-{slugify(plan.title) or 'rencana'}.pdf"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    patch_cache_control(response, private=True, no_store=True)
    return response


def recipe_alternatives(request, plan_id):
    """Endpoint GET: daftar resep pengganti untuk satu slot menu yang belum dimasak; memakai kuota
    preview yang sama (rate limit)."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Masuk terlebih dahulu."}, status=401)
    if request.method != "GET":
        return JsonResponse({"error": "Ada yang nggak beres. Muat ulang halaman lalu coba lagi, ya."}, status=405)
    try:
        plan = owned_plan(request, plan_id)
        day = int(request.GET.get("day", "0"))
        meal = request.GET.get("meal", "")
        snapshot = thaw(plan.snapshot)
        slots = schedule_codes(snapshot)
        if not 1 <= day <= len(slots) or meal not in slots[day - 1]:
            raise ValueError("Slot menu tidak valid.")
        if any(item.day == day and item.meal_type == meal for item in cooked_slots(plan)):
            raise ValueError("Menu sudah dimasak.")
        with transaction.atomic():
            reserve_preview(request.user)
        recipes = replacement_options(
            **clean_inputs(
                {**plan.inputs, **effective_preferences(request.user, plan.inputs)}
            ).cleaned_data,
            schedule=slots,
            day=day,
            meal=meal,
            current_total=net_total(snapshot),
            **stock_context(request.user, plan),
        )
        response = JsonResponse({"recipes": recipes, "version": plan.version})
    except PreviewRateLimit as exc:
        response = JsonResponse({"error": str(exc), "retry_after": exc.retry_after}, status=429)
        response["Retry-After"] = str(exc.retry_after)
    except Http404:
        response = JsonResponse({"error": NOT_FOUND_MESSAGE}, status=404)
    except ValueError as exc:
        response = JsonResponse({"error": str(exc)}, status=400)
    patch_cache_control(response, private=True, no_store=True)
    return response
