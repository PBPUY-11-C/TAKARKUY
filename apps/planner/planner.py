"""Planner ber-seed di atas katalog resep dan harga lokal yang sudah dikurasi."""

import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from heapq import nsmallest
from itertools import combinations_with_replacement, product, repeat
from math import ceil
from operator import eq, ge
from random import Random
from typing import NamedTuple

from django.utils import timezone

from apps.catalog.categories import food_category
from apps.catalog.content_policy import protect_plan_instructions
from apps.catalog.models import Ingredient, IngredientPrice, Recipe

from .protein_groups import main_protein_group
from .purchase_units import load_fruit_rules, whole_fruit_quote
from .templatetags.planner_format import rupiah

REGION = "Kabupaten Garut"
MEALS = ("sarapan", "makan_siang", "makan_malam")
MEAL_LABELS = {"sarapan": "Pagi", "makan_siang": "Siang", "makan_malam": "Malam"}
TARGET_TAGS = {
    "seimbang": "seimbang_internal",
    "tinggi_protein": "tinggi_protein",
    "rendah_kalori": "rendah_kalori",
}
NUTRIENTS = ("calories", "protein", "carbs", "fat")
MAX_TIE_BREAK_CHECKS = 300000
NUTRITION_BEAM_WIDTH = 5
HALAL_TAG = "halal"
CANDIDATE_POOL_SIZE = 40
SPEND_FLOOR_RATIO = Decimal("0.60")
MEAL_COST_CAP_MULTIPLIER = 2
CATALOG_VARIETY_SHARE = 0.10
NUTRITION_COST_BAND_RATIO = 0.10
MIN_NUTRITION_COST_BAND = 2500
SCORE_LENGTH = 7
HIGH_PROTEIN_GRAMS_PER_DAY = Decimal("80")
CALORIE_LIMITS_BY_MEAL = {
    "sarapan": Decimal("500"),
    "makan_siang": Decimal("325"),
    "makan_malam": Decimal("325"),
}
RICE_CODE = "ING-BERAS-MEDIUM"
RICE_GRAMS_PER_SERVING = 80
STAPLES = {
    "nasi": {"label": "Nasi", "ingredient_code": RICE_CODE, "grams": RICE_GRAMS_PER_SERVING},
    "kentang": {"label": "Kentang", "ingredient_code": "ING-KENTANG", "grams": 390},
    "ubi": {"label": "Ubi", "ingredient_code": "ING-UBI-JALAR-PUTIH", "grams": 285},
    "singkong": {"label": "Singkong", "ingredient_code": "ING-SINGKONG", "grams": 170},
    "jagung": {"label": "Jagung", "ingredient_code": "ING-JAGUNG-MANIS", "grams": 350},
}
RICE_MEALS = ("makan_siang", "makan_malam")
STAPLE_CARBS_PER_SERVING = 25
PANTRY_POOL_SLOTS = 8


def staple_choice(rice, servings, targets):
    """Kunci STAPLES yang ditambahkan ke lauk siang/malam, atau None; "auto" memberi nasi hanya
    untuk 1 sampai 2 orang tanpa target rendah kalori."""
    if rice == "yes":
        return "nasi"
    if rice == "auto":
        return "nasi" if servings <= 2 and "rendah_kalori" not in targets else None
    return rice if rice in STAPLES else None


def meal_staple(snapshot):
    """Makanan pokok yang tersimpan di snapshot menu (format lama `with_rice` dianggap nasi),
    atau None."""
    if not isinstance(snapshot, dict):
        return None
    if snapshot.get("with_rice"):
        return STAPLES["nasi"]
    staple = snapshot.get("staple")
    return staple if isinstance(staple, dict) and staple.get("ingredient_code") else None


class StapleLink:
    """Baris bahan resep tiruan untuk makanan pokok tambahan; tidak pernah disimpan di katalog."""

    unit = "g"
    quantity_status = "curated"
    raw_text = ""
    is_optional = False

    def __init__(self, recipe, ingredient, grams):
        """Membuat baris dengan kode NASI-/POKOK- dan jumlah gram dikali porsi dasar resep."""
        prefix = "NASI" if ingredient.pk == RICE_CODE else "POKOK"
        self.recipe_ingredient_code = f"{prefix}-{recipe.pk}"
        self.ingredient = ingredient
        self.ingredient_id = ingredient.pk
        self.quantity = grams * recipe.base_servings


def needs_staple(recipe, ingredients, staple_code):
    """True untuk menu siang/malam yang karbohidratnya belum cukup sebagai makanan pokok.

    Sedikit tepung pelapis atau kentang di dalam lauk tidak menggantikan nasi."""
    if recipe.meal_type not in RICE_MEALS or any(
        link.ingredient_id == staple_code for link in ingredients
    ):
        return False
    carbs = sum(
        Decimal(str(link.quantity)) * Decimal(str(link.ingredient.carbs_per_100g)) / 100
        for link in ingredients
        if link.ingredient.category == "karbohidrat"
    )
    return carbs / recipe.base_servings < STAPLE_CARBS_PER_SERVING


def rice_unwanted(rice, item):
    """True bila pengguna memilih selain nasi, tetapi resep ini sudah berisi beras."""
    return rice not in ("nasi", "yes", "auto") and any(
        link.ingredient_id == RICE_CODE for link in item["ingredients"]
    )


def purchase_grams(link):
    """Gram yang dibeli untuk satu bahan: bahan estimasi (mis. ayam utuh) dihitung dari massa kotor
    agar tulang tidak dianggap protein yang dimakan."""
    edible = Decimal(str(link.quantity))
    if link.quantity_status != "estimated":
        return edible
    try:
        audit = json.loads(link.raw_text)
    except (ValueError, TypeError):
        return edible
    if (
        not isinstance(audit, list)
        or not audit
        or not all(
            isinstance(row, dict) and row.get("purchase_quantity_g") not in ("", None)
            for row in audit
        )
    ):
        return edible
    try:
        gross = sum((Decimal(str(row["purchase_quantity_g"])) for row in audit), Decimal(0))
        source_edible = sum((Decimal(str(row["quantity_g"])) for row in audit), Decimal(0))
    except (InvalidOperation, KeyError, TypeError) as exc:
        raise ValueError("Estimasi massa beli bahan tidak valid.") from exc
    if (
        not gross.is_finite()
        or not source_edible.is_finite()
        or source_edible <= 0
        or gross < source_edible
    ):
        raise ValueError("Estimasi massa beli bahan tidak valid.")
    return edible * gross / source_edible


