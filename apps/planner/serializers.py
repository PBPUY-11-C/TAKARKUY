from datetime import timedelta

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.catalog.recipe_images import recipe_images_for
from apps.recipe.serializers import PhotoSerializer, photo_data

from .cooking import meal_states
from .forms import PlannerForm
from .models import BudgetPlan, PlannedMeal
from .plan_views import pantry_annotations
from .snapshots import net_total, thaw

MEAL_STATUSES = PlannedMeal._meta.get_field("status").choices


class PreviewMealSerializer(serializers.Serializer):
    """Satu menu hasil planner; `cost` untuk semua porsi, `calories` per orang. Isi lain (instruksi,
    dst.) ikut dikirim."""

    type = serializers.ChoiceField(PlannerForm.MEAL_CHOICES)
    label = serializers.CharField()
    recipe_code = serializers.CharField()
    name = serializers.CharField()
    servings = serializers.IntegerField()
    cost = serializers.IntegerField()
    calories = serializers.IntegerField()


class PlanMealSerializer(PreviewMealSerializer):
    """Satu menu di rencana. `slot_id` dipakai untuk menandai dimasak; `expiring_stock` nama bahan
    pantry yang hampir kedaluwarsa dan terpakai di menu ini."""

    photo = PhotoSerializer(allow_null=True)
    slot_id = serializers.IntegerField()
    status = serializers.ChoiceField(MEAL_STATUSES)
    cooked_at = serializers.DateTimeField(allow_null=True)
    can_cook = serializers.BooleanField()
    can_undo = serializers.BooleanField()
    expiring_stock = serializers.ListField(child=serializers.CharField())


class PreviewDaySerializer(serializers.Serializer):
    """Satu hari jadwal; gizi per orang."""

    number = serializers.IntegerField()
    protein = serializers.IntegerField()
    calories = serializers.IntegerField()
    meals = PreviewMealSerializer(many=True)


class PlanDaySerializer(PreviewDaySerializer):
    """Satu hari jadwal rencana beserta tanggalnya."""

    date = serializers.DateField()
    meals = PlanMealSerializer(many=True)


class ShoppingItemSerializer(serializers.Serializer):
    """Satu bahan belanja: `cost` harga penuh, `net_cost` sisa setelah stok pantry; keduanya
    kelipatan Rp100."""

    ingredient_code = serializers.CharField()
    name = serializers.CharField()
    quantity = serializers.IntegerField(help_text="Gram.")
    cost = serializers.IntegerField()
    from_stock = serializers.IntegerField(help_text="Gram yang diambil dari pantry.")
    net_cost = serializers.IntegerField()
    purchase_units = serializers.IntegerField(allow_null=True)
    purchase_unit = serializers.CharField(allow_null=True)


class ShoppingGroupSerializer(serializers.Serializer):
    """Bahan belanja per kategori."""

    name = serializers.CharField()
    items = ShoppingItemSerializer(many=True)


class PlanShoppingItemSerializer(ShoppingItemSerializer):
    """Bahan belanja ditambah keadaan pantry saat ini (gram)."""

    in_pantry = serializers.IntegerField()
    to_buy = serializers.IntegerField(help_text="0 bila stok pantry sudah cukup.")
    unknown_expiry = serializers.BooleanField()
    added_to_pantry = serializers.BooleanField(help_text="Belanjaan ini sudah dimasukkan ke pantry.")


class PlanShoppingGroupSerializer(ShoppingGroupSerializer):
    """Bahan belanja rencana per kategori."""

    items = PlanShoppingItemSerializer(many=True)


class PlanNutritionSerializer(serializers.Serializer):
    """Rata-rata gizi harian per orang."""

    calories = serializers.IntegerField()
    protein = serializers.IntegerField()
    carbs = serializers.IntegerField()
    fat = serializers.IntegerField()


class PlanResultSerializer(serializers.Serializer):
    """Bagian utama hasil planner. `total` = jumlah semua `cost`, `net_total` = jumlah `net_cost`."""

    schedule = PlanDaySerializer(many=True)
    shopping_groups = PlanShoppingGroupSerializer(many=True)
    nutrition = PlanNutritionSerializer()
    total = serializers.IntegerField()
    net_total = serializers.IntegerField()
    rounding_adjustment = serializers.IntegerField(help_text="Selalu 0 untuk rencana baru.")
    difference = serializers.IntegerField(help_text="Sisa budget, atau kekurangannya.")
    within_budget = serializers.BooleanField()


