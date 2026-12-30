"""Tombol "Sudah dimasak" lewat API: stok, idempotensi, batas hari, dan pembatalan."""

import json
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token

from apps.pantry.models import PantryItem, PantryMovement
from apps.planner.models import BudgetPlan, PlannedMeal
from apps.planner.planner import RICE_CODE
from apps.planner.services import JAKARTA, save_plan, stored_inputs, write_draft
from apps.recipe.models import CookingHistory
from apps.recipe.staples import ALL_STAPLE_CODES, tracked_staple_codes

from .test_pantry_rice import lunch, lunch_codes


class CookMealTests(TestCase):
    fixtures = ["catalog_seed"]

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("koki", password="Demo1234!")
        cls.other = get_user_model().objects.create_user("tetangga", password="Demo1234!")
        cls.lauk = lunch_codes()[0]
        cls.today = timezone.localdate(timezone=JAKARTA)

    def setUp(self):
        self.client.force_login(self.user)
        self.plan = self.save_lunch(self.user)
        self.meal = self.plan.meals.get()
        self.need = {
            code: Decimal(str(grams))
            for code, grams in self.plan.snapshot["needs_by_day"]["1"].items()
        }

    def draft_lunch(self, user):
        form, result = lunch(self.lauk, rice="yes")
        BudgetPlan.objects.filter(user=user, status="draft").delete()
        return write_draft(user, stored_inputs(form), result)

    def save_lunch(self, user, title="Masak"):
        draft = self.draft_lunch(user)
        return save_plan(user, draft.pk, draft.version, title)

    def batch(self, code, grams, days=30, **extra):
        return PantryItem.objects.create(
            user=self.user,
            session_id="test",
            name="Stok",
            quantity=grams,
            unit="g",
            **{"grams_per_unit": 1, **extra},
            ingredient_id=code,
            expiry_source="estimate",
            estimated_expires_on=self.today + timedelta(days=days),
        )

    def cook(self, meal=None, key=None, code=None, **headers):
        meal = meal or self.meal
        return self.client.post(
            f"/api/planner/meals/{meal.pk}/cook/",
            json.dumps(
                {"operation_key": str(key or uuid4()), "recipe_code": code or meal.recipe_id}
            ),
            content_type="application/json",
            **headers,
        )

    def undo(self, meal=None):
        return self.client.delete(f"/api/planner/meals/{(meal or self.meal).pk}/cook/")

    def left(self, batch):
        batch.refresh_from_db()
        return batch.quantity

    def test_uses_soonest_expiring_stock_first_including_the_staple(self):
        rice = self.need[RICE_CODE]
        late = self.batch(RICE_CODE, 500, days=20)
        soon = self.batch(RICE_CODE, rice - 10, days=2)
        response = self.cook()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((self.left(soon), self.left(late)), (0, 490))
        body = response.json()
        self.assertEqual(body["status"], "cooked")
        self.assertIn(RICE_CODE, [row["ingredient_code"] for row in body["used"]])
        self.assertNotIn(RICE_CODE, [row["ingredient_code"] for row in body["short"]])
        self.meal.refresh_from_db()
        self.assertEqual(self.meal.status, "cooked")
        history = CookingHistory.objects.get(user=self.user, planned_meal=self.meal)
        self.assertEqual((history.recipe_id, history.servings), (self.meal.recipe_id, 1))

    def test_short_stock_is_used_up_and_reported_instead_of_refused(self):
        rice = self.batch(RICE_CODE, 30)
        body = self.cook().json()
        self.assertEqual(self.left(rice), 0)
        short = {row["ingredient_code"]: row for row in body["short"]}
        # Bumbu dapur yang tidak dilacak pengguna dan selisih di bawah 1 g tidak dianggap kurang.
        untracked = ALL_STAPLE_CODES - tracked_staple_codes(self.user)
        self.assertEqual(
            set(short), {code for code, grams in self.need.items() if grams >= 1} - untracked
        )
        self.assertEqual(short[RICE_CODE]["short_grams"], float(self.need[RICE_CODE] - 30))
        self.assertEqual({row["reason"] for row in short.values()}, {"not_enough"})
        self.assertFalse(PantryItem.objects.filter(user=self.user, quantity__lt=0).exists())

    def test_unweighed_stock_is_left_alone_and_reported(self):
        pack = self.batch(RICE_CODE, 2, grams_per_unit=None)
        PantryItem.objects.filter(pk=pack.pk).update(unit="pcs")
        short = {row["ingredient_code"]: row["reason"] for row in self.cook().json()["short"]}
        self.assertEqual(short[RICE_CODE], "unknown_weight")
        self.assertEqual(self.left(pack), 2)

    def test_stock_reserved_by_another_saved_plan_is_not_taken(self):
        stock = self.batch(RICE_CODE, 60)
        second = self.save_lunch(self.user, "Rencana kedua")
        bought = self.client.post(
            reverse("planner:add_to_pantry", args=[second.pk]),
            json.dumps(
                {"version": second.version, "items": [{"ingredient_code": RICE_CODE, "grams": 20}]}
            ),
            content_type="application/json",
        )
        self.assertEqual(bought.status_code, 201, bought.content)
        body = self.cook().json()
        # Rencana kedua memakai 60 g stok ditambah 20 g belanjaannya.
        self.assertEqual(body["used"], [])
        short = {row["ingredient_code"]: row["reason"] for row in body["short"]}
        self.assertEqual(short[RICE_CODE], "reserved")
        self.assertEqual(self.left(stock), 60)
        body = self.cook(second.meals.get()).json()
        self.assertEqual(body["used"][0]["grams"], 80)
        self.assertEqual(self.left(stock), 0)

    def test_double_tap_and_second_device_only_deduct_once(self):
        rice = self.batch(RICE_CODE, 500)
        key = uuid4()
        first = self.cook(key=key).json()
        self.assertEqual(self.cook(key=key).json(), first)
        self.assertEqual(self.cook().json(), first)
        self.assertEqual(self.left(rice), 500 - self.need[RICE_CODE])
        self.assertEqual(CookingHistory.objects.filter(user=self.user).count(), 1)

    def test_only_own_saved_plans(self):
        theirs = self.save_lunch(self.other).meals.get()
        for meal in (theirs, self.draft_lunch(self.user).meals.get()):
            self.assertEqual(self.cook(meal).status_code, 404)
            self.assertEqual(self.undo(meal).status_code, 404)
        self.assertFalse(CookingHistory.objects.exists())

    def test_replaced_skipped_and_far_future_meals_conflict(self):
        self.assertEqual(self.cook(code="RCP-LAIN").status_code, 409)
        PlannedMeal.objects.filter(pk=self.meal.pk).update(
            scheduled_on=self.today + timedelta(days=2)
        )
        self.assertEqual(self.cook().status_code, 409)
        PlannedMeal.objects.filter(pk=self.meal.pk).update(status="skipped")
        self.assertEqual(self.cook().status_code, 409)
        PlannedMeal.objects.filter(pk=self.meal.pk).update(
            status="planned", scheduled_on=self.today + timedelta(days=1)
        )
        self.assertEqual(self.cook().status_code, 200)

    def test_invalid_bodies_are_rejected(self):
        url = f"/api/planner/meals/{self.meal.pk}/cook/"
        for data in (
            {},
            {"operation_key": "x", "recipe_code": self.lauk},
            [],
            {"operation_key": 1},
        ):
            response = self.client.post(url, json.dumps(data), content_type="application/json")
            self.assertEqual(response.status_code, 400, data)
            self.assertEqual(set(response.json()) & {"error", "code"}, {"error", "code"})

    def test_undo_same_day_returns_stock_to_its_batches(self):
        soon, late = self.batch(RICE_CODE, 30, days=2), self.batch(RICE_CODE, 500, days=20)
        key = uuid4()
        self.cook(key=key)
        for _ in range(2):
            response = self.undo()
            self.assertEqual((response.status_code, response.json()["status"]), (200, "planned"))
        self.assertEqual((self.left(soon), self.left(late)), (30, 500))
        self.assertFalse(CookingHistory.objects.exists())
        moves = PantryMovement.objects.filter(batch=soon).order_by("pk")
        self.assertEqual([row.quantity_after for row in moves], [0, 30])
        self.assertEqual(self.cook(key=key).status_code, 409)
        self.assertEqual(self.cook().status_code, 200)
        self.assertEqual(self.left(soon), 0)

    def test_undo_is_refused_on_a_later_day(self):
        self.cook()
        CookingHistory.objects.update(cooked_at=timezone.now() - timedelta(days=1))
        self.assertEqual(self.undo().status_code, 409)
        self.meal.refresh_from_db()
        self.assertEqual(self.meal.status, "cooked")

    def test_mobile_token_and_plan_and_dashboard_state(self):
        self.client.logout()
        auth = {"HTTP_AUTHORIZATION": f"Token {Token.objects.create(user=self.user).key}"}

        def state():
            plan = self.client.get(f"/api/planner/plans/{self.plan.pk}/", **auth).json()
            home = self.client.get("/api/dashboard/summary/", **auth).json()
            rows = (plan["result"]["schedule"][0]["meals"][0], home["plans"][0]["today_meals"][0])
            keys = ("slot_id", "status", "can_cook", "can_undo")
            self.assertEqual(*({key: row[key] for key in keys} for row in rows))
            return rows[0]

        self.assertEqual(
            [state()[key] for key in ("status", "can_cook", "can_undo", "cooked_at")],
            ["planned", True, False, None],
        )
        response = self.cook(**auth)
        self.assertEqual(response.status_code, 200)
        after = state()
        self.assertEqual(after["cooked_at"], response.json()["cooked_at"])
        self.assertEqual(
            [after[key] for key in ("status", "can_cook", "can_undo")], ["cooked", False, True]
        )

    def test_cooking_with_pantry_stock_does_not_raise_the_shopping_total(self):
        for code, grams in self.need.items():
            self.batch(code, grams)

        def total():
            return self.client.get(f"/api/planner/plans/{self.plan.pk}/").json()["result"][
                "net_total"
            ]

        before = total()
        self.cook()
        self.assertEqual(total(), before)