def money(value):
    """Membulatkan Decimal ke rupiah utuh terdekat (setengah dibulatkan ke atas)."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def round_up_price(value, multiple):
    """Membulatkan estimasi rupiah ke atas ke kelipatan `multiple` (Rp100 atau Rp500)."""
    return int(
        (Decimal(value) / Decimal(multiple)).to_integral_value(rounding=ROUND_CEILING) * multiple
    )


def _recipe_patterns(
    candidates, slots, preferred_tags, recent_codes, prior_slot_codes=(), cost_step=100
):
    """Mencari setiap total biaya yang bisa dicapai satu waktu makan tanpa menjelajah semua
    kombinasi resep; per biaya disimpan pola dengan skor terbaik."""
    max_uses = max(1, ceil(slots / len(candidates)))
    patterns_by_cost = {}
    if len(candidates) >= slots:
        states = [{} for _ in range(slots + 1)]
        states[0][0] = (
            (),
            0,
            0,
            0,
            0,
            0,
            0,
            0,
        )
        prior_codes = set(prior_slot_codes)

        def rank(state):
            """Kunci banding state: sedikit resep slot lalu, banyak cocok target, banyak pakai pantry,
            sedikit protein berulang, lalu sedikit resep yang baru dipakai."""
            return (-state[4], state[1], state[6], -state[5], state[2], -state[3])

        groups = [candidate["protein_group"] for candidate in candidates]
        for index, item in enumerate(candidates):
            code = item["recipe"].pk
            group = item["protein_group"]
            matched = len(preferred_tags & item["tags"])
            all_hit = matched == len(preferred_tags)
            recent_hit = code in recent_codes
            prior_hit = code in prior_codes
            item_pantry = item.get("pantry_hits", 0)
            same_group = repeat(group)
            for count in range(min(slots, index + 1), 0, -1):
                for (
                    indexes,
                    all_hits,
                    target_hits,
                    recent_hits,
                    prior_hits,
                    protein_repeats,
                    pantry_hits,
                    cost,
                ) in states[count - 1].values():
                    new_cost = cost + item["cost"]
                    candidate = (
                        (*indexes, index),
                        all_hits + all_hit,
                        target_hits + matched,
                        recent_hits + recent_hit,
                        prior_hits + prior_hit,
                        protein_repeats
                        + sum(map(eq, map(groups.__getitem__, indexes), same_group)),
                        pantry_hits + item_pantry,
                        new_cost,
                    )
                    key = new_cost // cost_step
                    old = states[count].get(key)
                    if old is None or rank(candidate) > rank(old):
                        states[count][key] = candidate
        patterns = (
            tuple(candidates[index] for index in state[0]) for state in states[slots].values()
        )
    else:
        patterns = combinations_with_replacement(candidates, slots)
    for pattern in patterns:
        counts = Counter(item["recipe"].pk for item in pattern)
        if max(counts.values()) > max_uses:
            continue
        if slots > len(candidates) and len(counts) != len(candidates):
            continue
        cost = sum(item["cost"] for item in pattern)
        recipe_counts = Counter(item["recipe"].pk for item in pattern)
        group_counts = Counter(item["protein_group"] for item in pattern)
        spread = _spread(pattern, recent_codes, prior_slot_codes)
        pattern_score = (
            -sum(
                1
                for index, item in enumerate(spread)
                if index < len(prior_slot_codes) and prior_slot_codes[index] == item["recipe"].pk
            ),
            sum(preferred_tags <= item["tags"] for item in pattern),
            -sum(count - 1 for count in group_counts.values()),
            sum(len(preferred_tags & item["tags"]) for item in pattern),
            sum(item.get("pantry_hits", 0) for item in pattern),
            -sum(1 for item in pattern if item["recipe"].pk in recent_codes),
            len(recipe_counts),
        )
        current = patterns_by_cost.get(cost)
        if current is None or pattern_score > current["score"]:
            patterns_by_cost[cost] = {"items": pattern, "score": pattern_score}
    return patterns_by_cost


def _spread(pattern, recent_codes, prior_slot_codes=()):
    """Mengurutkan resep terpilih per hari agar tidak sama dengan slot rencana lalu; resep yang
    tidak baru dipakai dan lebih murah didahulukan."""
    counts = Counter(item["recipe"].pk for item in pattern)
    by_code = {item["recipe"].pk: item for item in pattern}
    order = sorted(counts, key=lambda code: (code in recent_codes, by_code[code]["cost"], code))
    result = []
    for day in range(sum(counts.values())):
        old_code = prior_slot_codes[day] if day < len(prior_slot_codes) else None
        available = [code for code in order if counts[code]]
        selected = min(
            available,
            key=lambda code: (
                code == old_code,
                code in recent_codes,
                by_code[code]["cost"],
                code,
            ),
        )
        result.append(by_code[selected])
        counts[selected] -= 1
    return result


def spend_floor(budget):
    """Total minimal yang dituju rencana: 60% budget, dibulatkan ke bawah ke Rp100."""
    return int(Decimal(budget) * SPEND_FLOOR_RATIO) // 100 * 100


def meal_cost_cap(budget, days, meal_count):
    """Biaya maksimal satu menu: dua kali rata-rata jatah budget per slot makan."""
    return int(Decimal(budget) * MEAL_COST_CAP_MULTIPLIER / (days * meal_count))


def daily_limits(targets, meals):
    """Batas bawah protein dan batas atas kalori harian per orang sesuai waktu makan terpilih;
    None jika target terkait tidak dipilih."""
    protein_floor = (
        (HIGH_PROTEIN_GRAMS_PER_DAY * len(meals) / Decimal(len(MEALS))).quantize(
            Decimal("1"), rounding=ROUND_CEILING
        )
        if "tinggi_protein" in targets
        else None
    )
    calorie_cap = (
        sum((CALORIE_LIMITS_BY_MEAL[meal] for meal in meals), Decimal(0))
        if "rendah_kalori" in targets
        else None
    )
    return protein_floor, calorie_cap


def _target_fit(items, targets):
    """Skor 0 sampai 1 per resep (kunci id item) untuk kecocokannya dengan target gizi terpilih."""
    if not items:
        return {}
    keys = []
    if "tinggi_protein" in targets:
        keys.append(lambda item: -item["nutrition"]["protein"])
    if "rendah_kalori" in targets:
        keys.append(lambda item: item["nutrition"]["calories"])
    if not keys:
        return {id(item): 1.0 if TARGET_TAGS["seimbang"] in item["tags"] else 0.5 for item in items}
    fit = {id(item): 0.0 for item in items}
    for key in keys:
        for position, item in enumerate(sorted(items, key=key)):
            fit[id(item)] += 1 - position / len(items)
    return {code: value / len(keys) for code, value in fit.items()}


def fruit_only(item):
    """True jika resep hanya berisi buah; dianggap camilan ringan, bukan makanan lengkap."""
    return all(link.ingredient.category == "buah" for link in item["ingredients"])


def _candidate_pool(items, size, days, rng, recent_codes, targets):
    """Memilih subset resep yang bervariasi dan tersebar harganya untuk satu waktu makan; resep
    termurah dan yang memakai stok pantry diutamakan."""
    if len(items) <= size:
        pool = list(items)
        rng.shuffle(pool)
        return pool
    ordered = sorted(items, key=lambda item: (item["cost"], item["recipe"].pk))
    pool = ordered[: min(days, size)]
    rest = ordered[len(pool) :]
    pantry = sorted(
        (item for item in rest if item.get("pantry_hits", 0)),
        key=lambda item: (-item.get("pantry_hits", 0), item["cost"], item["recipe"].pk),
    )[: min(PANTRY_POOL_SLOTS, size - len(pool))]
    if pantry:
        pool += pantry
        rest = [item for item in rest if not any(item is chosen for chosen in pantry)]
    fit = _target_fit(rest, targets)
    groups = Counter(item["protein_group"] for item in pool)
    buckets = size - len(pool)
    for bucket in range(buckets):
        options = rest[bucket * len(rest) // buckets : (bucket + 1) * len(rest) // buckets]
        if not options:
            continue
        weights = [
            (0.3 + fit[id(item)])
            * (0.25 if item["recipe"].pk in recent_codes else 1)
            / (1 + groups[item["protein_group"]])
            for item in options
        ]
        chosen = rng.choices(options, weights)[0]
        groups[chosen["protein_group"]] += 1
        pool.append(chosen)
    rng.shuffle(pool)
    return pool


def _day_penalty(chosen_by_meal, meals, prior_slot_recipes):
    """Penalti variasi: protein sama dalam sehari, resep sama dengan slot rencana lalu, atau resep
    berulang di hari berurutan."""
    score = 0
    for day in range(len(chosen_by_meal[meals[0]])):
        day_groups = Counter(chosen_by_meal[meal][day]["protein_group"] for meal in meals)
        score += 2 * sum(count - 1 for count in day_groups.values())
        for meal in meals:
            item = chosen_by_meal[meal][day]
            prior = prior_slot_recipes.get(meal, ())
            if day < len(prior) and prior[day] == item["recipe"].pk:
                score += 3
            if day and chosen_by_meal[meal][day - 1]["recipe"].pk == item["recipe"].pk:
                score += 2
    return score


def _order_days_by_expiry(chosen_by_meal, meals, stock, prior_slot_recipes):
    """Memindah hari utuh agar hari yang memakai stok paling cepat kedaluwarsa didahulukan, selama
    penalti variasi tidak bertambah."""
    soonest = {}
    for code, _, expires in stock:
        if expires:
            soonest[code] = min(soonest.get(code, expires), expires)
    if not soonest:
        return chosen_by_meal
    days = len(chosen_by_meal[meals[0]])

    def day_key(day):
        """Kunci urut hari: tanggal kedaluwarsa stok terdekat yang dipakai, lalu nomor hari."""
        dates = [
            soonest[link.ingredient_id]
            for meal in meals
            for link in chosen_by_meal[meal][day]["ingredients"]
            if link.ingredient_id in soonest
        ]
        return (min(dates) if dates else date.max, day)

    order = sorted(range(days), key=day_key)
    reordered = {meal: [chosen_by_meal[meal][day] for day in order] for meal in meals}
    if _day_penalty(reordered, meals, prior_slot_recipes) <= _day_penalty(
        chosen_by_meal, meals, prior_slot_recipes
    ):
        return reordered
    return chosen_by_meal


def _balance_days(chosen_by_meal, meals, prior_slot_recipes):
    """Menukar urutan resep per waktu makan (maks 4 putaran) agar satu hari jarang mengulang
    protein; list diubah di tempat."""
    if len(meals) < 2:
        return chosen_by_meal
    days = len(chosen_by_meal[meals[0]])

    def penalty():
        """Penalti variasi untuk susunan saat ini."""
        return _day_penalty(chosen_by_meal, meals, prior_slot_recipes)

    best = penalty()
    for _ in range(4):
        improved = False
        for meal in meals:
            order = chosen_by_meal[meal]
            for first in range(days):
                for second in range(first + 1, days):
                    order[first], order[second] = order[second], order[first]
                    score = penalty()
                    if score < best:
                        best, improved = score, True
                    else:
                        order[first], order[second] = order[second], order[first]
        if not improved:
            break
    return chosen_by_meal


def _best_patterns_for_total(meals, meal_patterns, total):
    """Memilih kombinasi pola per waktu makan dengan skor terbaik untuk total biaya yang sudah
    pasti tercapai; pencarian 3 waktu makan dibatasi MAX_TIE_BREAK_CHECKS."""
    groups = [meal_patterns[meal] for meal in meals]
    if len(groups) == 1:
        return {meals[0]: groups[0][total]["items"]}
    if total == sum(max(group) for group in groups):
        return {meal: group[max(group)]["items"] for meal, group in zip(meals, groups)}
    if total == sum(min(group) for group in groups):
        return {meal: group[min(group)]["items"] for meal, group in zip(meals, groups)}

    best_rank = None
    best_choice = None
    if len(groups) == 2:
        for first_cost, first in groups[0].items():
            second = groups[1].get(total - first_cost)
            if second is None:
                continue
            rank = tuple(first["score"][i] + second["score"][i] for i in range(SCORE_LENGTH))
            if best_rank is None or rank > best_rank:
                best_rank, best_choice = rank, (first, second)
    else:
        last_group = groups[2]
        upper_rank = tuple(
            sum(max(pattern["score"][i] for pattern in group.values()) for group in groups)
            for i in range(SCORE_LENGTH)
        )
        checks = 0
        first_match_at = None
        for first_cost, first in groups[0].items():
            remaining = total - first_cost
            for second_cost, second in groups[1].items():
                checks += 1
                if first_match_at is not None and checks - first_match_at > MAX_TIE_BREAK_CHECKS:
                    return {meal: choice["items"] for meal, choice in zip(meals, best_choice)}
                third = last_group.get(remaining - second_cost)
                if third is None:
                    continue
                if first_match_at is None:
                    first_match_at = checks
                rank = tuple(
                    first["score"][i] + second["score"][i] + third["score"][i]
                    for i in range(SCORE_LENGTH)
                )
                if best_rank is None or rank > best_rank:
                    best_rank, best_choice = rank, (first, second, third)
                    if rank == upper_rank:
                        return {meal: choice["items"] for meal, choice in zip(meals, best_choice)}
    return {meal: choice["items"] for meal, choice in zip(meals, best_choice)}


def _nutrition_plan(
    candidates,
    meals,
    days,
    servings,
    targets,
    budget_limit,
    recent_codes,
    prior_slot_recipes,
    rng,
):
    """Memilih paket menu per hari yang terjangkau; batas gizi (protein, kalori) berlaku untuk
    satu hari penuh."""
    protein_floor, calorie_cap = daily_limits(targets, meals)
    per_person = {
        id(item): (
            item["nutrition"]["protein"] / Decimal(servings),
            item["nutrition"]["calories"] / Decimal(servings),
        )
        for meal in meals
        for item in candidates[meal]
    }
    bundles = []
    for items in product(*(candidates[meal] for meal in meals)):
        protein = sum((per_person[id(item)][0] for item in items), Decimal(0))
        calories = sum((per_person[id(item)][1] for item in items), Decimal(0))
        if protein_floor is not None and protein < protein_floor:
            continue
        if calorie_cap is not None and calories > calorie_cap:
            continue
        groups = tuple(item["protein_group"] for item in items)
        codes = tuple(item["recipe"].pk for item in items)
        bundles.append(
            (
                sum(item["cost"] for item in items),
                items,
                len(groups) - len(set(groups)),
                groups,
                rng.random(),
                codes,
                sum(item.get("pantry_hits", 0) for item in items),
                sum(code in recent_codes for code in codes),
            )
        )
    if not bundles:
        conditions = []
        if protein_floor is not None:
            conditions.append(f"minimal {money(protein_floor)} g protein")
        if calorie_cap is not None:
            conditions.append(f"maksimal {money(calorie_cap)} kkal")
        raise ValueError(
            "Belum ada kombinasi menu yang memenuhi "
            + " dan ".join(conditions)
            + " per orang untuk waktu makan yang dipilih. Coba tambah variasi resep atau ubah pilihan waktu makan/pantangan."
        )

    bundles.sort(key=lambda bundle: bundle[0])
    costs = [bundle[0] for bundle in bundles]
    eligible_codes = {
        meal: {bundle[1][index]["recipe"].pk for bundle in bundles}
        for index, meal in enumerate(meals)
    }
    repeat_caps = {meal: max(1, ceil(days / len(eligible_codes[meal]))) for meal in meals}
    caps = tuple(repeat_caps[meal] for meal in meals)
    min_daily_cost = bundles[0][0]
    max_daily_cost = bundles[-1][0]
    if round_up_price(min_daily_cost * days, 500) > budget_limit:
        raise ValueError(
            f"Budget belum cukup untuk target gizi ini. Perkiraan batas bawah biaya "
            f"{days} hari adalah {rupiah(round_up_price(min_daily_cost * days, 500))}."
        )
    daily_ceiling = min(max_daily_cost, budget_limit / days)
    daily_floor = max(min_daily_cost, spend_floor(budget_limit) / days)
    if daily_floor > daily_ceiling:
        daily_floor = daily_ceiling * (1 - CATALOG_VARIETY_SHARE)
    daily_target = rng.uniform(daily_floor, daily_ceiling)

    states = [(0, (), Counter())]
    for day in range(days):
        next_states = []
        remaining_days = days - day - 1
        day_prior = tuple(
            prior[day] if day < len(prior) else None
            for prior in (prior_slot_recipes.get(meal, ()) for meal in meals)
        )
        for spent, selected, uses in states:
            remaining_budget = budget_limit - spent - remaining_days * min_daily_cost
            target_cost = min(daily_target, (budget_limit - spent) / (remaining_days + 1))
            yesterday = tuple(item["protein_group"] for item in selected[-1]) if selected else ()
            cost_band = max(MIN_NUTRITION_COST_BAND, target_cost * NUTRITION_COST_BAND_RATIO)

            def rank_options(enforce_repeat_cap):
                """Mengumpulkan paket yang lolos, mulai dari harga terdekat ke biaya target; berhenti
                setelah pita biaya terisi NUTRITION_BEAM_WIDTH paket."""

                used = uses.__getitem__

                def rank(bundle):
                    """Kunci urut paket: dekat biaya target, pakai pantry, variasi resep dan protein."""
                    cost, items, day_repeats, groups, tie_break, codes, pantry_hits, recent = bundle
                    return (
                        abs(cost - target_cost) // cost_band,
                        -pantry_hits,
                        day_repeats,
                        sum(map(used, codes)),
                        sum(map(eq, codes, day_prior)),
                        recent,
                        sum(map(eq, groups, yesterday)),
                        tie_break,
                        codes,
                    )

                def allowed(bundle):
                    """False jika batas pengulangan aktif dan ada resep paket yang sudah mencapainya."""
                    return not enforce_repeat_cap or not any(map(ge, map(used, bundle[5]), caps))

                end = bisect_right(costs, remaining_budget)
                left = bisect_left(costs, target_cost, 0, end) - 1
                right = left + 1
                ranked, full_band = [], None
                while left >= 0 or right < end:
                    if right >= end or (
                        left >= 0
                        and abs(costs[left] - target_cost) <= abs(costs[right] - target_cost)
                    ):
                        bundle, left = bundles[left], left - 1
                    else:
                        bundle, right = bundles[right], right + 1
                    band = abs(bundle[0] - target_cost) // cost_band
                    if full_band is not None and band > full_band:
                        break
                    if allowed(bundle):
                        ranked.append((rank(bundle), bundle[0], bundle[1]))
                        if full_band is None and len(ranked) >= NUTRITION_BEAM_WIDTH:
                            full_band = band
                return ranked

            ranked = rank_options(True)
            if not ranked:
                ranked = rank_options(False)
            for _, cost, items in nsmallest(NUTRITION_BEAM_WIDTH, ranked):
                new_uses = uses.copy()
                new_uses.update(item["recipe"].pk for item in items)
                next_states.append((spent + cost, (*selected, items), new_uses))
        if not next_states:
            raise ValueError(
                "Belum ditemukan rencana bervariasi yang memenuhi target gizi dan budget. "
                "Coba tambah budget, kurangi hari, atau longgarkan pantangan bahan."
            )
        next_states.sort(
            key=lambda state: (
                abs(state[0] - daily_target * (day + 1)),
                sum(max(0, count - 1) for count in state[2].values()),
                -state[0],
            )
        )
        states = next_states[:NUTRITION_BEAM_WIDTH]
    _, selected, _ = min(
        states,
        key=lambda state: (
            sum(max(0, count - 1) for count in state[2].values()),
            abs(state[0] - daily_target * days),
        ),
    )
    return {meal: [day_items[index] for day_items in selected] for index, meal in enumerate(meals)}


STOCK_SWAP_COST_RATIO = Decimal("0.30")


def _prefer_stock(chosen_by_meal, candidates, avoid=frozenset()):
    """Mengganti menu dengan resep berbiaya mirip (selisih maks 30%) yang lebih banyak memakai stok
    pantry; None jika tidak ada yang diganti."""
    changed, result = False, {}
    for meal, items in chosen_by_meal.items():
        items = list(items)
        used = {item["recipe"].pk for item in items}
        for index, item in enumerate(items):
            tolerance = item["cost"] * STOCK_SWAP_COST_RATIO
            best = item
            for candidate in candidates[meal]:
                if (
                    candidate["recipe"].pk not in used
                    and candidate["recipe"].pk not in avoid
                    and candidate["pantry_hits"] > best["pantry_hits"]
                    and abs(candidate["cost"] - item["cost"]) <= tolerance
                ):
                    best = candidate
            if best is not item:
                used.discard(item["recipe"].pk)
                used.add(best["recipe"].pk)
                items[index], changed = best, True
        result[meal] = items
    return result if changed else None


def edible_stock(stock, fruit_rules):
    """Mengonversi stok buah di pantry (ditimbang utuh) ke gram bagian yang bisa dimakan, sesuai
    hitungan resep dan estimasi buah."""
    return [
        (
            code,
            Decimal(grams) * fruit_rules[code]["edible_grams"] / fruit_rules[code]["gross_grams"]
            if code in fruit_rules
            else grams,
            expires,
        )
        for code, grams, expires in stock
    ]


def stock_weights(stock, today=None):
    """Total gram stok per bahan dan bobot prioritasnya dari kedaluwarsa terdekat (3: maks 3 hari,
    2: maks 7 hari, 1: lainnya)."""
    today = today or timezone.localdate()
    available, weights = defaultdict(Decimal), {}
    for code, grams, expires in stock:
        available[code] += Decimal(grams)
        days = (expires - today).days if expires else None
        weight = 3 if days is not None and days <= 3 else 2 if days is not None and days <= 7 else 1
        weights[code] = max(weights.get(code, 0), weight)
    return available, weights


class PlannerCatalog(NamedTuple):
    """Resep siap hitung beserta harga yang dipakai; hasil load_planner_catalog."""

    price_date: date
    prices: dict  # kode bahan -> harga per kg
    price_records: dict  # kode bahan -> IngredientPrice
    fruit_rules: dict
    ingredient_purchase_cost: Callable
    candidates: dict  # waktu makan -> list kandidat resep
    matched_terms: set
    excluded_names: set


def load_planner_catalog(
    requested_meals,
    servings,
    exclude_ingredients,
    allergens=(),
    *,
    staple=None,
    stock=(),
    halal_only=True,
    recipe_codes=None,
):
    """Memuat resep yang data harga dan gizinya lengkap, sesuai filter halal, alergi, dan bahan
    dihindari; biaya dan gizi dihitung per jumlah orang. `recipe_codes` membatasi resep yang dimuat."""
    from apps.catalog.allergens import recipe_allowed

    price_date = (
        IngredientPrice.objects.filter(region=REGION, price_status="published", unit="kg")
        .order_by("-recorded_at")
        .values_list("recorded_at", flat=True)
        .first()
    )
    if price_date is None:
        raise ValueError("Data harga Kabupaten Garut belum tersedia. Impor katalog lebih dulu.")

    prices, price_records = {}, {}
    for price in IngredientPrice.objects.filter(
        region=REGION, recorded_at=price_date, price_status="published", unit="kg"
    ):
        prices[price.ingredient_id] = Decimal(price.price_rupiah) / Decimal(str(price.quantity))
        price_records[price.ingredient_id] = price
    for price in IngredientPrice.objects.filter(
        price_status="retail_reference", unit="kg"
    ).order_by("-recorded_at", "-price_code"):
        if price.ingredient_id not in prices and price.quantity > 0:
            prices[price.ingredient_id] = Decimal(price.price_rupiah) / Decimal(str(price.quantity))
            price_records[price.ingredient_id] = price
    fruit_rules = load_fruit_rules()
    available, weights = stock_weights(edible_stock(stock, fruit_rules))

    def ingredient_purchase_cost(ingredient_code, edible_grams):
        """Biaya beli satu bahan: buah dihitung per buah utuh, lainnya per gram dibulatkan ke Rp100."""
        if ingredient_code in fruit_rules:
            return whole_fruit_quote(
                edible_grams, prices[ingredient_code], fruit_rules[ingredient_code]
            )["cost"]
        return round_up_price(
            Decimal(str(edible_grams)) * prices[ingredient_code] / Decimal("1000"), 100
        )

    staple_rule = STAPLES.get(staple)
    staple_ingredient = None
    if staple_rule and staple_rule["ingredient_code"] in prices:
        staple_ingredient = Ingredient.objects.filter(pk=staple_rule["ingredient_code"]).first()
        if staple_ingredient is not None and any(
            term in staple_ingredient.name.casefold() for term in exclude_ingredients
        ):
            staple_ingredient = None
    candidates = defaultdict(list)
    matched_terms, excluded_names = set(), set()
    recipes = Recipe.objects.filter(is_active=True, is_plannable=True).prefetch_related(
        "recipeingredient_set__ingredient", "recipetag_set"
    ).order_by("pk")  # PostgreSQL tidak menjamin urutan; menu bernilai sama harus terpilih konsisten.
    if recipe_codes is not None:
        recipes = recipes.filter(pk__in=recipe_codes)
    for recipe in recipes:
        if not recipe.base_servings or recipe.meal_type not in requested_meals:
            continue
        tags = {tag.tag for tag in recipe.recipetag_set.all()}
        if halal_only and HALAL_TAG not in tags:
            continue
        ingredients = list(recipe.recipeingredient_set.all())
        if not recipe_allowed(recipe, ingredients, allergens):
            continue
        if any(
            term in link.ingredient.name.casefold().replace(",", "")
            for link in ingredients
            for term in exclude_ingredients
        ):
            for link in ingredients:
                for term in exclude_ingredients:
                    if term in link.ingredient.name.casefold().replace(",", ""):
                        matched_terms.add(term)
                        excluded_names.add(link.ingredient.name)
            continue
        if not ingredients or any(
            link.unit != "g"
            or link.quantity is None
            or link.quantity <= 0
            or link.ingredient_id not in prices
            or any(
                getattr(link.ingredient, f"{nutrient}_per_100g") is None for nutrient in NUTRIENTS
            )
            for link in ingredients
        ):
            continue
        added_staple = staple_ingredient is not None and needs_staple(
            recipe, ingredients, staple_ingredient.pk
        )
        if added_staple:
            ingredients = [
                *ingredients,
                StapleLink(recipe, staple_ingredient, staple_rule["grams"]),
            ]

        scale = Decimal(servings) / Decimal(recipe.base_servings)
        ingredient_costs = {
            link.recipe_ingredient_code: ingredient_purchase_cost(
                link.ingredient_id, purchase_grams(link) * scale
            )
            for link in ingredients
        }
        nutrition = {
            nutrient: sum(
                (
                    Decimal(str(link.quantity))
                    * scale
                    * Decimal(str(getattr(link.ingredient, f"{nutrient}_per_100g")))
                    / Decimal("100")
                    for link in ingredients
                ),
                Decimal("0"),
            )
            for nutrient in NUTRIENTS
        }
        candidates[recipe.meal_type].append(
            {
                "recipe": recipe,
                "tags": tags,
                "ingredients": ingredients,
                "ingredient_costs": ingredient_costs,
                "scale": scale,
                "cost": sum(ingredient_costs.values()),
                "nutrition": nutrition,
                "protein_group": main_protein_group(ingredients),
                "with_rice": added_staple and staple_ingredient.pk == RICE_CODE,
                "staple": staple_rule if added_staple else None,
                "pantry_hits": int(
                    sum(
                        min(available.get(link.ingredient_id, 0), purchase_grams(link) * scale)
                        * weights.get(link.ingredient_id, 0)
                        for link in ingredients
                    )
                ),
            }
        )

    return PlannerCatalog(
        price_date,
        prices,
        price_records,
        fruit_rules,
        ingredient_purchase_cost,
        candidates,
        matched_terms,
        excluded_names,
    )


def budget_preference_notes(schedule, total, budget):
    """Catatan untuk user saat preferensi lunak (belanja minimal 60%, biaya per menu) dilonggarkan;
    batas budget tetap wajib."""
    notes = []
    if total <= budget and total < spend_floor(budget):
        notes.append(
            "Preferensi belanja minimal 60% budget dilonggarkan karena pilihan katalog, "
            "target gizi, atau pembelian gabungan. Sisa budget tetap milikmu."
        )
    count = sum(len(day["meals"]) for day in schedule)
    cap = MEAL_COST_CAP_MULTIPLIER * Decimal(budget) / count if count else Decimal(0)
    if any(meal["cost"] > cap for day in schedule for meal in day["meals"]):
        notes.append(
            "Preferensi biaya per menu maksimal 2× jatah rata-rata dilonggarkan "
            "untuk ketersediaan menu, target gizi, atau penggantian pilihanmu. "
            "Total belanja tetap wajib dalam budget sebelum disimpan."
        )
    return notes


def allocate_stock(day_needs, stock, starts_on, frozen_days=frozenset(), by_day=None):
    """Gram per bahan yang diambil dari stok pantry untuk seluruh rencana; batch yang kedaluwarsa
    sebelum tanggal makan tidak dipakai. Hari beku tidak mengambil stok lagi: bila `frozen_days`
    berupa dict {hari: {kode: gram}}, stok yang dulu dipakai hari itu tetap dihitung."""
    remaining = [[code, Decimal(grams), expires] for code, grams, expires in stock]
    used = defaultdict(Decimal)
    for day, needs in enumerate(day_needs, start=1):
        if day in frozen_days:
            past = frozen_days[day] if isinstance(frozen_days, dict) else {}
            for code, grams in past.items():
                take = min(needs.get(code, 0), Decimal(grams))
                if take:
                    used[code] += take
                    if by_day is not None:
                        by_day.setdefault(day, defaultdict(Decimal))[code] += take
            continue
        meal_date = starts_on + timedelta(days=day - 1)
        for code, need in needs.items():
            for batch in remaining:
                if need <= 0:
                    break
                if batch[0] != code or batch[1] <= 0 or (batch[2] and batch[2] < meal_date):
                    continue
                take = min(need, batch[1])
                batch[1] -= take
                need -= take
                used[code] += take
                if by_day is not None:
                    day_used = by_day.setdefault(day, defaultdict(Decimal))
                    day_used[code] += take
    return used


def quote_schedule(
    schedule, *, servings, targets, catalog, stock=(), starts_on=None, frozen_days=frozenset()
):
    """Menghitung jadwal, daftar belanja, total, dan gizi untuk kode resep yang sudah ditetapkan,
    tanpa pencarian dan tanpa query database."""
    prices, price_records = catalog.prices, catalog.price_records
    fruit_rules, candidates = catalog.fruit_rules, catalog.candidates
    meals_available = tuple(meal for meal in MEALS if candidates.get(meal))
    by_code = {
        meal: {item["recipe"].pk: item for item in candidates[meal]} for meal in meals_available
    }
    if not schedule or not meals_available:
        raise ValueError("Susunan menu kosong atau tidak tersedia.")
    protein_floor, calorie_cap = daily_limits(targets, meals_available)
    shopping, output_schedule, selected, day_needs = {}, [], [], []
    nutrition_total = {nutrient: Decimal("0") for nutrient in NUTRIENTS}
    for day, slots in enumerate(schedule, start=1):
        if set(slots) != set(meals_available):
            raise ValueError("Ketersediaan waktu makan berubah. Buat pratinjau susunan baru.")
        day_items = []
        for meal in meals_available:
            item = by_code[meal].get(slots[meal])
            if item is None:
                raise ValueError(
                    "Menu tidak tersedia, melanggar pantangan, atau data harga/gizinya belum lengkap."
                )
            day_items.append(item)
        day_nutrition = {
            nutrient: sum((item["nutrition"][nutrient] for item in day_items), Decimal("0"))
            for nutrient in NUTRIENTS
        }
        protein = day_nutrition["protein"] / Decimal(servings)
        calories = day_nutrition["calories"] / Decimal(servings)
        if (protein_floor is not None and protein < protein_floor) or (
            calorie_cap is not None and calories > calorie_cap
        ):
            raise ValueError(
                "Menu pengganti tidak memenuhi target gizi harian bersama menu lainnya. Pilih alternatif lain."
            )
        selected.extend(day_items)
        for nutrient in NUTRIENTS:
            nutrition_total[nutrient] += day_nutrition[nutrient]
        meals = []
        day_needs.append(defaultdict(Decimal))
        for meal, item in zip(meals_available, day_items):
            for link in item["ingredients"]:
                code = link.ingredient_id
                if code not in shopping:
                    shopping[code] = {
                        "name": link.ingredient.name,
                        "category": food_category(link.ingredient),
                        "quantity": Decimal("0"),
                        "cost": 0,
                    }
                shopping[code]["quantity"] += purchase_grams(link) * item["scale"]
                day_needs[-1][code] += purchase_grams(link) * item["scale"]
                shopping[code]["cost"] += item["ingredient_costs"][link.recipe_ingredient_code]
            meals.append(
                {
                    "instructions": item["recipe"].instructions,
                    "instruction_status": item["recipe"].instruction_status,
                    "instruction_review_note": item["recipe"].instruction_review_note,
                    "instruction_reviewed_on": item["recipe"].instruction_reviewed_on,
                    "servings": servings,
                    "type": meal,
                    "label": MEAL_LABELS[meal],
                    "recipe_code": item["recipe"].pk,
                    "name": item["recipe"].name,
                    "cost": item["cost"],
                    "estimated_quantities": any(
                        link.quantity_status == "estimated" for link in item["ingredients"]
                    ),
                    "calories": money(item["nutrition"]["calories"] / Decimal(servings)),
                    **({"with_rice": True} if item.get("with_rice") else {}),
                    **(
                        {"staple": item["staple"]}
                        if item.get("staple") and not item.get("with_rice")
                        else {}
                    ),
                }
            )
        output_schedule.append(
            {"number": day, "meals": meals, "protein": money(protein), "calories": money(calories)}
        )
    by_day = {}
    from_stock = allocate_stock(
        day_needs,
        edible_stock(stock, fruit_rules),
        starts_on or timezone.localdate(),
        frozen_days,
        by_day=by_day,
    )
    groups = defaultdict(list)
    for code, item in shopping.items():
        fruit_purchase = None
        if code in fruit_rules:
            fruit_purchase = whole_fruit_quote(item["quantity"], prices[code], fruit_rules[code])
            item["cost"] = fruit_purchase["cost"]
        used = from_stock.get(code, Decimal(0))
        left = item["quantity"] - used
        if not used:
            item["net_cost"] = item["cost"]
        elif left < 1:  # Stok dicatat per gram utuh; sisa di bawah 1 g bukan belanjaan.
            item["net_cost"] = 0
        elif code in fruit_rules:
            item["net_cost"] = whole_fruit_quote(left, prices[code], fruit_rules[code])["cost"]
        else:
            item["net_cost"] = round_up_price(item["cost"] * left / item["quantity"], 100)
        groups[item["category"]].append(
            {
                "ingredient_code": code,
                "name": item["name"],
                # Bumbu di bawah setengah gram tetap harus dibeli, jangan tertulis 0 g.
                "quantity": max(1, money(item["quantity"])),
                "cost": item["cost"],
                "from_stock": money(used),
                "net_cost": item["net_cost"],
                "purchase_units": fruit_purchase["units"] if fruit_purchase else None,
                "purchase_unit": fruit_rules[code]["unit"] if fruit_purchase else None,
                "purchase_gross_grams": money(fruit_purchase["gross_grams"])
                if fruit_purchase
                else None,
                "leftover_edible_grams": money(fruit_purchase["leftover_edible_grams"])
                if fruit_purchase
                else None,
                "price_reference": price_records[code].source
                if price_records[code].price_status == "retail_reference"
                else "",
                "price_reference_url": price_records[code].source_url
                if price_records[code].price_status == "retail_reference"
                else "",
            }
        )
    return protect_plan_instructions(
        {
            "net_total": sum(item["net_cost"] for item in shopping.values()),
            "stock_used": {code: money(grams) for code, grams in from_stock.items() if grams},
            "stock_used_by_day": {
                str(day): {code: money(grams) for code, grams in used.items() if grams}
                for day, used in by_day.items()
            },
            "needs_by_day": {
                str(day): {code: money(grams) for code, grams in needs.items()}
                for day, needs in enumerate(day_needs, start=1)
            },
            "schedule": output_schedule,
            "shopping_groups": [
                {
                    "name": category.replace("_", " ").title(),
                    "items": sorted(items, key=lambda item: item["name"]),
                }
                for category, items in sorted(groups.items())
            ],
            "total": sum(item["cost"] for item in shopping.values()),
            # Total = jumlah harga item (tiap item sudah per Rp100); field tetap ada untuk APK lama.
            "rounding_adjustment": 0,
            "fruit_purchase_estimates": any(code in fruit_rules for code in shopping),
            "estimated_quantities": any(
                meal["estimated_quantities"] for day in output_schedule for meal in day["meals"]
            ),
            "nutrition_proxy_names": sorted(
                {
                    link.ingredient.name
                    for item in selected
                    for link in item["ingredients"]
                    if "ESTIMASI PROKSI" in link.ingredient.calories_method
                }
            ),
            "nutrition_proxies": any(
                "ESTIMASI PROKSI" in link.ingredient.calories_method
                for item in selected
                for link in item["ingredients"]
            ),
            "purchase_yield_estimates": any(
                purchase_grams(link) > Decimal(str(link.quantity))
                for item in selected
                for link in item["ingredients"]
            ),
            "retail_price_references": any(
                price_records[code].price_status == "retail_reference" for code in shopping
            ),
            "nutrition": {
                nutrient: money(value / Decimal(len(schedule) * servings))
                for nutrient, value in nutrition_total.items()
            },
            "protein_floor": money(protein_floor) if protein_floor is not None else None,
            "calorie_cap": money(calorie_cap) if calorie_cap is not None else None,
        }
    )


def stock_used_by_schedule(schedule, inputs, *, stock, starts_on, frozen_days):
    """Gram per bahan yang diambil dari stok pantry untuk jadwal tersimpan; hanya memuat resep di
    jadwal itu. `inputs` adalah cleaned_data PlannerForm."""
    servings, targets = inputs["servings"], inputs["targets"]
    catalog = load_planner_catalog(
        inputs["meal_types"],
        servings,
        inputs["exclude_ingredients"],
        inputs["allergens"],
        halal_only=inputs["halal_only"],
        staple=staple_choice(inputs["rice"], servings, targets),
        recipe_codes={code for slots in schedule for code in slots.values()},
    )
    return quote_schedule(
        schedule,
        servings=servings,
        targets=targets,
        catalog=catalog,
        stock=stock,
        starts_on=starts_on,
        frozen_days=frozen_days,
    )["stock_used"]


STOCK_VALUE_SHARE = 2


def build_plan(*, stock=(), starts_on=None, frozen_days=frozenset(), **inputs):
    """Menyusun rencana menu bervariasi sesuai preferensi dengan biaya bersih dalam budget; jika ada
    stok pantry, pencarian bisa diperlebar senilai sebagian stok itu."""
    plain = {"stock": stock, "starts_on": starts_on, "frozen_days": frozen_days}
    requested = tuple(meal for meal in MEALS if meal in inputs.get("meal_types", ()))
    if not stock or inputs.get("fixed_schedule") is not None or not requested:
        return _build_plan(**inputs, **plain)[0]
    catalog = load_planner_catalog(
        requested,
        inputs["servings"],
        inputs["exclude_ingredients"],
        inputs.get("allergens", ()),
        halal_only=inputs.get("halal_only", True),
        staple=staple_choice(inputs.get("rice", "no"), inputs["servings"], inputs["targets"]),
        stock=stock,
    )
    budget = int(inputs["budget"])
    usable = {
        link.ingredient_id
        for items in catalog.candidates.values()
        for item in items
        for link in item["ingredients"]
    }
    value = sum(
        catalog.ingredient_purchase_cost(code, grams)
        for code, grams, _ in stock
        if code in usable and code in catalog.prices
    )
    widen = min(int(value) // STOCK_VALUE_SHARE, budget)

    def search(**extra):
        """Satu kali _build_plan memakai katalog yang sudah dimuat, opsional dengan search_budget."""
        return _build_plan(**inputs, **plain, catalog=catalog, **extra)[0]

    if widen < 500:
        return search()
    nutrition = set(inputs["targets"]) != {"seimbang"}
    safe = search() if nutrition else None
    if safe is not None and safe["within_budget"]:
        return safe
    widened = search(search_budget=budget + widen)
    if widened["within_budget"]:
        return widened
    return safe if safe is not None else search()


def _catalog_ceiling(candidates, meals, days):
    """Biaya termahal yang bisa dicapai katalog untuk seluruh rencana dengan pengulangan merata."""
    catalog_ceiling = 0
    for meal in meals:
        candidates_sorted = sorted(candidates[meal], key=lambda item: item["cost"], reverse=True)
        if len(candidates_sorted) >= days:
            catalog_ceiling += sum(item["cost"] for item in candidates_sorted[:days])
        else:
            catalog_ceiling += sum(item["cost"] for item in candidates_sorted)
            repeat_cap = max(1, ceil(days / len(candidates_sorted)))
            extra_uses = days - len(candidates_sorted)
            for item in candidates_sorted:
                take = min(repeat_cap - 1, extra_uses)
                catalog_ceiling += take * item["cost"]
                extra_uses -= take
                if extra_uses == 0:
                    break
    return catalog_ceiling


def _build_plan(
    *,
    budget,
    days,
    servings,
    meal_types,
    targets,
    exclude_ingredients,
    allergens=(),
    recent_recipe_codes=(),
    halal_only=True,
    prior_slot_recipes=None,
    fixed_schedule=None,
    seed=None,
    rice="no",
    stock=(),
    starts_on=None,
    frozen_days=frozenset(),
    search_budget=None,
    catalog=None,
):
    """Satu kali pencarian rencana; mengembalikan (hasil, katalog) agar katalog bisa dipakai ulang
    oleh pencarian berikutnya."""
    rng = Random(0 if seed is None else seed)
    requested_meals = tuple(meal for meal in MEALS if meal in meal_types)
    if not requested_meals:
        raise ValueError("Pilih minimal satu waktu makan.")
    if not targets or any(target not in TARGET_TAGS for target in targets):
        raise ValueError("Pilih minimal satu target gizi yang tersedia.")
    if "seimbang" in targets and len(set(targets)) > 1:
        raise ValueError("Seimbang tidak bisa digabung dengan target gizi lain.")
    recent_recipe_codes = set(recent_recipe_codes)
    prior_slot_recipes = prior_slot_recipes or {}
    catalog = catalog or load_planner_catalog(
        requested_meals,
        servings,
        exclude_ingredients,
        allergens,
        staple=staple_choice(rice, servings, targets),
        halal_only=halal_only,
        stock=stock,
    )
    candidates = catalog.candidates

    missing_meals = [meal for meal in requested_meals if not candidates[meal]]
    available_meals = tuple(meal for meal in requested_meals if candidates[meal])
    if not available_meals:
        requested_labels = ", ".join(MEAL_LABELS[meal].lower() for meal in requested_meals)
        raise ValueError(
            "Belum ada resep siap hitung yang cocok untuk waktu makan: "
            + requested_labels
            + ". Coba kurangi bahan yang dihindari atau lengkapi katalog resep."
        )

    for meal in available_meals:
        candidates[meal].sort(key=lambda item: item["recipe"].pk)
        if fixed_schedule is None:
            meals_only = [item for item in candidates[meal] if not fruit_only(item)]
            if meals_only:
                candidates[meal] = meals_only
            without_rice = [item for item in candidates[meal] if not rice_unwanted(rice, item)]
            if without_rice:
                candidates[meal] = without_rice
        prior_codes = prior_slot_recipes.get(meal, [])
        if fixed_schedule is None and days == 1 and prior_codes and prior_codes[0]:
            alternatives = [
                item for item in candidates[meal] if item["recipe"].pk != prior_codes[0]
            ]
            if alternatives:
                candidates[meal] = alternatives
    limit = search_budget or budget
    cap = meal_cost_cap(limit, days, len(available_meals))

    def search_pools(capped):
        """Pool kandidat per waktu makan; jika `capped`, hanya resep di bawah batas biaya per menu."""
        return {
            meal: _candidate_pool(
                [item for item in candidates[meal] if not capped or item["cost"] <= cap]
                or sorted(candidates[meal], key=lambda item: item["cost"])[:days],
                CANDIDATE_POOL_SIZE,
                days,
                rng,
                recent_recipe_codes,
                targets,
            )
            for meal in available_meals
        }

    def minimum_plan_cost(portions, plan_days):
        """Biaya termurah yang mungkin untuk jumlah porsi dan hari tertentu, dipakai untuk saran
        hari, orang, atau budget minimal."""
        total = 0
        for meal in available_meals:
            scaled_costs = []
            for item in candidates[meal]:
                recipe_scale = Decimal(portions) / Decimal(item["recipe"].base_servings)
                scaled_costs.append(
                    sum(
                        catalog.ingredient_purchase_cost(
                            link.ingredient_id, purchase_grams(link) * recipe_scale
                        )
                        for link in item["ingredients"]
                    )
                )
            scaled_costs.sort()
            if len(scaled_costs) >= plan_days:
                total += sum(scaled_costs[:plan_days])
            else:
                repeats, extras = divmod(plan_days, len(scaled_costs))
                total += repeats * sum(scaled_costs) + sum(scaled_costs[:extras])
        return total

    def codes_of(chosen):
        """Mengubah resep terpilih per waktu makan jadi list per hari berisi kode resep."""
        return [
            {meal: chosen[meal][day]["recipe"].pk for meal in available_meals}
            for day in range(days)
        ]

    def quote_codes(codes):
        """Menghitung jadwal kode resep dengan katalog, stok, dan tanggal pencarian ini."""
        return quote_schedule(
            codes,
            servings=servings,
            targets=targets,
            catalog=catalog,
            stock=stock,
            starts_on=starts_on,
            frozen_days=frozen_days,
        )

    budget_limit = int(Decimal(limit) // Decimal("500")) * 500
    preferred_path = False
    if fixed_schedule is not None:
        if len(fixed_schedule) != days:
            raise ValueError("Jumlah hari pada susunan menu tidak cocok.")
        quote = quote_codes(fixed_schedule)
        by_code = {
            meal: {item["recipe"].pk: item for item in candidates[meal]} for meal in available_meals
        }
        chosen_by_meal = {
            meal: [by_code[meal][slots[meal]] for slots in fixed_schedule]
            for meal in available_meals
        }
        feasible = True
    elif "tinggi_protein" in targets or "rendah_kalori" in targets:
        nutrition_args = (
            available_meals,
            days,
            servings,
            targets,
            budget_limit,
            recent_recipe_codes,
            prior_slot_recipes,
            rng,
        )
        try:
            chosen_by_meal = _nutrition_plan(search_pools(capped=True), *nutrition_args)
        except ValueError:
            chosen_by_meal = _nutrition_plan(search_pools(capped=False), *nutrition_args)
        feasible = True
    else:
        preferred_path = True
        preferred = {TARGET_TAGS[target] for target in targets}
        pools = search_pools(capped=True)
        meal_patterns = {
            meal: _recipe_patterns(
                pools[meal],
                days,
                preferred,
                recent_recipe_codes,
                prior_slot_recipes.get(meal, []),
                cost_step=100 * max(1, servings // 2),
            )
            for meal in available_meals
        }
        max_catalog_cost = sum(max(meal_patterns[meal]) for meal in available_meals)
        search_limit = min(budget_limit, max_catalog_cost)
        reachable = 1
        mask = (1 << (search_limit // 100 + 1)) - 1
        for meal in available_meals:
            next_reachable = 0
            for group_cost in meal_patterns[meal]:
                next_reachable |= reachable << (group_cost // 100)
            reachable = next_reachable & mask
            if not reachable:
                break

        feasible = bool(reachable)
        if feasible:
            best_total = (reachable.bit_length() - 1) * 100
            lowest = spend_floor(budget_limit)
            if best_total < lowest:
                lowest = best_total * (1 - CATALOG_VARIETY_SHARE)
            totals = [
                cost
                for cost in range(ceil(lowest / 100) * 100, best_total + 1, 100)
                if reachable >> (cost // 100) & 1
            ]
            total = rng.choice(totals)
            selected_patterns = _best_patterns_for_total(available_meals, meal_patterns, total)
            chosen_by_meal = _balance_days(
                {
                    meal: _spread(
                        selected_patterns[meal],
                        recent_recipe_codes,
                        prior_slot_recipes.get(meal, []),
                    )
                    for meal in available_meals
                },
                available_meals,
                prior_slot_recipes,
            )
        else:
            chosen_by_meal = {}
            for meal in available_meals:
                cheapest = meal_patterns[meal][min(meal_patterns[meal])]["items"]
                chosen_by_meal[meal] = _spread(
                    cheapest, recent_recipe_codes, prior_slot_recipes.get(meal, [])
                )

    if stock and fixed_schedule is None:
        chosen_by_meal = _order_days_by_expiry(
            chosen_by_meal, available_meals, stock, prior_slot_recipes
        )
    if fixed_schedule is None:
        quote = quote_codes(codes_of(chosen_by_meal))
    if stock and fixed_schedule is None and preferred_path:
        swapped = _prefer_stock(chosen_by_meal, candidates, avoid=recent_recipe_codes)
        if swapped is not None:
            swapped = _balance_days(swapped, available_meals, prior_slot_recipes)
            swapped = _order_days_by_expiry(swapped, available_meals, stock, prior_slot_recipes)
            try:
                swapped_quote = quote_codes(codes_of(swapped))
            except ValueError:
                swapped_quote = None
            if swapped_quote and (
                swapped_quote["net_total"] <= budget or quote["net_total"] > budget
            ):
                chosen_by_meal, quote = swapped, swapped_quote
    schedule, rounded_total, net = quote["schedule"], quote["total"], quote["net_total"]

    rounded_ceiling = round_up_price(
        _catalog_ceiling(candidates, available_meals, days), 500
    )
    if not feasible and net <= budget:
        feasible = True
    within_budget = feasible and net <= budget
    if within_budget:
        feasible_days = feasible_servings = []
        required_budget, smallest_budget = net, None
    else:
        feasible_days = [
            option
            for option in range(1, days)
            if round_up_price(minimum_plan_cost(servings, option), 500) <= budget
        ]
        feasible_servings = [
            option
            for option in range(1, servings)
            if round_up_price(minimum_plan_cost(option, days), 500) <= budget
        ]
        required_budget = min(round_up_price(minimum_plan_cost(servings, days), 500), net)
        smallest_budget = round_up_price(minimum_plan_cost(1, 1), 500)
    if fixed_schedule is not None:
        required_budget = net
    result = protect_plan_instructions(
        {
            "schedule": schedule,
            "meal_count": len(available_meals),
            "meal_labels": [MEAL_LABELS[meal] for meal in available_meals],
            "missing_meal_labels": [MEAL_LABELS[meal] for meal in missing_meals],
            "excluded_ingredients": sorted(catalog.excluded_names),
            "unmatched_exclusions": [
                term for term in exclude_ingredients if term not in catalog.matched_terms
            ],
            "planned_recipe_codes": sorted(
                {meal["recipe_code"] for day in schedule for meal in day["meals"]}
            ),
            **quote,
            "difference": (
                max(0, (int(budget) - net) // 100 * 100)
                if net <= budget
                else round_up_price(required_budget - int(budget), 100)
            ),
            "within_budget": within_budget,
            "spend_floor": spend_floor(budget),
            "meal_cost_cap": cap,
            "spend_floor_relaxed": within_budget and rounded_total < spend_floor(budget),
            "meal_cost_cap_relaxed": any(
                item["cost"] > cap for items in chosen_by_meal.values() for item in items
            ),
            "preference_notes": budget_preference_notes(schedule, rounded_total, budget),
            "minimum_budget": required_budget,
            "catalog_ceiling": rounded_ceiling,
            "catalog_cannot_use_all_budget": rounded_ceiling < budget,
            "feasible_days": max(feasible_days) if feasible_days else None,
            "feasible_servings": max(feasible_servings) if feasible_servings else None,
            "smallest_scenario_budget": smallest_budget,
            "repeated_recipes": len(
                {meal["recipe_code"] for day in schedule for meal in day["meals"]}
            )
            < sum(len(day["meals"]) for day in schedule),
            "region": REGION,
            "snapshot": catalog.price_date,
        }
    )
    return result, catalog


def replacement_options(
    *,
    budget,
    days,
    servings,
    meal_types,
    targets,
    exclude_ingredients,
    schedule,
    day,
    meal,
    current_total,
    allergens=(),
    halal_only=True,
    rice="no",
    stock=(),
    starts_on=None,
    frozen_days=frozenset(),
):
    """Menghitung ulang seluruh jadwal untuk tiap resep pengganti satu slot dengan aturan belanja
    yang sama seperti preview; hanya yang masih dalam budget dikembalikan."""
    requested_meals = tuple(item for item in MEALS if item in meal_types)
    catalog = load_planner_catalog(
        requested_meals,
        servings,
        exclude_ingredients,
        allergens,
        staple=staple_choice(rice, servings, targets),
        halal_only=halal_only,
        stock=stock,
    )
    candidates = catalog.candidates
    current_code = schedule[day - 1][meal]
    if stock:
        current_total = quote_schedule(
            schedule,
            servings=servings,
            targets=targets,
            catalog=catalog,
            stock=stock,
            starts_on=starts_on,
            frozen_days=frozen_days,
        )["net_total"]
    options = []
    fit = _target_fit(candidates.get(meal, []), targets)
    for item in candidates.get(meal, []):
        if item["recipe"].pk == current_code or rice_unwanted(rice, item):
            continue
        slots = [dict(slots) for slots in schedule]
        slots[day - 1][meal] = item["recipe"].pk
        try:
            quote = quote_schedule(
                slots,
                servings=servings,
                targets=targets,
                catalog=catalog,
                stock=stock,
                starts_on=starts_on,
                frozen_days=frozen_days,
            )
        except ValueError:
            continue
        if quote["net_total"] > budget:
            continue
        options.append(
            {
                "recipe_code": item["recipe"].pk,
                "name": item["recipe"].name,
                "delta": int(quote["net_total"] - Decimal(current_total)),
                "rank": (fruit_only(item), -fit[id(item)]),
            }
        )
    options.sort(
        key=lambda option: (
            option.pop("rank"),
            option["delta"],
            option["name"].casefold(),
            option["recipe_code"],
        )
    )
    return options
