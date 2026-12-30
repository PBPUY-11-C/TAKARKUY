"""Endpoint REST Modul 1 untuk aplikasi mobile; logikanya memakai services yang sama dengan web."""

import secrets
from functools import wraps
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.cache import patch_cache_control
from drf_spectacular.utils import OpenApiParameter
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.login.preferences import effective_preferences
from apps.pantry.serializers import SavedItemsSerializer
from apps.pantry.services import StockError
from config.api_schema import api_schema

from .cooking import cook_meal, undo_cook
from .forms import PlanMetadataForm
from .models import BudgetPlan, PlannedMeal, PlanPreview
from .plan_views import NOT_FOUND_MESSAGE, preview_data, recipe_alternatives
from .planner import build_plan
from .serializers import (
    AlternativesSerializer,
    BudgetPlanDetailSerializer,
    BudgetPlanSerializer,
    CookedMealSerializer,
    CookSerializer,
    MealStateSerializer,
    PlanDeletedSerializer,
    PlanInputSerializer,
    PlanSaveSerializer,
    PlanVersionSerializer,
    PreviewApplySerializer,
    PreviewRequestSerializer,
    PreviewResultSerializer,
    PurchasesSerializer,
    SlotQuerySerializer,
)
from .services import (
    PlanConflict,
    PreviewRateLimit,
    account_recent_recipe_codes,
    apply_preview,
    check_draft_state,
    clean_inputs,
    draft_is_clean,
    make_preview,
    purchases_to_pantry,
    remove_plan,
    reserve_preview,
    save_plan,
    stock_context,
    stored_inputs,
    write_draft,
)


