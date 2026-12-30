import io
import json
import os
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image

from apps.pantry.gemini_transport import generate_json
from apps.pantry.models import PantryItem, PantryLLMUsage
from apps.pantry.receipt_ocr import (
    clean_items,
    complete_photo_items,
    gemini_read_receipt,
    image_mime,
    shrink_for_ai,
)
from tests.pantry.test_helpers import authenticate


class ReceiptOCRFallbackTests(TestCase):
    def setUp(self):
        self.user = authenticate(self.client)

    @patch.dict(
        os.environ,
        {
            "GEMINI_API_KEY": "test-key",
        },
    )
    @patch("apps.pantry.receipt_ocr.generate_json", new=generate_json)
    @patch("apps.pantry.gemini_transport.urlopen")
    def test_gemini_receives_photo_and_returns_structured_rows(self, urlopen):
        response = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "items": [
                                            {"name": "Bayam", "quantity": "1", "unit": "ikat"}
                                        ],
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }
        urlopen.return_value.__enter__.return_value = io.BytesIO(json.dumps(response).encode())
        rows = gemini_read_receipt(b"\xff\xd8\xfftest", "image/jpeg")
        self.assertEqual(
            rows[0],
            {
                "raw": "Bayam",
                "name": "Bayam",
                "quantity": "1",
                "unit": "ikat",
                "ingredient_code": None,
                "method": "ai_foto_perlu_periksa",
            },
        )
        request = urlopen.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(body["contents"][0]["parts"][1]["inlineData"]["mimeType"], "image/jpeg")
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")

    def test_response_items_are_review_only_and_invalid_values_removed(self):
        items = clean_items(
            {
                "items": [
                    {"name": "  Bayam   Hijau ", "quantity": "2", "unit": "ikat"},
                    {"name": "Tempe", "quantity": "?", "unit": "pack"},
                    {"name": "Tahu", "quantity": "1", "unit": "unknown"},
                    {"name": "X", "quantity": "1", "unit": "buah"},
                ]
            }
        )
        self.assertEqual(
            items,
            [
                {
                    "raw": "Bayam Hijau",
                    "name": "Bayam Hijau",
                    "quantity": "2",
                    "unit": "ikat",
                    "ingredient_code": None,
                    "method": "ai_foto_perlu_periksa",
                },
                {
                    "raw": "Tempe",
                    "name": "Tempe",
                    "quantity": "",
                    "unit": "",
                    "ingredient_code": None,
                    "method": "ai_foto_perlu_periksa",
                },
                {
                    "raw": "Tahu",
                    "name": "Tahu",
                    "quantity": "1",
                    "unit": "",
                    "ingredient_code": None,
                    "method": "ai_foto_perlu_periksa",
                },
            ],
        )
        self.assertEqual(image_mime(b"\xff\xd8\xfftest"), "image/jpeg")
        self.assertIsNone(image_mime(b"not an image"))

    @patch("apps.pantry.recommendations.resolve_names", return_value=([], None))
    @patch("apps.pantry.ai_cache.remember_photo")
    @patch(
        "apps.pantry.receipt_ocr.catalog_snapshot",
        return_value={"names": {"ING-AIR": "Air Mineral"}, "version": "v1"},
    )
    def test_completion_keeps_tidy_ai_name_but_fills_raw_caps_name(self, *_):
        items = complete_photo_items(
            [
                {"raw": "LE MINERALE 600ML", "name": "Le Minerale", "ingredient_code": "ING-AIR"},
                {"raw": "AQUA 600", "name": "AQUA", "ingredient_code": "ING-AIR"},
            ],
            user=None,
        )
        self.assertEqual([item["name"] for item in items], ["Le Minerale", "Air Mineral"])

    def test_large_photo_is_shrunk_to_jpeg_but_small_photo_untouched(self):
        big = io.BytesIO()
        Image.effect_noise((3000, 2000), 80).convert("RGB").save(big, "PNG")
        shrunk, mime = shrink_for_ai(big.getvalue(), "image/png")
        self.assertEqual(mime, "image/jpeg")
        self.assertLess(len(shrunk), len(big.getvalue()))
        self.assertEqual(max(Image.open(io.BytesIO(shrunk)).size), 1800)
        small = io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(small, "PNG")
        self.assertEqual(shrink_for_ai(small.getvalue(), "image/png"), (small.getvalue(), "image/png"))
        self.assertEqual(shrink_for_ai(b"bukan gambar", "image/jpeg"), (b"bukan gambar", "image/jpeg"))

    def test_tidy_ai_names_survive_catalog_match_and_footer_rows_are_dropped(self):
        catalog = {"names": {"ING-AIR": "Air Mineral"}}
        items = clean_items(
            {
                "items": [
                    {"raw": "LE MINERALE 600ML", "name": "Le Minerale", "quantity": "2",
                     "unit": "botol", "code": "ING-AIR"},
                    {"raw": "AQUA 600", "name": "AQUA", "quantity": "1", "unit": "botol",
                     "code": "ING-AIR"},
                    {"raw": "LAYANAN KONSUMEN SMS 0811", "name": "Layanan Pelanggan",
                     "quantity": "1", "unit": "buah", "code": None},
                    {"raw": "TUNAI", "name": "Uang", "quantity": "1", "unit": "buah", "code": None},
                ]
            },
            catalog,
        )
        self.assertEqual(
            [(item["name"], item["ingredient_code"]) for item in items],
            [("Le Minerale", "ING-AIR"), ("Air Mineral", "ING-AIR")],
        )

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch(
        "apps.pantry.views.gemini_read_receipt",
        return_value=[{"name": "Bayam", "quantity": "1", "unit": "ikat"}],
    )
    def test_image_fallback_returns_draft_without_saving(self, gemini):
        upload = SimpleUploadedFile("receipt.jpg", b"\xff\xd8\xfftest", content_type="image/jpeg")
        response = self.client.post(reverse("pantry:ocr_fallback"), {"image": upload})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["name"], "Bayam")
        gemini.assert_called_once_with(b"\xff\xd8\xfftest", "image/jpeg")
        self.assertEqual(PantryItem.objects.count(), 0)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("apps.pantry.views.gemini_read_receipt", return_value=[])
    def test_pixel_bomb_is_refused_before_decoding_but_phone_photo_passes(self, gemini):
        def photo(size, kind, **options):
            data = io.BytesIO()
            Image.new("L", size, 255).save(data, kind, **options)
            return data.getvalue()

        def scan(data):
            upload = SimpleUploadedFile("struk", data)
            return self.client.post(reverse("pantry:ocr_fallback"), {"image": upload})

        for data in (
            photo((9000, 9000), "PNG"),
            photo((9000, 9000), "JPEG"),
            photo((8000, 6000), "JPEG", progressive=True),
        ):
            self.assertLess(len(data), 2_000_000)
            response = scan(data)
            self.assertEqual(response.status_code, 400)
            self.assertIn("Resolusi foto terlalu besar", response.json()["error"])
        gemini.assert_not_called()
        self.assertFalse(PantryLLMUsage.objects.exists())
        for data in (photo((8160, 6144), "JPEG"), photo((4000, 3000), "PNG")):
            self.assertEqual(scan(data).status_code, 200)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("apps.pantry.views.gemini_read_receipt")
    def test_invalid_image_never_calls_gemini(self, gemini):
        upload = SimpleUploadedFile("fake.jpg", b"not an image", content_type="image/jpeg")
        response = self.client.post(reverse("pantry:ocr_fallback"), {"image": upload})
        self.assertEqual(response.status_code, 400)
        gemini.assert_not_called()

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("apps.pantry.views.gemini_read_receipt", return_value=[])
    def test_daily_limit_blocks_extra_image_requests(self, gemini):
        for _ in range(10):
            upload = SimpleUploadedFile(
                "receipt.jpg", b"\xff\xd8\xfftest", content_type="image/jpeg"
            )
            self.assertEqual(
                self.client.post(reverse("pantry:ocr_fallback"), {"image": upload}).status_code, 200
            )
        upload = SimpleUploadedFile("receipt.jpg", b"\xff\xd8\xfftest", content_type="image/jpeg")
        self.assertEqual(
            self.client.post(reverse("pantry:ocr_fallback"), {"image": upload}).status_code, 429
        )
        self.assertEqual(gemini.call_count, 10)
        device = Client()
        device.force_login(self.user)
        upload = SimpleUploadedFile("receipt.jpg", b"\xff\xd8\xfftest", content_type="image/jpeg")
        self.assertEqual(
            device.post(reverse("pantry:ocr_fallback"), {"image": upload}).status_code, 429
        )
        self.assertEqual(gemini.call_count, 10)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("apps.pantry.views.gemini_read_receipt", return_value=[])
    def test_receipt_never_uses_temporary_disk_upload_even_when_threshold_is_tiny(self, gemini):
        from django.core.files.uploadedfile import InMemoryUploadedFile

        with self.settings(FILE_UPLOAD_MAX_MEMORY_SIZE=1):
            upload = SimpleUploadedFile(
                "receipt.jpg", b"\xff\xd8\xfftest", content_type="image/jpeg"
            )
            response = self.client.post(reverse("pantry:ocr_fallback"), {"image": upload})
        self.assertEqual(response.status_code, 200)
        received = response.wsgi_request.FILES["image"]
        self.assertIsInstance(received, InMemoryUploadedFile)
        self.assertTrue(received.closed)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("apps.pantry.views.gemini_read_receipt")
    def test_oversized_upload_is_rejected_before_ai(self, gemini):
        from apps.pantry.receipt_ocr import MAX_IMAGE_BYTES

        for size in (MAX_IMAGE_BYTES + 1, MAX_IMAGE_BYTES + 1024 * 1024 + 1):
            upload = SimpleUploadedFile(
                "receipt.jpg", b"\xff\xd8\xff" + b"x" * size, content_type="image/jpeg"
            )
            self.assertEqual(
                self.client.post(reverse("pantry:ocr_fallback"), {"image": upload}).status_code, 413
            )
        gemini.assert_not_called()

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("apps.pantry.views.gemini_read_receipt")
    def test_oversized_second_file_cannot_trigger_ai_for_first_file(self, gemini):
        from apps.pantry.receipt_ocr import MAX_IMAGE_BYTES

        first = SimpleUploadedFile("receipt.jpg", b"\xff\xd8\xfftest", content_type="image/jpeg")
        extra = SimpleUploadedFile(
            "extra.jpg", b"\xff\xd8\xff" + b"x" * MAX_IMAGE_BYTES, content_type="image/jpeg"
        )
        self.assertEqual(
            self.client.post(
                reverse("pantry:ocr_fallback"), {"image": first, "extra": extra}
            ).status_code,
            413,
        )
        gemini.assert_not_called()

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    def test_fallback_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        client.get(reverse("pantry:show_pantry"))
        upload = SimpleUploadedFile("receipt.jpg", b"\xff\xd8\xfftest", content_type="image/jpeg")
        self.assertEqual(
            client.post(reverse("pantry:ocr_fallback"), {"image": upload}).status_code, 403
        )
