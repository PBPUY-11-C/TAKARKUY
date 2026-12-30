import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.authtoken.models import Token

from apps.pantry.models import PantryItem
from apps.planner.models import BudgetPlan, PlanPreview, PlanPreviewQuota
from apps.planner.planner import build_plan
from apps.planner.services import clean_inputs, write_draft

INPUTS = {
    "budget": "1000000",
    "days": 1,
    "servings": 1,
    "meal_types": ["sarapan"],
    "targets": ["seimbang"],
    "exclude_ingredients": "",
}


class PlannerApiTestCase(TestCase):
    fixtures = ["catalog_seed"]

    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.user = users.create_user("planner", password="Demo1234!")
        cls.other = users.create_user("other", password="Demo1234!")
        cls.result = build_plan(**clean_inputs(INPUTS).cleaned_data, seed=1)
        assert cls.result["within_budget"]

    def setUp(self):
        self.client.force_login(self.user)

    def post(self, url, data):
        return self.client.post(url, data=json.dumps(data), content_type="application/json")

    def draft(self, user=None):
        return write_draft(user or self.user, dict(INPUTS), self.result)

    def saved(self, user=None):
        draft = self.draft(user)
        self.client.force_login(user or self.user)
        response = self.post(
            f"/api/planner/plans/{draft.pk}/save/", {"version": draft.version, "title": "Minggu ini"}
        )
        self.client.force_login(self.user)
        return BudgetPlan.objects.get(pk=response.json()["id"])