def planner_errors(view):
    """Mengubah error layanan planner menjadi respons JSON {"error": ...} dengan status yang sesuai,
    dan menandai respons agar tidak di-cache karena berisi data pribadi."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        """Menjalankan view lalu memetakan 429/409/404/400."""
        try:
            response = view(request, *args, **kwargs)
        except PreviewRateLimit as exc:
            response = Response({"error": str(exc), "retry_after": exc.retry_after}, status=429)
            response["Retry-After"] = str(exc.retry_after)
        except PlanConflict as exc:
            response = Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
        except StockError as exc:
            response = Response({"error": str(exc)}, status=exc.status)
        except PlannedMeal.DoesNotExist:
            response = Response(
                {"error": "Menu tidak ditemukan. Muat ulang rencanamu dulu, ya."},
                status=status.HTTP_404_NOT_FOUND,
            )
        except (Http404, BudgetPlan.DoesNotExist):
            response = Response({"error": NOT_FOUND_MESSAGE}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as exc:
            response = Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        patch_cache_control(response, private=True, no_store=True)
        return response

    return wrapped


def json_object(request):
    """Body request harus objek JSON; list atau nilai lain ditolak 400."""
    if not isinstance(request.data, dict):
        raise ValueError("Format data tidak valid.")
    return request.data


def plan_response(request, plan, status=status.HTTP_200_OK):
    """Detail rencana; request dibutuhkan untuk membuat URL foto absolut."""
    return Response(BudgetPlanDetailSerializer(plan, context={"request": request}).data, status)


def owned_plan(request, plan_id):
    """Rencana milik user yang login; milik user lain diperlakukan sebagai 404."""
    return get_object_or_404(BudgetPlan, pk=plan_id, user=request.user)


@api_schema({200: BudgetPlanSerializer(many=True)}, methods=["GET"])
@api_schema(
    {201: BudgetPlanDetailSerializer}, 400, 409, 429, methods=["POST"], request=PlanInputSerializer
)
@api_view(["GET", "POST"])
@planner_errors
def plan_list(request):
    """GET: daftar rencana milik user. POST: menyusun menu dari input planner lalu menyimpannya
    sebagai draft; draft lama hanya diganti bila `replace_draft` disetujui."""
    if request.method == "GET":
        plans = BudgetPlan.objects.filter(user=request.user).select_related("source_plan")
        # Draft yang isinya sama dengan rencana tersimpan asalnya tidak ditampilkan agar tidak ganda.
        plans = [plan for plan in plans if plan.status != "draft" or not draft_is_clean(plan)]
        return Response(BudgetPlanSerializer(plans, many=True).data)

    data = json_object(request)
    form = clean_inputs(data)
    form.cleaned_data.update(effective_preferences(request.user, {}, form.cleaned_data))
    replace = data.get("replace_draft") is True
    try:
        draft_id = UUID(data["replace_draft_id"]) if data.get("replace_draft_id") else None
    except (AttributeError, TypeError, ValueError):
        raise PlanConflict("Draft sudah berubah. Muat ulang sebelum melanjutkan.") from None
    draft_version = data.get("replace_draft_version")
    existing = BudgetPlan.objects.filter(user=request.user, status="draft").first()
    if existing and draft_is_clean(existing):
        # Draft tersembunyi (sudah tersimpan tanpa perubahan) boleh diganti tanpa konfirmasi.
        replace, draft_id, draft_version = True, existing.pk, existing.version
    if existing and not replace:
        raise PlanConflict("Setujui penggantian draft atau simpan draft terlebih dahulu.")
    check_draft_state(existing, draft_id, draft_version)

    recent = account_recent_recipe_codes(request.user)
    with transaction.atomic():
        reserve_preview(request.user)
    result = build_plan(
        **form.cleaned_data,
        recent_recipe_codes=recent,
        prior_slot_recipes={meal: [] for meal in form.cleaned_data["meal_types"]},
        seed=secrets.randbits(32),
        **stock_context(request.user),
    )
    if not result["within_budget"]:
        return Response(
            {"error": "Budget belum cukup untuk menu ini.", "result": result},
            status=status.HTTP_400_BAD_REQUEST,
        )
    plan = write_draft(
        request.user,
        stored_inputs(form),
        result,
        replace_draft=replace,
        expected_draft_id=draft_id,
        expected_draft_version=draft_version,
    )
    return plan_response(request, plan, status.HTTP_201_CREATED)


@api_schema({200: BudgetPlanDetailSerializer}, 404, methods=["GET"])
@api_schema(
    {200: PlanDeletedSerializer},
    404,
    409,
    methods=["DELETE"],
    parameters=[OpenApiParameter("version", int, description="Versi rencana, wajib.")],
)
@api_view(["GET", "DELETE"])
@planner_errors
def plan_detail(request, plan_id):
    """GET detail satu rencana milik user (input, jadwal, belanja, gizi); DELETE menghapusnya
    setelah `version` dicek (body JSON atau `?version=`)."""
    if request.method == "DELETE":
        return delete_plan(request, plan_id)
    return plan_response(request, owned_plan(request, plan_id))


@api_schema({200: BudgetPlanDetailSerializer}, 400, 404, 409, request=PlanSaveSerializer)
@api_view(["POST"])
@planner_errors
def plan_save(request, plan_id):
    """Menyimpan draft menjadi rencana, atau mengubah judul dan tanggal mulai rencana tersimpan;
    `version` wajib sama dengan versi terbaru agar perubahan perangkat lain tidak tertimpa."""
    data = json_object(request)
    owned_plan(request, plan_id)
    if not isinstance(data.get("title"), str):
        raise ValueError("Judul harus berupa teks.")
    form = PlanMetadataForm(data)
    if not form.is_valid():
        return Response(
            {"error": next(iter(form.errors.values()))[0], "fields": form.errors.get_json_data()},
            status=status.HTTP_400_BAD_REQUEST,
        )
    replace = data.get("replace_original", False)
    if not isinstance(replace, bool):
        raise ValueError("Pilihan penyimpanan tidak valid.")
    plan = save_plan(
        request.user, plan_id, data.get("version"), **form.cleaned_data, replace_original=replace
    )
    return plan_response(request, plan)


@api_schema(
    {200: PlanDeletedSerializer}, 400, 404, 409, request=PlanVersionSerializer, deprecated=True
)
@api_view(["POST"])
@planner_errors
def plan_delete(request, plan_id):
    """Rute lama (deprecated) untuk APK versi awal: setara `DELETE /api/planner/plans/<id>/`."""
    return delete_plan(request, plan_id)


def delete_plan(request, plan_id):
    """Menghapus rencana beserta jadwal dan daftar belanjanya setelah versi dicek; stok pantry tetap."""
    # DELETE boleh tanpa body (sebagian proxy membuangnya): version juga dibaca dari ?version=.
    data = json_object(request) if request.method == "POST" or request.data else {}
    version = data.get("version")
    if version is None and request.query_params.get("version", "").isdecimal():
        version = int(request.query_params["version"])
    remove_plan(request.user, plan_id, version)
    return Response({"deleted": True})


@api_schema({201: SavedItemsSerializer}, 400, 404, 409, request=PurchasesSerializer)
@api_view(["POST"])
@planner_errors
def plan_purchases(request, plan_id):
    """Memasukkan belanjaan rencana tersimpan yang sudah dibeli ke pantry. Request yang sama persis
    (versi, bahan, gram) boleh diulang: hasilnya sama dan stok tidak bertambah dua kali."""
    data = json_object(request)
    owned_plan(request, plan_id)
    saved = purchases_to_pantry(request.user, plan_id, data.get("version"), data.get("items"))
    return Response(saved, status=status.HTTP_201_CREATED)


@api_schema({200: AlternativesSerializer}, 400, 404, 429, parameters=[SlotQuerySerializer])
@api_view(["GET"])
@planner_errors
def plan_alternatives(request, plan_id):
    """Resep pengganti untuk satu slot yang belum dimasak dan masih masuk budget. Memakai jatah yang
    sama dengan pratinjau: 20 kali per 10 menit."""
    SlotQuerySerializer(data=request.query_params).is_valid(raise_exception=True)
    return recipe_alternatives(request, plan_id)


@api_schema({200: PreviewResultSerializer}, 400, 404, 409, 429, request=PreviewRequestSerializer)
@api_view(["POST"])
@planner_errors
def plan_preview(request, plan_id):
    """Menghitung perubahan rencana tanpa mengubahnya: ganti satu menu atau susun ulang dengan input
    baru. Aman diulang; tiap panggilan memakai satu jatah (20 per 10 menit)."""
    data = json_object(request)
    preview = make_preview(owned_plan(request, plan_id), data.get("version"), data)
    apply_url = reverse("planner_api:preview_apply", args=[preview.pk])
    return Response({**preview_data(preview), "apply_url": apply_url})


@api_schema({200: BudgetPlanDetailSerializer}, 400, 404, 409, request=PreviewApplySerializer)
@api_view(["POST"])
@planner_errors
@transaction.atomic
def preview_apply(request, preview_id):
    """Menerapkan pratinjau menjadi draft dan mengembalikan draft itu; rencana tersimpan baru berubah
    setelah draft disimpan. Mengulang request mengembalikan draft yang sama selama belum diubah."""
    data = json_object(request)
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    preview = get_object_or_404(PlanPreview, pk=preview_id, plan__user=request.user)
    draft = None
    if preview.used_at:
        # Penerapan menulis draft sesaat sebelum used_at; perubahan sesudahnya membuat updated_at lebih baru.
        draft = BudgetPlan.objects.filter(
            user=request.user, status="draft", updated_at__lte=preview.used_at
        ).first()
    if draft is None:
        draft = apply_preview(request.user, preview_id, new_budget=data.get("new_budget"))
    return plan_response(request, draft)


@api_schema({200: CookedMealSerializer}, 400, 404, 409, methods=["POST"], request=CookSerializer)
@api_schema({200: MealStateSerializer}, 404, 409, methods=["DELETE"])
@api_view(["POST", "DELETE"])
@planner_errors
def meal_cook(request, meal_id):
    """POST menandai menu rencana tersimpan sudah dimasak: stok pantry yang ada dikurangi, bahan yang
    kurang dilaporkan di `short`. DELETE membatalkannya di hari yang sama dan mengembalikan stok.
    Mengulang POST atau DELETE tidak mengubah stok dua kali."""
    if request.method == "DELETE":
        return Response(undo_cook(request.user, meal_id))
    body = CookSerializer(data=json_object(request))
    body.is_valid(raise_exception=True)
    return Response(
        cook_meal(
            request.user,
            meal_id,
            body.validated_data["operation_key"],
            body.validated_data["recipe_code"],
        )
    )
