"""Provider failures must leave OCR drafts and manual entry usable."""

import io
import json
import os
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from django.test import SimpleTestCase

from apps.pantry.gemini_transport import (
    DEFAULT_MODEL,
    VISION_MODEL,
    GeminiUnavailable,
    gemini_ready,
    generate_json,
)
from apps.pantry.recommendations import _gemini_choices


@patch.dict(
    os.environ,
    {
        "GEMINI_API_KEY": "test-key",
        "GEMINI_MODEL": "",
        "GEMINI_VISION_MODEL": "",
    },
)
@patch("apps.pantry.recommendations.generate_json", new=generate_json)
class GeminiTransportTests(SimpleTestCase):
    @patch("apps.pantry.gemini_transport.urlopen")
    def test_empty_model_uses_shared_default_and_header_key(self, urlopen):
        response = {"candidates": [{"content": {"parts": [{"text": '{"0": null}'}]}}]}
        urlopen.return_value.__enter__.return_value = io.BytesIO(json.dumps(response).encode())
        self.assertEqual(_gemini_choices([]), {})
        request = urlopen.call_args.args[0]
        self.assertIn(f"/{DEFAULT_MODEL}:generateContent", request.full_url)
        self.assertNotIn("test-key", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "test-key")

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_malformed_envelopes_fail_without_uncaught_type_errors(self, urlopen):
        for response in (
            None,
            [],
            {},
            {"candidates": None},
            {"candidates": [None]},
            {"candidates": [{"content": {"parts": None}}]},
        ):
            with self.subTest(response=response):
                urlopen.return_value.__enter__.return_value = io.BytesIO(
                    json.dumps(response).encode()
                )
                with self.assertRaises(GeminiUnavailable):
                    generate_json([{"text": "Test"}], timeout=5)

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_text_parts_are_combined_without_thinking_content(self, urlopen):
        response = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "Not JSON", "thought": True},
                            {"text": '{"items":'},
                            {"text": "[]}"},
                        ]
                    }
                }
            ]
        }
        urlopen.return_value.__enter__.return_value = io.BytesIO(json.dumps(response).encode())
        self.assertEqual(generate_json([{"text": "Test"}], timeout=5), {"items": []})

    @patch(
        "apps.pantry.gemini_transport.urlopen", side_effect=URLError("private provider response")
    )
    def test_provider_failure_returns_no_suggestions(self, urlopen):
        self.assertEqual(_gemini_choices([]), {})
        with self.assertRaises(GeminiUnavailable) as caught:
            generate_json([{"text": "Test"}], timeout=5)
        self.assertNotIn("private provider response", str(caught.exception))

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_invalid_model_does_not_send_request(self, urlopen):
        with patch.dict(os.environ, {"GEMINI_MODEL": "../../invalid"}):
            with self.assertRaises(GeminiUnavailable):
                generate_json([{"text": "Test"}], timeout=5)
        urlopen.assert_not_called()

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_deep_envelope_or_answer_becomes_provider_error(self, urlopen):
        nested = "[" * 1200 + "0" + "]" * 1200
        envelope = json.dumps({"candidates": [{"content": {"parts": [{"text": nested}]}}]})
        for raw in (nested, envelope):
            urlopen.return_value.__enter__.return_value = io.BytesIO(raw.encode())
            with self.assertRaises(GeminiUnavailable):
                generate_json([], timeout=1)


def _answer(text, usage=None):
    """Membuat respons generateContent palsu yang bisa dipakai sebagai context manager."""
    body = {"candidates": [{"content": {"parts": [{"text": text}]}}], "usageMetadata": usage}
    return io.BytesIO(json.dumps(body).encode())


def _http_error(code):
    return HTTPError("https://example.test", code, "private provider response", {}, io.BytesIO())


