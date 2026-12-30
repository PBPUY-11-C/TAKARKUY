"""Koreksi audit resep: berat belanja, hitung ulang, dan batas wajar resep yang dipakai planner."""

import csv
import json
from collections import defaultdict

from django.conf import settings
from django.test import SimpleTestCase

from data.recipe_corrections import apply_corrections, purchase_grams


def item(category, calories):
    return dict(
        name="x",
        category=category,
        calories_per_100g=calories,
        protein_per_100g=0,
        carbs_per_100g=0,
        fat_per_100g=0,
    )


class ApplyCorrectionsTests(SimpleTestCase):
    def setUp(self):
        self.items = {
            "ING-DAGING-AYAM-BROILER": item("protein", 200),
            "ING-GARAM": item("bumbu", 0),
        }
        self.prices = {code: dict(price_rupiah=40000, quantity=1) for code in self.items}
        self.recipes = [dict(recipe_code="R1", base_servings="2", is_plannable="true")]
        self.links = [
            dict(
                recipe_code="R1",
                ingredient_code="ING-DAGING-AYAM-BROILER",
                quantity="116",
                quantity_status="estimated",
                raw_text=json.dumps([dict(quantity_g=116, purchase_quantity_g=200)]),
                source="s",
            )
        ]
        self.tags = [dict(recipe_code="R1", tag="tanpa_garam_tambahan")]
        self.estimates = [dict(recipe_code="R1")]

    def apply(self, correction):
        apply_corrections(
            {"R1": correction},
            self.recipes,
            self.links,
            self.tags,
            self.estimates,
            self.items,
            self.prices,
            lambda *parts: "-".join(parts),
        )

    def test_change_keeps_bone_ratio_and_recomputes_cost_nutrition_and_tags(self):
        self.apply(
            {
                "base_servings": 4,
                "ingredients": {
                    "ING-DAGING-AYAM-BROILER": {"quantity_g": 232, "reason": "uji"},
                    "ING-GARAM": {"quantity_g": 4, "reason": "uji"},
                },
            }
        )
        self.assertAlmostEqual(purchase_grams(self.links[0]), 400)
        self.assertEqual(self.estimates[0]["cost_total_rupiah"], "16160.00")
        self.assertEqual(self.estimates[0]["calories_per_serving"], "116.00")
        self.assertEqual({row["tag"] for row in self.tags}, {"rendah_kalori"})

    def test_correction_that_no_longer_matches_the_source_is_rejected(self):
        with self.assertRaises(ValueError):
            self.apply({"removed": {"ING-GARAM": "uji"}})


class PublishedRecipeSanityTests(SimpleTestCase):
    def test_portions_are_edible(self):
        def rows(name):
            path = settings.BASE_DIR / "data/processed" / name
            with path.open(encoding="utf-8", newline="") as handle:
                return list(csv.DictReader(handle))

        grams = defaultdict(dict)
        for row in rows("recipe_ingredients.csv"):
            grams[row["recipe_code"]][row["ingredient_code"]] = float(row["quantity"])
        nutrition = {row["recipe_code"]: row for row in rows("recipe_estimated_nutrition.csv")}
        for recipe in rows("recipes.csv"):
            if recipe["is_plannable"] != "true" or recipe["is_active"] != "true":
                continue
            code, portions = recipe["recipe_code"], int(recipe["base_servings"])
            with self.subTest(code=code, name=recipe["name"]):
                self.assertLessEqual(grams[code].get("ING-GARAM", 0) / portions, 4)
                self.assertLessEqual(float(nutrition[code]["calories_per_serving"]), 900)
                self.assertLessEqual(float(nutrition[code]["protein_per_serving_g"]), 60)
