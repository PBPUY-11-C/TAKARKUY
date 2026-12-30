"""Impor katalog otomatis saat server menyala: sekali per isi fixture dan tidak pernah menghentikan server."""

import json
import runpy
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from apps.catalog.management.commands.startup_tasks import Command
from apps.catalog.models import CatalogImport, Ingredient, IngredientPrice, Recipe
from apps.recipe.models import RecipeFavorite


def price(code, rupiah, day):
    return {
        "model": "catalog.ingredientprice",
        "pk": code,
        "fields": {
            "ingredient": "ING-TEST",
            "price_rupiah": str(rupiah),
            "quantity": 1,
            "unit": "kg",
            "recorded_at": day,
        },
    }


class StartupTasksTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fixture.json"

    def start(self, *prices, name="Bahan"):
        """Meniru server menyala dengan fixture berisi satu bahan, satu resep, dan harga prices."""
        ingredient = {"name": name, "category": "bumbu", "base_unit": "g"}
        records = [
            {"model": "catalog.ingredient", "pk": "ING-TEST", "fields": ingredient},
            {"model": "catalog.recipe", "pk": "RCP-TEST", "fields": {"name": "Resep"}},
            *prices,
        ]
        self.path.write_text(json.dumps(records), encoding="utf-8")
        return self.run_tasks()

    def run_tasks(self):
        output = StringIO()
        arguments = [str(self.path), "--sync-generated-relations", "--if-changed"]
        with patch.object(Command, "tasks", (("import_catalog", arguments), *Command.tasks[1:])):
            call_command("startup_tasks", stdout=output, stderr=output)
        return output.getvalue()

    def test_same_fixture_is_imported_once(self):
        self.start(price("PRC-1", 100, "2026-12-30"))
        Ingredient.objects.update(name="Diubah admin")
        self.assertIn("impor dilewati", self.start(price("PRC-1", 100, "2026-12-30")))
        self.assertEqual(Ingredient.objects.get().name, "Diubah admin")

    def test_reverted_price_is_removed_and_user_data_kept(self):
        self.start(price("PRC-LAMA", 100, "2026-12-30"))
        user = get_user_model().objects.create_user("pemilik")
        RecipeFavorite.objects.create(user=user, recipe=Recipe.objects.get())
        self.start(price("PRC-SALAH", 900, "2027-01-04"))
        self.start(price("PRC-LAMA", 100, "2026-12-30"))
        self.assertEqual(IngredientPrice.objects.get().pk, "PRC-LAMA")
        self.assertTrue(RecipeFavorite.objects.filter(user=user, recipe_id="RCP-TEST").exists())

    def test_failed_import_is_logged_and_retried(self):
        self.start(price("PRC-1", 100, "2026-12-30"))
        before = CatalogImport.objects.get().fingerprint
        self.path.write_text("rusak", encoding="utf-8")
        output = self.run_tasks()
        self.assertIn("import_catalog GAGAL", output)
        self.assertIn("clearsessions selesai", output)
        self.assertEqual(CatalogImport.objects.get().fingerprint, before)
        self.assertEqual(IngredientPrice.objects.count(), 1)


class GunicornHookTests(SimpleTestCase):
    def test_start_up_tasks_run_in_a_separate_process_and_never_raise(self):
        when_ready = runpy.run_path(str(settings.BASE_DIR / "gunicorn.conf.py"))["when_ready"]
        server = Mock()
        with patch("subprocess.Popen") as popen:
            when_ready(server)
        self.assertEqual(popen.call_args.args[0][1:], ["manage.py", "startup_tasks"])
        with patch("subprocess.Popen", side_effect=OSError("memori habis")):
            when_ready(server)
        server.log.error.assert_called_once()
