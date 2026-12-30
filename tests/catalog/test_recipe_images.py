"""Foto kurasi memakai thumbnail lokal bila ada; atribusi tidak berubah."""

import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.catalog import recipe_images

WIKI = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Soto_ayam.JPG"
WIKI_MISSING = "https://upload.wikimedia.org/wikipedia/commons/c/cd/Belum.jpg"
WORDPRESS = "https://pd.w.org/2026/11/abc-576x1024.jpg"
WORDPRESS_MISSING = "https://pd.w.org/2026/11/belum-576x1024.jpg"


class LocalRecipePhotoTests(SimpleTestCase):
    def test_photo_uses_local_thumbnail_only_when_file_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            mapping = Path(tmp) / "mapping.csv"
            mapping.write_text(
                "recipe_code,image_url,source_url,creator,license_name,license_url,file_title\n"
                f"R1,{WIKI},https://commons.wikimedia.org/wiki/File:Soto_ayam.JPG,Ana,CC BY 4.0,u,t\n"
                f"R2,{WIKI_MISSING},s,Budi,CC0,u,t\n"
                f"R3,{WORDPRESS},s,Cici,CC0,u,t\n"
                f"R4,{WORDPRESS_MISSING},s,Dodi,CC0,u,t\n",
                encoding="utf-8",
            )
            photos = Path(tmp) / "photos"
            photos.mkdir()
            for url in (WIKI, WORDPRESS):
                (photos / recipe_images.local_photo_name(url)).write_bytes(b"jpg")
            with (
                patch.object(recipe_images, "MAPPING_PATH", mapping),
                patch.object(recipe_images, "LOCAL_PHOTO_DIR", photos),
            ):
                recipe_images._read_recipe_image_index.cache_clear()
                index = recipe_images.recipe_image_index()
            recipe_images._read_recipe_image_index.cache_clear()
        self.assertEqual(
            index["R1"]["image_url"],
            "/static/catalog/recipe_photos/" + recipe_images.local_photo_name(WIKI),
        )
        self.assertTrue(index["R1"]["image_url"].endswith("-Soto_ayam.jpg"))
        self.assertEqual(index["R1"]["creator"], "Ana")
        self.assertEqual(index["R1"]["source_url"], "https://commons.wikimedia.org/wiki/File:Soto_ayam.JPG")
        self.assertEqual(index["R2"]["image_url"], WIKI_MISSING)
        self.assertEqual(
            index["R3"]["image_url"],
            "/static/catalog/recipe_photos/" + recipe_images.local_photo_name(WORDPRESS),
        )
        self.assertEqual(index["R3"]["creator"], "Cici")
        self.assertEqual(index["R4"]["image_url"], WORDPRESS_MISSING)

    def test_local_name_keeps_safe_original_stem(self):
        name = recipe_images.local_photo_name(
            "https://upload.wikimedia.org/wikipedia/commons/1/1a/Pepes_ikan_%28pais%29.JPG"
        )
        self.assertRegex(name, r"^[0-9a-f]{10}-Pepes_ikan_pais\.jpg$")
