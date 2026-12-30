"""Pembaruan katalog terkendali dari fixture dengan primary key yang stabil."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from apps.catalog.aggregation import rebuild_allergens, suspend_aggregation
from apps.catalog.models import CatalogImport


class Command(BaseCommand):
    """Command import_catalog: upsert baris katalog dari fixture JSON lalu rebuild alergen."""

    help = "Update catalog rows from a fixture and optionally deactivate missing recipes."

    def add_arguments(self, parser):
        """Argumen: path fixture, nonaktifkan resep yang hilang, dan sinkron relasi hasil generate."""
        parser.add_argument("fixture", type=Path)
        parser.add_argument("--deactivate-missing-recipes", action="store_true")
        parser.add_argument(
            "--sync-generated-relations",
            action="store_true",
            help="Remove prices that left the fixture and obsolete generated ingredient/tag links "
            "on imported catalog recipes; preserve user-source rows.",
        )
        parser.add_argument(
            "--if-changed",
            action="store_true",
            help="Skip when this exact fixture was the last one imported with "
            "--sync-generated-relations.",
        )

    @transaction.atomic
    @suspend_aggregation()
    def handle(self, *args, **options):
        """Validasi fixture lalu upsert dalam satu transaksi; panduan resep yang teksnya berubah ditahan
        untuk ditinjau ulang, dan alergen di-rebuild sekali di akhir (signal ditangguhkan)."""
        path = options["fixture"]
        if not path.is_file():
            raise CommandError(f"Fixture tidak ditemukan: {path}")
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise CommandError(f"Fixture tidak dapat dibaca: {exc}") from exc
        fingerprint = hashlib.sha256(content).hexdigest()
        # Baris ini dikunci sampai transaksi selesai, jadi impor kedua menunggu lalu melihat hasilnya.
        CatalogImport.objects.get_or_create(pk=1)
        last_import = CatalogImport.objects.select_for_update().get(pk=1)
        if options["if_changed"] and last_import.fingerprint == fingerprint:
            self.stdout.write("Katalog sudah sesuai fixture; impor dilewati.")
            return
        try:
            records = json.loads(content)
        except ValueError as exc:
            raise CommandError(f"Fixture tidak dapat dibaca: {exc}") from exc
        if not isinstance(records, list):
            raise CommandError("Fixture harus berupa daftar JSON.")
        allowed = {
            "catalog.ingredient",
            "catalog.ingredientprice",
            "catalog.ingredientshelflife",
            "catalog.recipe",
            "catalog.recipeingredient",
            "catalog.recipetag",
            "catalog.ingredientalias",
            "catalog.unitconversion",
        }
        unique = {}
        for item in records:
            if (
                not isinstance(item, dict)
                or item.get("model") not in allowed
                or not item.get("pk")
                or not isinstance(item.get("fields"), dict)
            ):
                raise CommandError(
                    "Record fixture harus memiliki model katalog, pk, dan fields yang valid."
                )
            key = (item["model"], str(item["pk"]))
            if key in unique and unique[key] != item:
                raise CommandError(f"ID duplikat dengan data berbeda: {key[0]} / {key[1]}")
            unique.setdefault(key, item)
        records = list(unique.values())
        for item in records:
            model = apps.get_model(item["model"])
            for name, value in item["fields"].items():
                try:
                    field = model._meta.get_field(name)
                except FieldDoesNotExist as exc:
                    raise CommandError(f"Field tidak dikenal: {item['model']}.{name}") from exc
                if isinstance(value, str) and field.max_length and len(value) > field.max_length:
                    raise CommandError(
                        f"Field terlalu panjang: {item['model']} / {item['pk']} / "
                        f"{name} (maksimal {field.max_length} karakter)."
                    )
        seen_recipes, promoted_recipes = set(), set()
        current_recipes = apps.get_model("catalog.recipe").objects.in_bulk()
        # Satu upsert hanya bisa menulis kolom yang sama, jadi baris dikelompokkan per kolom.
        batches = defaultdict(list)
        for item in records:
            label = item["model"]
            values = item["fields"].copy()
            if label == "catalog.recipe":
                current = current_recipes.get(item["pk"])
                if current is None:
                    values.setdefault(
                        "instruction_status",
                        "source_ok"
                        if (
                            values.get("instructions")
                            and not str(item["pk"]).startswith("RCP-MDL-")
                        )
                        else "withheld",
                    )
                elif "instruction_status" not in values:
                    if current.instruction_status == "authored_reviewed":
                        values.pop("instructions", None)
                    elif (
                        current.instruction_status != "withheld"
                        and "instructions" in values
                        and current.instructions != values["instructions"]
                    ):
                        values.update(
                            instruction_status="withheld",
                            instruction_reviewed_on=None,
                            instruction_review_note="Teks sumber berubah; perlu ditinjau ulang.",
                        )
                values.pop("allergen_reviewed", None)
            for key in ("ingredient", "recipe"):
                if key in values:
                    values[key + "_id"] = values.pop(key)
            batches[label, tuple(sorted(values))].append((item["pk"], values))
            if label == "catalog.recipe":
                seen_recipes.add(item["pk"])
                if item["fields"].get("is_plannable") is True:
                    promoted_recipes.add(item["pk"])
        for (label, columns), rows in batches.items():
            model = apps.get_model(label)
            # Tanpa kolom yang ditulis (misal panduan tim dipertahankan), baris lama dibiarkan.
            on_conflict = (
                {"update_conflicts": True, "unique_fields": ["pk"], "update_fields": columns}
                if columns
                else {"ignore_conflicts": True}
            )
            model.objects.bulk_create(
                [model(pk=pk, **values) for pk, values in rows], batch_size=500, **on_conflict
            )
        tag_model = apps.get_model("catalog.recipetag")
        generated = (
            Q(source__startswith="TAKARKUY")
            | Q(source__startswith="TheMealDB API")
            | Q(source__startswith="Kaggle")
            | Q(source__startswith="Mendeley Data")
        )
        discovery_tags = tag_model.objects.filter(
            generated | Q(source=""),
            recipe_id__in=promoted_recipes,
        )
        discovery_tags.filter(tag="kandidat_belum_dikurasi").delete()
        discovery_tags.filter(tag__startswith="slot_saran_").delete()
        if options["sync_generated_relations"]:
            for label in ("catalog.recipeingredient", "catalog.recipetag"):
                desired = {item["pk"] for item in records if item["model"] == label}
                apps.get_model(label).objects.filter(generated, recipe_id__in=seen_recipes).exclude(
                    pk__in=desired
                ).delete()
            # Tabel harga hanya diisi dari fixture. Baris lama dibuang supaya harga yang ditarik
            # kembali (revert) tidak tetap dipakai planner karena tanggalnya lebih baru.
            prices = [item["pk"] for item in records if item["model"] == "catalog.ingredientprice"]
            if prices:
                apps.get_model("catalog.ingredientprice").objects.exclude(pk__in=prices).delete()
        last_import.fingerprint = fingerprint if options["sync_generated_relations"] else ""
        last_import.save()
        if options["deactivate_missing_recipes"]:
            apps.get_model("catalog.recipe").objects.exclude(pk__in=seen_recipes).update(
                is_active=False
            )
        rebuild_allergens()
        self.stdout.write(self.style.SUCCESS(f"{len(records)} baris fixture diproses."))