class BudgetPlanSerializer(serializers.ModelSerializer):
    """Ringkasan rencana untuk daftar Rencana Saya: judul, status, tanggal, budget, dan total belanja."""

    budget = serializers.CharField(source="inputs.budget", read_only=True)
    total = serializers.SerializerMethodField()

    class Meta:
        model = BudgetPlan
        fields = ["id", "title", "status", "starts_on", "version", "budget", "total", "updated_at"]

    def get_total(self, plan) -> int:
        """Uang yang masih perlu dibelanjakan setelah dikurangi stok pantry."""
        return net_total(thaw(plan.snapshot))


class BudgetPlanDetailSerializer(BudgetPlanSerializer):
    """Detail rencana: ringkasan ditambah input planner dan hasil lengkap (jadwal, belanja, gizi)."""

    inputs = serializers.DictField(read_only=True)
    result = serializers.SerializerMethodField()

    class Meta(BudgetPlanSerializer.Meta):
        fields = [*BudgetPlanSerializer.Meta.fields, "inputs", "result"]

    @extend_schema_field(PlanResultSerializer)
    def get_result(self, plan):
        """Snapshot hasil planner dalam bentuk Decimal/date asli agar dirender sebagai JSON, dengan
        tanggal tiap hari, foto dan status masak tiap menu, dan keadaan pantry tiap bahan belanja."""
        result, states = thaw(plan.snapshot), meal_states(plan)
        photos = recipe_images_for(
            {meal["recipe_code"] for day in result["schedule"] for meal in day["meals"]}
        )
        for day in result["schedule"]:
            day["date"] = plan.starts_on + timedelta(days=day["number"] - 1)
            for meal in day["meals"]:
                meal.update(states.get((day["number"], meal["type"]), {}))
                meal["photo"] = photo_data(
                    self.context["request"], photos.get(meal["recipe_code"])
                )
        result["shopping_groups"], _ = pantry_annotations(
            plan.user, plan, result, result["schedule"]
        )
        return result


class PlanInputSerializer(serializers.Serializer):
    """Body menyusun rencana. Ketiga `replace_*` hanya untuk mengganti draft yang belum disimpan."""

    budget = serializers.CharField(help_text="Rupiah tanpa sen, misalnya 150000.")
    days = serializers.IntegerField(min_value=1, max_value=7)
    servings = serializers.IntegerField(min_value=1, max_value=10)
    meal_types = serializers.MultipleChoiceField(choices=PlannerForm.MEAL_CHOICES)
    targets = serializers.MultipleChoiceField(choices=PlannerForm.TARGET_CHOICES)
    exclude_ingredients = serializers.CharField(
        required=False, allow_blank=True, max_length=250, help_text="Dipisah koma, maksimal 10."
    )
    rice = serializers.ChoiceField(PlannerForm.STAPLE_CHOICES, required=False)
    replace_draft = serializers.BooleanField(required=False)
    replace_draft_id = serializers.UUIDField(required=False)
    replace_draft_version = serializers.IntegerField(required=False)


class PlanSaveSerializer(serializers.Serializer):
    """Body menyimpan rencana."""

    version = serializers.IntegerField()
    title = serializers.CharField(max_length=100)
    starts_on = serializers.DateField(required=False)
    replace_original = serializers.BooleanField(required=False)


class PlanVersionSerializer(serializers.Serializer):
    """Versi rencana yang sedang dilihat klien."""

    version = serializers.IntegerField()


class PlanDeletedSerializer(serializers.Serializer):
    """Rencana berhasil dihapus."""

    deleted = serializers.BooleanField()


class PurchaseSerializer(serializers.Serializer):
    """Satu bahan belanja yang sudah dibeli."""

    ingredient_code = serializers.CharField()
    grams = serializers.FloatField(help_text="Di atas 0 sampai 100000.")


class PurchasesSerializer(PlanVersionSerializer):
    """Body memasukkan belanjaan ke pantry."""

    items = PurchaseSerializer(many=True, help_text="1 sampai 60 bahan dari daftar belanja rencana.")


class SlotQuerySerializer(serializers.Serializer):
    """Slot menu yang mau diganti."""

    day = serializers.IntegerField(min_value=1, max_value=7)
    meal = serializers.ChoiceField(PlannerForm.MEAL_CHOICES)