class PlannerApiTests(PlannerApiTestCase):
    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get("/api/planner/plans/").status_code, 403)

    def test_list_only_returns_own_plans(self):
        mine = self.draft()
        self.draft(self.other)
        response = self.client.get("/api/planner/plans/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.json()], [str(mine.pk)])
        self.assertEqual(response.json()[0]["status"], "draft")

    def test_detail_returns_schedule_and_shopping_list(self):
        plan = self.draft()
        body = self.client.get(f"/api/planner/plans/{plan.pk}/").json()
        self.assertEqual(body["id"], str(plan.pk))
        self.assertEqual(body["version"], plan.version)
        self.assertEqual(len(body["result"]["schedule"]), 1)
        self.assertIn("shopping_groups", body["result"])
        # HP memakai foto ini; tanpa kredit, lisensi CC BY dilanggar.
        for meal in body["result"]["schedule"][0]["meals"]:
            self.assertTrue(meal["photo"]["image_url"].startswith("http://testserver/static/"))
            self.assertTrue(meal["photo"]["license_name"])

    def test_other_users_plan_is_not_found(self):
        plan = self.draft(self.other)
        self.assertEqual(self.client.get(f"/api/planner/plans/{plan.pk}/").status_code, 404)
        response = self.post(f"/api/planner/plans/{plan.pk}/delete/", {"version": plan.version})
        self.assertEqual(response.status_code, 404)
        self.assertTrue(BudgetPlan.objects.filter(pk=plan.pk).exists())

    def test_delete_method_on_detail_route_with_body_or_query_version(self):
        plan = self.draft()
        stale = self.client.delete(f"/api/planner/plans/{plan.pk}/?version={plan.version + 9}")
        self.assertEqual(stale.status_code, 409)
        response = self.client.delete(
            f"/api/planner/plans/{plan.pk}/",
            data=json.dumps({"version": plan.version}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(BudgetPlan.objects.filter(pk=plan.pk).exists())
        mine = self.draft()
        query = f"/api/planner/plans/{mine.pk}/?version={mine.version}"
        self.assertEqual(self.client.delete(query).status_code, 200)
        theirs = self.draft(self.other)
        query = f"/api/planner/plans/{theirs.pk}/?version={theirs.version}"
        self.assertEqual(self.client.delete(query).status_code, 404)

    def test_create_makes_a_draft(self):
        response = self.post("/api/planner/plans/", INPUTS)
        self.assertEqual(response.status_code, 201)
        plan = BudgetPlan.objects.get(user=self.user)
        self.assertEqual(response.json()["id"], str(plan.pk))
        self.assertEqual(plan.status, "draft")

    def test_create_rejects_invalid_inputs(self):
        response = self.post("/api/planner/plans/", {**INPUTS, "days": 99})
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())
        self.assertFalse(BudgetPlan.objects.exists())

    def test_wrong_types_are_client_errors(self):
        draft = self.draft()
        save = {"version": draft.version, "title": "Minggu ini"}
        replace = {"replace_draft": True, "replace_draft_id": 5, "replace_draft_version": 1}
        for url, data, status in (
            (f"/api/planner/plans/{draft.pk}/save/", {**save, "starts_on": 5}, 400),
            (f"/api/planner/plans/{draft.pk}/save/", {**save, "starts_on": ["2026-01-01"]}, 400),
            ("/api/planner/plans/", {**INPUTS, **replace}, 409),
        ):
            with self.subTest(data=data):
                response = self.post(url, data)
                self.assertEqual(response.status_code, status, response.content)
                self.assertLessEqual({"error", "code"}, set(response.json()))

    def test_create_over_budget_returns_result_without_saving(self):
        response = self.post("/api/planner/plans/", {**INPUTS, "budget": "1"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["result"]["within_budget"])
        self.assertFalse(BudgetPlan.objects.exists())

    def test_create_needs_approval_to_replace_existing_draft(self):
        draft = self.draft()
        self.assertEqual(self.post("/api/planner/plans/", INPUTS).status_code, 409)
        response = self.post(
            "/api/planner/plans/",
            {
                **INPUTS,
                "replace_draft": True,
                "replace_draft_id": str(draft.pk),
                "replace_draft_version": draft.version,
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(BudgetPlan.objects.filter(user=self.user).count(), 1)

    def test_saved_draft_is_hidden_and_replaced_without_approval(self):
        saved = self.saved()
        rows = self.client.get("/api/planner/plans/").json()
        self.assertEqual([(row["id"], row["status"]) for row in rows], [(str(saved.pk), "saved")])
        self.assertEqual(self.post("/api/planner/plans/", INPUTS).status_code, 201)
        self.assertEqual(BudgetPlan.objects.filter(user=self.user, status="draft").count(), 1)
        self.assertEqual(len(self.client.get("/api/planner/plans/").json()), 2)

    def test_save_turns_draft_into_saved_plan_and_updates_title(self):
        plan = self.saved()
        self.assertEqual((plan.status, plan.title), ("saved", "Minggu ini"))
        response = self.post(
            f"/api/planner/plans/{plan.pk}/save/", {"version": plan.version, "title": "Ganti judul"}
        )
        self.assertEqual(response.status_code, 200)
        plan.refresh_from_db()
        self.assertEqual(plan.title, "Ganti judul")

    def test_save_validates_title(self):
        draft = self.draft()
        response = self.post(
            f"/api/planner/plans/{draft.pk}/save/", {"version": draft.version, "title": ""}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("title", response.json()["fields"])

    def test_stale_version_is_a_conflict(self):
        draft = self.draft()
        response = self.post(
            f"/api/planner/plans/{draft.pk}/save/", {"version": draft.version - 1, "title": "Lama"}
        )
        self.assertEqual(response.status_code, 409)

    def test_delete_removes_plan(self):
        plan = self.saved()
        response = self.post(f"/api/planner/plans/{plan.pk}/delete/", {"version": plan.version})
        self.assertEqual(response.status_code, 200)
        # Draft salinan yang tidak diubah ikut hilang, supaya HP tidak menampilkannya sebagai draft.
        self.assertFalse(BudgetPlan.objects.filter(user=self.user).exists())

    def test_form_posts_are_rejected(self):
        # API tidak memakai token CSRF, jadi hanya body JSON yang diterima: form lintas situs ditolak.
        draft = self.draft()
        response = self.client.post(
            f"/api/planner/plans/{draft.pk}/delete/", {"version": draft.version}
        )
        self.assertEqual(response.status_code, 415)
        self.assertTrue(BudgetPlan.objects.filter(pk=draft.pk).exists())

    def test_post_works_without_csrf_token(self):
        client = self.client_class(enforce_csrf_checks=True)
        token, _ = Token.objects.get_or_create(user=self.user)
        client.defaults["HTTP_AUTHORIZATION"] = f"Token {token.key}"
        response = client.post(
            "/api/planner/plans/", data=json.dumps(INPUTS), content_type="application/json"
        )
        self.assertEqual(response.status_code, 201)


class PlanChangeApiTests(PlannerApiTestCase):
    """Belanja ke pantry dan tukar menu lewat token, seperti yang dipakai APK."""

    def setUp(self):
        super().setUp()
        self.plan = self.saved()
        self.client.logout()
        self.use_token(self.user)
        self.url = f"/api/planner/plans/{self.plan.pk}/"

    def use_token(self, user):
        key = Token.objects.get_or_create(user=user)[0].key
        self.client.defaults["HTTP_AUTHORIZATION"] = f"Token {key}"

    def shopping(self):
        groups = self.client.get(self.url).json()["result"]["shopping_groups"]
        return {item["ingredient_code"]: item for group in groups for item in group["items"]}

    def replacement(self):
        body = self.client.get(f"{self.url}alternatives/?day=1&meal=sarapan").json()
        return {
            "version": body["version"],
            "action": "replace",
            "day": 1,
            "meal": "sarapan",
            "recipe": body["recipes"][0]["recipe_code"],
        }

    def assertError(self, response, status):
        self.assertEqual(response.status_code, status, response.content)
        self.assertLessEqual({"error", "code"}, set(response.json()))

    def test_purchases_enter_pantry_once_even_when_retried(self):
        code, item = next(iter(self.shopping().items()))
        self.assertEqual((item["in_pantry"], item["added_to_pantry"]), (0, False))
        body = {
            "version": self.plan.version,
            "items": [{"ingredient_code": code, "grams": item["to_buy"]}],
        }
        first = self.post(f"{self.url}pantry/", body)
        self.assertEqual(first.status_code, 201, first.content)
        again = self.post(f"{self.url}pantry/", body)
        self.assertEqual((again.status_code, again.json()), (201, first.json()))
        stock = PantryItem.objects.get(user=self.user)
        self.assertEqual((first.json(), stock.ingredient_id), ({"saved": 1, "ids": [stock.pk]}, code))
        item = self.shopping()[code]
        self.assertEqual((item["to_buy"], item["added_to_pantry"]), (0, True))
        body["items"][0]["grams"] += 1
        self.assertError(self.post(f"{self.url}pantry/", body), 409)
        self.assertEqual(PantryItem.objects.count(), 1)

    def test_invalid_purchases_are_rejected(self):
        code = next(iter(self.shopping()))
        row, version = {"ingredient_code": code, "grams": 5}, self.plan.version
        for data, status in (
            ({"version": version + 1, "items": [row]}, 409),
            ({"items": [row]}, 409),
            ({"version": version}, 400),
            ({"version": version, "items": [row, row]}, 400),
            ({"version": version, "items": [{**row, "grams": -1}]}, 400),
            ({"version": version, "items": [{**row, "ingredient_code": "ING-LAIN"}]}, 400),
            ([], 400),
        ):
            with self.subTest(data=data):
                self.assertError(self.post(f"{self.url}pantry/", data), status)
        self.assertFalse(PantryItem.objects.exists())

    def test_swap_is_previewed_applied_once_and_saved(self):
        body = self.replacement()
        preview = self.post(f"{self.url}preview/", body)
        self.assertEqual(preview.status_code, 200, preview.content)
        preview = preview.json()
        self.assertEqual(preview["delta"], preview["after"] - preview["before"])
        self.assertEqual(preview["schedule"][0]["meals"][0]["recipe_code"], body["recipe"])
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.version, body["version"])

        first = self.post(preview["apply_url"], {})
        self.assertEqual(first.status_code, 200, first.content)
        draft = first.json()
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(draft["result"]["schedule"][0]["meals"][0]["recipe_code"], body["recipe"])
        again = self.post(preview["apply_url"], {})
        self.assertEqual((again.status_code, again.json()), (200, draft))

        saved = self.post(
            f"/api/planner/plans/{draft['id']}/save/",
            {"version": draft["version"], "title": "Minggu ini", "replace_original": True},
        )
        self.assertEqual((saved.status_code, saved.json()["id"]), (200, str(self.plan.pk)))
        self.assertError(self.post(preview["apply_url"], {}), 409)

    def test_retried_apply_never_returns_a_draft_changed_since(self):
        first = self.post(f"{self.url}preview/", self.replacement()).json()
        draft = self.post(first["apply_url"], {}).json()
        self.url = f"/api/planner/plans/{draft['id']}/"
        second = self.post(f"{self.url}preview/", self.replacement()).json()
        # Pratinjau kedua membersihkan yang sudah dipakai, jadi pratinjau pertama tidak ada lagi.
        self.assertError(self.post(first["apply_url"], {}), 404)
        BudgetPlan.objects.get(pk=draft["id"]).save()
        PlanPreview.objects.filter(pk=second["id"]).update(used_at=self.plan.updated_at)
        self.assertError(self.post(second["apply_url"], {}), 409)

    def test_rearranging_with_new_inputs(self):
        body = {"version": self.plan.version, "action": "parameters", "inputs": {**INPUTS, "servings": 2}}
        preview = self.post(f"{self.url}preview/", body)
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual((preview.json()["servings"], preview.json()["previous_servings"]), (2, 1))
        draft = self.post(preview.json()["apply_url"], {}).json()
        self.assertEqual(draft["inputs"]["servings"], 2)

    def test_over_budget_preview_needs_an_approved_new_budget(self):
        preview = self.post(f"{self.url}preview/", self.replacement()).json()
        row = PlanPreview.objects.get(pk=preview["id"])
        row.inputs["budget"] = "1000"
        row.save()
        for data in ({}, {"new_budget": 1500}, {"new_budget": {}}):
            self.assertError(self.post(preview["apply_url"], data), 400)
        response = self.post(preview["apply_url"], {"new_budget": 1000000})
        self.assertEqual((response.status_code, response.json()["budget"]), (200, "1000000"))

    def test_invalid_previews_and_slots_are_rejected(self):
        body = self.replacement()
        for changes, status in (
            ({"version": body["version"] + 1}, 409),
            ({"version": "1"}, 409),
            ({"action": "hapus"}, 400),
            ({"day": 9}, 400),
            ({"meal": []}, 400),
            ({"recipe": "RCP-TIDAK-ADA"}, 400),
            ({"action": "parameters", "inputs": []}, 400),
        ):
            with self.subTest(changes=changes):
                self.assertError(self.post(f"{self.url}preview/", {**body, **changes}), status)
        for query in ("", "?day=x&meal=sarapan", "?day=1&meal=lain", "?day=2&meal=sarapan"):
            with self.subTest(query=query):
                self.assertError(self.client.get(f"{self.url}alternatives/{query}"), 400)
        self.assertFalse(PlanPreview.objects.exists())

    def test_preview_quota_is_shared_and_reported(self):
        PlanPreviewQuota.objects.filter(user=self.user).delete()
        body = self.replacement()
        PlanPreviewQuota.objects.filter(user=self.user).update(attempts=20)
        for response in (
            self.post(f"{self.url}preview/", body),
            self.client.get(f"{self.url}alternatives/?day=1&meal=sarapan"),
        ):
            self.assertError(response, 429)
            self.assertEqual(str(response.json()["retry_after"]), response["Retry-After"])

    def test_other_users_cannot_touch_plan_or_preview(self):
        code = next(iter(self.shopping()))
        body = self.replacement()
        preview = self.post(f"{self.url}preview/", body).json()
        self.use_token(self.other)
        purchase = {
            "version": self.plan.version,
            "items": [{"ingredient_code": code, "grams": 5}],
        }
        for response in (
            self.post(f"{self.url}pantry/", purchase),
            self.post(f"{self.url}preview/", body),
            self.client.get(f"{self.url}alternatives/?day=1&meal=sarapan"),
            self.post(preview["apply_url"], {}),
        ):
            self.assertError(response, 404)
        del self.client.defaults["HTTP_AUTHORIZATION"]
        self.assertError(self.post(preview["apply_url"], {}), 403)
        self.assertFalse(PantryItem.objects.exists())
        self.assertIsNone(PlanPreview.objects.get().used_at)
