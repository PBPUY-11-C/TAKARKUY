from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.catalog.models import Ingredient, IngredientPrice, Recipe
from apps.planner.forms import PlannerForm
from apps.planner.planner import (
    MEALS,
    _recipe_patterns,
    build_plan,
    money,
    purchase_grams,
    replacement_options,
)
from apps.planner.purchase_units import load_fruit_rules, whole_fruit_quote


class PlannerCatalogTests(TestCase):
    fixtures = ["catalog_seed"]

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("planner-catalog"))

    def post_planner(self, data):
        return self.client.post("/planner/", {**data, "new_plan": "1"}, follow=True)

    def test_whole_chicken_purchase_uses_gross_mass_but_nutrition_uses_meat(self):
        recipe = Recipe.objects.get(pk="RCP-KAGGLE-4473027")
        Recipe.objects.exclude(pk=recipe.pk).update(is_active=False)
        links = list(recipe.recipeingredient_set.select_related("ingredient").all())
        chicken = next(link for link in links if link.ingredient_id == "ING-DAGING-AYAM-KAMPUNG")
        self.assertEqual(purchase_grams(chicken), Decimal("1000"))
        result = build_plan(
            budget=Decimal("100000"),
            days=1,
            servings=1,
            meal_types=[recipe.meal_type],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        item = next(
            item
            for group in result["shopping_groups"]
            for item in group["items"]
            if item["name"] == chicken.ingredient.name
        )
        self.assertEqual(item["quantity"], money(Decimal("1000") / recipe.base_servings))
        protein = sum(
            Decimal(str(link.quantity)) * Decimal(str(link.ingredient.protein_per_100g)) / 100
            for link in links
        )
        self.assertEqual(result["schedule"][0]["protein"], money(protein / recipe.base_servings))
        self.assertTrue(result["purchase_yield_estimates"])
        self.assertIn("Daun Salam Segar (Estimasi)", result["nutrition_proxy_names"])
        response = self.post_planner(
            {
                "budget": "100000",
                "days": "1",
                "servings": "1",
                "meal_types": [recipe.meal_type],
                "targets": ["seimbang"],
                "exclude_ingredients": "",
            },
        )
        self.assertNotContains(response, "Foto belum tersedia untuk resep ini.")
        names = {
            item["name"] for group in response.context["shopping_groups"] for item in group["items"]
        }
        self.assertIn(chicken.ingredient.name, names)

    def test_tiny_purchase_is_never_listed_as_zero_grams(self):
        recipe = Recipe.objects.get(pk="RCP-KAGGLE-4473027")
        Recipe.objects.exclude(pk=recipe.pk).update(is_active=False)
        link = recipe.recipeingredient_set.exclude(ingredient_id="ING-DAGING-AYAM-KAMPUNG").first()
        link.quantity, link.quantity_status = Decimal("0.1") * recipe.base_servings, "curated"
        link.save()
        result = build_plan(
            budget=Decimal("200000"),
            days=1,
            servings=1,
            meal_types=[recipe.meal_type],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        items = [item for group in result["shopping_groups"] for item in group["items"]]
        self.assertIn(link.ingredient_id, [item["ingredient_code"] for item in items])
        self.assertGreaterEqual(min(item["quantity"] for item in items), 1)

    def test_legacy_estimates_without_purchase_metadata_keep_original_quantity(self):
        link = SimpleNamespace(
            quantity=150, quantity_status="estimated", raw_text='[{"quantity_g": 150}]'
        )
        self.assertEqual(purchase_grams(link), Decimal("150"))

    def test_estimated_recipe_uses_package_price_and_exposes_provenance(self):
        Recipe.objects.exclude(pk="RCP-TMDB-53281").update(is_active=False)
        result = build_plan(
            budget=Decimal("100000"),
            days=1,
            servings=1,
            meal_types=["makan_siang"],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        self.assertTrue(result["within_budget"])
        self.assertTrue(result["estimated_quantities"])
        self.assertTrue(result["retail_price_references"])
        ingredients = {
            item["name"]: item for group in result["shopping_groups"] for item in group["items"]
        }
        self.assertEqual(
            ingredients["Parsley Segar"]["price_reference"], "UbiFresh Pasar Modern BSD"
        )
        response = self.post_planner(
            {
                "budget": "100000",
                "days": "1",
                "servings": "1",
                "meal_types": ["makan_siang"],
                "targets": ["seimbang"],
                "exclude_ingredients": "",
            },
        )
        self.assertContains(response, "Unduh Daftar Belanja (PDF)")

    def test_local_price_overrides_newer_retail_reference_for_same_ingredient(self):
        Recipe.objects.exclude(pk="RCP-TMDB-53281").update(is_active=False)
        garut = IngredientPrice.objects.filter(region="Kabupaten Garut").latest("recorded_at")
        IngredientPrice.objects.filter(ingredient_id="ING-PARSLEY").update(
            recorded_at=garut.recorded_at + timedelta(days=1)
        )
        IngredientPrice.objects.create(
            price_code="PRC-TEST-PARSLEY",
            ingredient_id="ING-PARSLEY",
            price_rupiah=10000,
            quantity=1,
            unit="kg",
            region="Kabupaten Garut",
            recorded_at=garut.recorded_at,
            source="Tes harga lokal",
            source_url="https://example.com/price",
            price_status="published",
        )
        result = build_plan(
            budget=Decimal("100000"),
            days=1,
            servings=1,
            meal_types=["makan_siang"],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        parsley = next(
            item
            for group in result["shopping_groups"]
            for item in group["items"]
            if item["name"] == "Parsley Segar"
        )
        self.assertEqual(parsley["price_reference"], "")

    def test_dori_nutrition_proxy_is_visible_in_result(self):
        Recipe.objects.exclude(pk="RCP-MVP-070").update(is_active=False)
        result = build_plan(
            budget=Decimal("100000"),
            days=1,
            servings=1,
            meal_types=["makan_siang", "makan_malam"],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        self.assertTrue(result["nutrition_proxies"])

    def test_whole_fruit_quote_aggregates_servings_and_keeps_leftovers(self):
        banana = load_fruit_rules()["ING-PISANG"]
        daily = whole_fruit_quote(Decimal("120"), Decimal("6588"), banana)
        combined = whole_fruit_quote(Decimal("360"), Decimal("6588"), banana)
        self.assertEqual(daily["units"], 2)
        self.assertEqual(combined["units"], 5)
        self.assertLess(combined["cost"], daily["cost"] * 3)
        self.assertGreater(combined["leftover_edible_grams"], 0)

    def test_generous_budget_does_not_fill_breakfast_with_fruit_only_recipes(self):
        fruit = {
            recipe.pk
            for recipe in Recipe.objects.filter(is_active=True, is_plannable=True)
            if {link.ingredient.category for link in recipe.recipeingredient_set.all()}
            == {"buah"}
        }
        self.assertTrue(fruit)
        for seed in range(5):
            result = build_plan(
                budget=Decimal("150000"),
                days=3,
                servings=2,
                meal_types=["sarapan"],
                targets=["seimbang"],
                exclude_ingredients=[],
                seed=seed,
            )
            chosen = {meal["recipe_code"] for day in result["schedule"] for meal in day["meals"]}
            self.assertFalse(chosen & fruit, seed)

    def test_replacement_options_rank_target_fit_then_price_change(self):
        inputs = dict(
            budget=Decimal("150000"),
            days=1,
            servings=1,
            meal_types=["sarapan"],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        plan = build_plan(**inputs, seed=1)
        schedule = [{"sarapan": plan["schedule"][0]["meals"][0]["recipe_code"]}]
        options = replacement_options(
            **inputs, schedule=schedule, day=1, meal="sarapan", current_total=plan["total"]
        )
        balanced = set(
            Recipe.objects.filter(recipetag__tag="seimbang_internal").values_list("pk", flat=True)
        )
        fruit = {
            recipe.pk
            for recipe in Recipe.objects.filter(is_active=True, is_plannable=True)
            if {link.ingredient.category for link in recipe.recipeingredient_set.all()}
            == {"buah"}
        }
        ranks = [
            (option["recipe_code"] in fruit, option["recipe_code"] not in balanced)
            for option in options
        ]
        self.assertGreater(len(options), 10)
        self.assertEqual(ranks, sorted(ranks))
        for rank in set(ranks):
            deltas = [o["delta"] for o, r in zip(options, ranks, strict=True) if r == rank]
            self.assertEqual(deltas, sorted(deltas))
        self.assertTrue(all(set(option) == {"recipe_code", "name", "delta"} for option in options))

    def test_three_people_one_day_and_one_person_three_days_buy_same_fruit(self):
        Recipe.objects.exclude(pk="RCP-MVP-022").update(is_active=False)
        self.assertTrue(Recipe.objects.get(pk="RCP-MVP-022").is_plannable)
        settings = dict(
            budget=Decimal("25000"),
            meal_types=["sarapan"],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        together = build_plan(days=1, servings=3, **settings)
        spread = build_plan(days=3, servings=1, **settings)
        self.assertTrue(together["within_budget"])
        self.assertTrue(spread["within_budget"])
        self.assertEqual(together["total"], spread["total"])
        first = {
            item["name"]: item for group in together["shopping_groups"] for item in group["items"]
        }
        second = {
            item["name"]: item for group in spread["shopping_groups"] for item in group["items"]
        }
        for name in ("Pisang", "Jeruk"):
            self.assertEqual(first[name]["purchase_units"], second[name]["purchase_units"])
            self.assertEqual(first[name]["cost"], second[name]["cost"])
            self.assertGreater(first[name]["leftover_edible_grams"], 0)
        response = self.post_planner(
            {
                "budget": "25.000",
                "days": "3",
                "servings": "1",
                "meal_types": ["sarapan"],
                "targets": ["seimbang"],
                "exclude_ingredients": "",
            },
        )
        fruit = [
            item
            for group in response.context["shopping_groups"]
            for item in group["items"]
            if item.get("purchase_units")
        ]
        self.assertEqual({item["purchase_units"] for item in fruit}, {5})

    def test_kubis_is_grouped_as_vegetable_even_with_old_catalog_category(self):
        kubis = Ingredient.objects.get(pk="ING-KUBIS")
        self.assertEqual(kubis.category, "sayur")
        kubis.category = "karbohidrat"
        kubis.save(update_fields=["category"])
        result = build_plan(
            budget=Decimal("1000000"),
            days=7,
            servings=2,
            meal_types=MEALS,
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        kubis_groups = [
            group["name"]
            for group in result["shopping_groups"]
            if any(item["name"] == "Kubis" for item in group["items"])
        ]
        self.assertEqual(kubis_groups, ["Sayur"])

    def test_budget_accepts_indonesian_thousands_separator(self):
        form = PlannerForm(
            {
                "budget": "1.000.000",
                "days": "1",
                "servings": "1",
                "meal_types": ["sarapan"],
                "targets": ["seimbang"],
                "exclude_ingredients": "",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["budget"], Decimal("1000000"))

    def test_can_select_high_protein_and_low_calorie_together(self):
        form = PlannerForm(
            {
                "budget": "150.000",
                "days": "1",
                "servings": "1",
                "meal_types": list(MEALS),
                "targets": ["tinggi_protein", "rendah_kalori"],
                "exclude_ingredients": "",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["targets"], ["tinggi_protein", "rendah_kalori"])
        result = build_plan(
            budget=form.cleaned_data["budget"],
            days=1,
            servings=1,
            meal_types=MEALS,
            targets=form.cleaned_data["targets"],
            exclude_ingredients=[],
        )
        self.assertTrue(result["within_budget"])
        self.assertEqual(result["protein_floor"], 80)
        self.assertEqual(result["calorie_cap"], 1150)
        self.assertGreaterEqual(result["schedule"][0]["protein"], 80)
        self.assertLessEqual(result["schedule"][0]["calories"], 1150)

    def test_nutritional_targets_apply_to_each_selected_day_not_each_recipe(self):
        result = build_plan(
            budget=Decimal("1000000"),
            days=7,
            servings=1,
            meal_types=MEALS,
            targets=["tinggi_protein", "rendah_kalori"],
            exclude_ingredients=[],
        )
        self.assertTrue(result["within_budget"])
        self.assertEqual(result["protein_floor"], 80)
        self.assertEqual(result["calorie_cap"], 1150)
        self.assertEqual(len(result["schedule"]), 7)
        for day in result["schedule"]:
            self.assertGreaterEqual(day["protein"], 80)
            self.assertLessEqual(day["calories"], 1150)
            self.assertEqual(len(day["meals"]), 3)

    def test_single_nutritional_targets_use_only_their_own_metric(self):
        for targets, expected_protein, expected_calories in (
            (["tinggi_protein"], 80, None),
            (["rendah_kalori"], None, 1150),
        ):
            with self.subTest(targets=targets):
                result = build_plan(
                    budget=Decimal("300000"),
                    days=1,
                    servings=1,
                    meal_types=MEALS,
                    targets=targets,
                    exclude_ingredients=[],
                )
                self.assertEqual(result["protein_floor"], expected_protein)
                self.assertEqual(result["calorie_cap"], expected_calories)
                if expected_protein is not None:
                    self.assertGreaterEqual(result["schedule"][0]["protein"], expected_protein)
                if expected_calories is not None:
                    self.assertLessEqual(result["schedule"][0]["calories"], expected_calories)

    def test_partial_meal_targets_do_not_claim_full_day_totals(self):
        result = build_plan(
            budget=Decimal("300000"),
            days=1,
            servings=1,
            meal_types=["makan_siang", "makan_malam"],
            targets=["tinggi_protein", "rendah_kalori"],
            exclude_ingredients=[],
        )
        self.assertEqual(result["protein_floor"], 54)
        self.assertEqual(result["calorie_cap"], 650)
        self.assertGreaterEqual(result["schedule"][0]["protein"], 54)
        self.assertLessEqual(result["schedule"][0]["calories"], 650)

    def test_no_high_protein_breakfast_does_not_return_under_target_menu(self):
        with self.assertRaisesMessage(ValueError, "Belum ada kombinasi menu"):
            build_plan(
                budget=Decimal("300000"),
                days=1,
                servings=1,
                meal_types=["sarapan"],
                targets=["tinggi_protein"],
                exclude_ingredients=[],
            )

    def test_nutritional_target_does_not_silently_fall_back(self):
        with patch("apps.planner.planner.HIGH_PROTEIN_GRAMS_PER_DAY", Decimal("10000")):
            with self.assertRaisesMessage(ValueError, "Belum ada kombinasi menu"):
                build_plan(
                    budget=Decimal("1000000"),
                    days=1,
                    servings=1,
                    meal_types=MEALS,
                    targets=["tinggi_protein"],
                    exclude_ingredients=[],
                )

    def test_nutritional_target_reports_insufficient_budget(self):
        with self.assertRaisesMessage(ValueError, "Budget belum cukup untuk target gizi"):
            build_plan(
                budget=Decimal("1000"),
                days=1,
                servings=1,
                meal_types=MEALS,
                targets=["tinggi_protein", "rendah_kalori"],
                exclude_ingredients=[],
            )

    def test_nutritional_result_renders_daily_targets(self):
        response = self.post_planner(
            {
                "budget": "300.000",
                "days": "1",
                "servings": "1",
                "meal_types": list(MEALS),
                "targets": ["tinggi_protein", "rendah_kalori"],
                "exclude_ingredients": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "≥ 80 g protein")
        self.assertContains(response, "≤ 1150 kkal")
        self.assertContains(response, "kkal / orang")

    def test_budget_rejects_cents_and_explains_invalid_input(self):
        base = {"days": "1", "servings": "1", "meal_types": ["sarapan"], "targets": ["seimbang"]}
        for raw in ("Rp 150.000", "150000", "rp150000"):
            form = PlannerForm({**base, "budget": raw})
            self.assertTrue(form.is_valid(), (raw, form.errors))
            self.assertEqual(form.cleaned_data["budget"], Decimal("150000"))
        for raw in ("Rp 150.000,00", "150.000,50"):
            form = PlannerForm({**base, "budget": raw})
            self.assertEqual(
                form.errors["budget"], ["Tulis tanpa koma atau sen, misalnya 150.000."]
            )
        response = self.post_planner({**base, "budget": "seratus ribu", "meal_types": []})
        self.assertContains(
            response, "Budget: Masukkan nominal rupiah dengan angka, misalnya 10.000."
        )
        self.assertContains(response, "Waktu makan: Pilih minimal satu waktu makan.")

    def test_nutrition_rings_use_label_reference_and_cap_at_full(self):
        from apps.planner.plan_views import nutrition_rings

        rings = nutrition_rings({"calories": 1075, "protein": 90, "carbs": 160, "fat": 26})
        self.assertEqual([ring["percent"] for ring in rings], [50, 100, 49, 38])
        self.assertEqual(rings[1]["value"], "90 g")
        response = self.post_planner(
            {"budget": "150.000", "days": "1", "servings": "1", "meal_types": ["sarapan"],
             "targets": ["seimbang"]}
        )
        self.assertContains(response, "% dari acuan label gizi 2150")

    def test_landing_prefill_reads_rupiah_with_thousands_dots(self):
        from django.http import QueryDict

        from apps.planner.plan_views import landing_prefill

        values = landing_prefill(QueryDict("budget=150.000&days=3&servings=2&meal_types=sarapan"))
        self.assertEqual(values, {"budget": 150000, "days": 3, "servings": 2, "meal_types": ["sarapan"]})
        self.assertNotIn("budget", landing_prefill(QueryDict("budget=Rp150.000,00")))

    def test_balanced_cannot_be_combined_with_specific_targets(self):
        form = PlannerForm(
            {
                "budget": "150.000",
                "days": "1",
                "servings": "1",
                "meal_types": ["sarapan"],
                "targets": ["seimbang", "tinggi_protein"],
                "exclude_ingredients": "",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("Seimbang tidak bisa digabung", str(form.errors["targets"]))
        with self.assertRaisesMessage(ValueError, "Seimbang tidak bisa digabung"):
            build_plan(
                budget=Decimal("150000"),
                days=1,
                servings=1,
                meal_types=["sarapan"],
                targets=["seimbang", "tinggi_protein"],
                exclude_ingredients=[],
            )

    def test_same_cost_prefers_recipe_matching_both_targets(self):
        candidates = [
            {"recipe": SimpleNamespace(pk="protein"), "cost": 100, "tags": {"tinggi_protein"}},
            {
                "recipe": SimpleNamespace(pk="both"),
                "cost": 100,
                "tags": {"tinggi_protein", "rendah_kalori"},
            },
            {"recipe": SimpleNamespace(pk="low_calorie"), "cost": 100, "tags": {"rendah_kalori"}},
        ]
        for item in candidates:
            item["protein_group"] = "telur"
        patterns = _recipe_patterns(candidates, 1, {"tinggi_protein", "rendah_kalori"}, set())
        self.assertEqual(patterns[100]["items"][0]["recipe"].pk, "both")

    def test_egg_and_tomato_exclusion_keeps_banana_breakfast(self):
        result = build_plan(
            budget=Decimal("1000000"),
            days=1,
            servings=1,
            meal_types=MEALS,
            targets=["seimbang"],
            exclude_ingredients=["telur", "tomat"],
        )
        self.assertTrue(result["within_budget"])
        self.assertEqual(result["missing_meal_labels"], [])
        self.assertTrue(any(meal["label"] == "Pagi" for meal in result["schedule"][0]["meals"]))

    def test_catalog_has_at_least_five_recipes_for_each_meal(self):
        for meal in ("sarapan", "makan_siang", "makan_malam"):
            self.assertGreaterEqual(
                Recipe.objects.filter(
                    is_active=True,
                    is_plannable=True,
                    meal_type=meal,
                ).count(),
                5,
            )

    def test_seven_day_plan_varies_across_available_egg_free_breakfasts(self):
        result = build_plan(
            budget=Decimal("1000000"),
            days=7,
            servings=1,
            meal_types=["sarapan"],
            targets=["seimbang"],
            exclude_ingredients=["telur"],
        )
        breakfast_codes = [day["meals"][0]["recipe_code"] for day in result["schedule"]]
        counts = {}
        for code in breakfast_codes:
            counts[code] = counts.get(code, 0) + 1
        self.assertEqual(len(breakfast_codes), 7)
        self.assertGreaterEqual(len(counts), 2)
        self.assertLessEqual(max(counts.values()), 4)

    def test_replanning_same_day_avoids_previous_recipe_when_alternative_exists(self):
        first = build_plan(
            budget=Decimal("1000000"),
            days=7,
            servings=1,
            meal_types=["sarapan"],
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        previous_day_five_recipe = first["schedule"][4]["meals"][0]["recipe_code"]
        replanned = build_plan(
            budget=Decimal("1000000"),
            days=1,
            servings=1,
            meal_types=["sarapan"],
            targets=["seimbang"],
            exclude_ingredients=[],
            recent_recipe_codes=first["planned_recipe_codes"],
            prior_slot_recipes={"sarapan": [previous_day_five_recipe]},
        )
        self.assertNotEqual(
            replanned["schedule"][0]["meals"][0]["recipe_code"], previous_day_five_recipe
        )

    def test_empty_meal_type_does_not_hide_other_meals(self):
        Recipe.objects.filter(meal_type="sarapan").update(is_active=False)
        result = build_plan(
            budget=Decimal("1000000"),
            days=1,
            servings=1,
            meal_types=MEALS,
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        self.assertIn("Pagi", result["missing_meal_labels"])
        self.assertEqual(result["meal_labels"], ["Siang", "Malam"])

    def test_plan_never_exceeds_budget_and_maximizes_available_recipe_mix(self):
        result = build_plan(
            budget=Decimal("1000000"),
            days=1,
            servings=1,
            meal_types=MEALS,
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        self.assertLessEqual(result["total"], 1000000)
        self.assertTrue(result["catalog_cannot_use_all_budget"])
        self.assertGreaterEqual(result["catalog_ceiling"], result["total"])

    def test_seven_day_large_budget_stays_varied_and_below_limit(self):
        result = build_plan(
            budget=Decimal("1000000"),
            days=7,
            servings=1,
            meal_types=MEALS,
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        self.assertTrue(result["within_budget"])
        self.assertLessEqual(result["total"], result["catalog_ceiling"])
        self.assertEqual(len(result["planned_recipe_codes"]), 21)

    def test_minimum_budget_accounts_for_distinct_recipes(self):
        result = build_plan(
            budget=Decimal("1000"),
            days=7,
            servings=5,
            meal_types=MEALS,
            targets=["seimbang"],
            exclude_ingredients=[],
        )
        self.assertFalse(result["within_budget"])
        self.assertEqual(result["minimum_budget"], result["total"])

    def test_budget_limit_is_never_exceeded(self):
        settings = dict(
            days=7, servings=2, meal_types=MEALS, targets=["seimbang"], exclude_ingredients=[]
        )
        for budget in ("150000", "400000", "1000000"):
            result = build_plan(budget=Decimal(budget), **settings)
            self.assertTrue(result["within_budget"])
            self.assertLessEqual(result["total"], Decimal(budget))