class AlternativeSerializer(serializers.Serializer):
    """Resep pengganti; `delta` perubahan total belanja dalam rupiah, bisa negatif."""

    recipe_code = serializers.CharField()
    name = serializers.CharField()
    delta = serializers.IntegerField()


class AlternativesSerializer(PlanVersionSerializer):
    """Pilihan pengganti satu slot; `version` dikirim balik saat membuat pratinjau."""

    recipes = AlternativeSerializer(many=True)


class PreviewRequestSerializer(PlanVersionSerializer):
    """Body pratinjau. `replace` butuh `day`, `meal`, dan `recipe`; `parameters` butuh `inputs`."""

    action = serializers.ChoiceField(["replace", "parameters"])
    day = serializers.IntegerField(required=False, min_value=1, max_value=7)
    meal = serializers.ChoiceField(PlannerForm.MEAL_CHOICES, required=False)
    recipe = serializers.CharField(required=False, help_text="Kode resep pengganti.")
    inputs = PlanInputSerializer(required=False)


class PreviewSummarySerializer(serializers.Serializer):
    """Jumlah bahan per kategori."""

    key = serializers.CharField()
    label = serializers.CharField()
    count = serializers.IntegerField()


class PreviewResultSerializer(serializers.Serializer):
    """Pratinjau perubahan, berlaku 15 menit; rencana belum berubah. `before`, `after`, dan `delta`
    uang belanja setelah stok pantry."""

    id = serializers.UUIDField()
    apply_url = serializers.CharField()
    before = serializers.IntegerField()
    after = serializers.IntegerField()
    delta = serializers.IntegerField()
    budget = serializers.IntegerField()
    over_budget = serializers.IntegerField(
        help_text="Bila di atas 0, `new_budget` minimal `after` wajib dikirim saat menerapkan."
    )
    title = serializers.CharField()
    days = serializers.IntegerField()
    servings = serializers.IntegerField()
    previous_days = serializers.IntegerField(allow_null=True)
    previous_servings = serializers.IntegerField(allow_null=True)
    schedule = PreviewDaySerializer(many=True)
    summary = PreviewSummarySerializer(many=True)
    shopping_groups = ShoppingGroupSerializer(many=True)
    nutrition = PlanNutritionSerializer()
    nutrition_targets_set = serializers.BooleanField()
    preference_notes = serializers.ListField(child=serializers.CharField())


class PreviewApplySerializer(serializers.Serializer):
    """Body menerapkan pratinjau; `new_budget` hanya bila pratinjau melewati budget."""

    new_budget = serializers.IntegerField(required=False)


class CookSerializer(serializers.Serializer):
    """Body "Sudah dimasak". `operation_key` UUID baru tiap ketukan dan dipakai ulang saat mengulang
    request yang sama; `recipe_code` resep yang sedang dilihat user."""

    operation_key = serializers.UUIDField(
        error_messages={"invalid": "Ada yang nggak beres. Muat ulang halaman lalu coba lagi, ya."}
    )
    recipe_code = serializers.CharField(max_length=100)


class UsedStockSerializer(serializers.Serializer):
    """Stok pantry yang dikurangi."""

    ingredient_code = serializers.CharField()
    name = serializers.CharField()
    grams = serializers.FloatField()


class ShortStockSerializer(serializers.Serializer):
    """Bahan yang stoknya tidak cukup: habis, dipesan rencana lain, atau berat satuannya belum
    diketahui."""

    ingredient_code = serializers.CharField()
    name = serializers.CharField()
    needed_grams = serializers.FloatField()
    short_grams = serializers.FloatField()
    reason = serializers.ChoiceField(["not_enough", "reserved", "unknown_weight"])


class MealStateSerializer(serializers.Serializer):
    """Status menu setelah dibatalkan."""

    slot_id = serializers.IntegerField()
    plan_id = serializers.UUIDField()
    status = serializers.ChoiceField(MEAL_STATUSES)


class CookedMealSerializer(MealStateSerializer):
    """Hasil "Sudah dimasak"."""

    recipe_code = serializers.CharField()
    name = serializers.CharField()
    servings = serializers.IntegerField()
    cooked_at = serializers.DateTimeField()
    used = UsedStockSerializer(many=True)
    short = ShortStockSerializer(many=True)
