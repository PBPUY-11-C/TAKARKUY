from .choices import ALLERGEN_KEYS
from .models import FoodPreference, UserProfile


def profile_for(user):
    """Ambil UserProfile milik user, membuatnya bila belum ada."""
    return UserProfile.objects.get_or_create(user=user)[0]


def preferences_for(user):
    """Ambil FoodPreference milik user, membuatnya dengan nilai default bila belum ada."""
    return FoodPreference.objects.get_or_create(user=user)[0]


def effective_preferences(user, *inputs):
    """Kebijakan halal akun saat ini dan gabungan alergi tersimpan dengan alergi dari input."""
    preference = preferences_for(user)
    return {
        "allergens": effective_allergens(user, *inputs, preference=preference),
        "halal_only": preference.halal_only,
    }


def non_halal_schedule(schedule):
    """True bila ada kode resep di jadwal (list dict per hari) yang tidak bertag halal."""
    from apps.catalog.models import Recipe

    codes = {code for day in schedule for code in day.values()}
    halal = set(
        Recipe.objects.filter(pk__in=codes, recipetag__tag="halal").values_list("pk", flat=True)
    )
    return bool(codes - halal)


def planner_defaults(user):
    """Nilai awal form planner dari preferensi akun; bahan dihindari digabung jadi teks berkoma."""
    profile = preferences_for(user)
    return {
        "targets": profile.targets,
        "meal_types": profile.meal_types,
        "servings": profile.servings,
        "allergens": profile.allergens,
        "halal_only": profile.halal_only,
        "exclude_ingredients": ", ".join(
            name.replace(",", "")
            for name in profile.avoided_ingredients.values_list("name", flat=True)
        ),
    }


def effective_allergens(user, *inputs, preference=None):
    """Gabungan terurut alergi tersimpan dan alergi dari tiap input; ValueError bila salah satunya
    bukan list berisi kunci ALLERGEN_KEYS."""
    groups = set()
    saved_allergens = (preference or preferences_for(user)).allergens
    for values in [saved_allergens, *(data.get("allergens", []) for data in inputs)]:
        if not isinstance(values, list) or any(
            not isinstance(value, str) or value not in ALLERGEN_KEYS for value in values
        ):
            raise ValueError("Data alergi tidak valid. Periksa profil atau rencana.")
        groups.update(values)
    return sorted(groups)