@patch.dict(
    os.environ,
    {
        "GEMINI_API_KEY": "test-key",
        "GEMINI_MODEL": "",
        "GEMINI_VISION_MODEL": "",
        # Sisa pengaturan GATER di PWS tidak boleh memengaruhi apa pun.
        "PANTRY_LLM_PROVIDER": "gater",
        "PANTRY_LLM_MODEL": "gemini-3.8-flash",
    },
)
@patch("apps.pantry.gemini_transport.urlopen")
class BackupModelTests(SimpleTestCase):
    """Model cadangan dipakai hanya bila kegagalan model utama mungkin tidak terulang."""

    PHOTO = [
        {"text": "Baca struk."},
        {"inlineData": {"mimeType": "image/png", "data": "aGFsbw=="}},
    ]

    def models(self, urlopen):
        return [
            call.args[0].full_url.split("/models/")[1].split(":")[0]
            for call in urlopen.call_args_list
        ]

    def test_photo_and_text_start_with_their_own_model(self, urlopen):
        for parts, model in ((self.PHOTO, VISION_MODEL), ([{"text": "x"}], DEFAULT_MODEL)):
            urlopen.reset_mock()
            urlopen.side_effect = [_answer('{"items": []}', {"totalTokenCount": 15})]
            result = generate_json(parts, timeout=90)
            self.assertEqual((result, result.usage), ({"items": []}, {"totalTokenCount": 15}))
            self.assertEqual(self.models(urlopen), [model])

    def test_backup_can_be_skipped_when_a_user_is_waiting(self, urlopen):
        urlopen.side_effect = _http_error(503)
        with self.assertRaises(GeminiUnavailable):
            generate_json([{"text": "x"}], timeout=4, backup=False)
        self.assertEqual(self.models(urlopen), [DEFAULT_MODEL])
        self.assertAlmostEqual(urlopen.call_args.kwargs["timeout"], 4, places=1)

    def test_temporary_failures_and_bad_answers_use_backup_once(self, urlopen):
        failures = [_http_error(code) for code in (404, 429, 500, 503)]
        failures += [TimeoutError(), URLError("down"), _answer("bukan json"), _answer("[1]")]
        for failure in failures:
            with self.subTest(failure=failure):
                urlopen.reset_mock()
                urlopen.side_effect = [failure, _answer('{"items": []}')]
                self.assertEqual(generate_json(self.PHOTO, timeout=90), {"items": []})
                self.assertEqual(self.models(urlopen), [VISION_MODEL, DEFAULT_MODEL])

    def test_rejected_key_or_request_does_not_try_backup(self, urlopen):
        for code in (400, 401, 403):
            with self.subTest(code=code):
                urlopen.reset_mock()
                urlopen.side_effect = [_http_error(code)]
                with self.assertRaises(GeminiUnavailable) as caught:
                    generate_json(self.PHOTO, timeout=90)
                self.assertNotIn("private", str(caught.exception))
                self.assertEqual(urlopen.call_count, 1)

    def test_both_models_share_one_time_budget(self, urlopen):
        urlopen.side_effect = [_http_error(503), _http_error(503)]
        with patch("apps.pantry.gemini_transport.time.monotonic", side_effect=[0, 0, 45]):
            with self.assertRaises(GeminiUnavailable):
                generate_json(self.PHOTO, timeout=90)
        self.assertEqual([call.kwargs["timeout"] for call in urlopen.call_args_list], [45, 45])

    def test_same_model_for_both_roles_is_called_once(self, urlopen):
        urlopen.side_effect = [_http_error(503)]
        with patch.dict(os.environ, {"GEMINI_VISION_MODEL": DEFAULT_MODEL}):
            with self.assertRaises(GeminiUnavailable):
                generate_json(self.PHOTO, timeout=90)
        self.assertEqual(urlopen.call_count, 1)

    def test_missing_key_never_sends_request(self, urlopen):
        with patch.dict(os.environ, {"GEMINI_API_KEY": " "}):
            self.assertFalse(gemini_ready())
            with self.assertRaises(GeminiUnavailable):
                generate_json(self.PHOTO, timeout=90)
        urlopen.assert_not_called()
