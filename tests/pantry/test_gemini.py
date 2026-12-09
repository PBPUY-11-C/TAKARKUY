"""Provider failures must leave OCR drafts and manual entry usable."""

import io
import json
import os
from unittest.mock import patch
from urllib.error import URLError

from django.test import SimpleTestCase

from apps.pantry.gemini_transport import (
    DEFAULT_MODEL,
    GeminiUnavailable,
    gemini_ready,
    generate_json,
    provider_timeout,
)
from apps.pantry.recommendations import _gemini_choices


@patch.dict(
    os.environ,
    {
        "PANTRY_LLM_PROVIDER": "gemini",
        "GEMINI_API_KEY": "test-key",
        "PANTRY_LLM_MODEL": "",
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
        with patch.dict(os.environ, {"PANTRY_LLM_MODEL": "../../invalid"}):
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


def _gater_response(content, usage=None):
    """Membuat body respons chat/completions GATER palsu."""
    body = {"choices": [{"message": {"content": content}}], "usage": usage or {}}
    return io.BytesIO(json.dumps(body).encode())


@patch.dict(
    os.environ,
    {
        "PANTRY_LLM_PROVIDER": "gater",
        "GATER_API_KEY": "sk-test",
        "GATER_BASE_URL": "",
        "PANTRY_LLM_MODEL": "gemini-3.8-flash",
        "PANTRY_LLM_TEXT_MODEL": "deepseek-v4-flash",
        "MAP_USER_AGENT": "",
    },
)
class GaterTransportTests(SimpleTestCase):
    """Transport GATER (format OpenAI) harus setara dengan Gemini langsung bagi pemanggil."""

    PHOTO = [
        {"text": "Baca struk."},
        {"inlineData": {"mimeType": "image/png", "data": "aGFsbw=="}},
    ]

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_photo_uses_vision_model_data_url_schema_and_custom_agent(self, urlopen):
        urlopen.return_value.__enter__.return_value = _gater_response(
            '```json\n{"items": []}\n```',
            {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "completion_tokens_details": {"reasoning_tokens": 3},
            },
        )
        result = generate_json(
            self.PHOTO, timeout=25, generation_config={"responseSchema": {"type": "OBJECT"}}
        )
        self.assertEqual(result, {"items": []})
        self.assertEqual(
            result.usage,
            {
                "promptTokenCount": 10,
                "candidatesTokenCount": 5,
                "totalTokenCount": 15,
                "thoughtsTokenCount": 3,
            },
        )
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.gater.ai.id/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer sk-test")
        self.assertEqual(request.get_header("User-agent"), "TAKARKUY/1.0")
        body = json.loads(request.data)
        self.assertEqual(body["model"], "gemini-3.8-flash")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        content = body["messages"][0]["content"]
        self.assertEqual(content[1]["image_url"]["url"], "data:image/png;base64,aGFsbw==")
        self.assertIn('"OBJECT"', content[-1]["text"])

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_text_task_uses_separate_text_model(self, urlopen):
        urlopen.return_value.__enter__.return_value = _gater_response('{"days": 5}')
        self.assertEqual(generate_json([{"text": "Masa simpan?"}], timeout=8), {"days": 5})
        self.assertEqual(json.loads(urlopen.call_args.args[0].data)["model"], "deepseek-v4-flash")

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_bad_answers_and_network_errors_become_provider_errors(self, urlopen):
        for content in ("bukan json", "[1, 2]", None):
            urlopen.return_value.__enter__.return_value = _gater_response(content)
            with self.assertRaises(GeminiUnavailable):
                generate_json([{"text": "x"}], timeout=8)
        urlopen.side_effect = URLError("down")
        with self.assertRaises(GeminiUnavailable):
            generate_json([{"text": "x"}], timeout=8)

    @patch("apps.pantry.gemini_transport.urlopen")
    def test_http_base_url_and_missing_key_never_send_request(self, urlopen):
        with patch.dict(os.environ, {"GATER_BASE_URL": "http://api.gater.ai.id/v1"}):
            with self.assertRaises(GeminiUnavailable):
                generate_json([{"text": "x"}], timeout=8)
        with patch.dict(os.environ, {"GATER_API_KEY": ""}):
            self.assertFalse(gemini_ready())
            with self.assertRaises(GeminiUnavailable):
                generate_json([{"text": "x"}], timeout=8)
        urlopen.assert_not_called()

    def test_timeouts_are_raised_only_for_gater(self):
        self.assertEqual(provider_timeout(25, self.PHOTO), 55)
        self.assertEqual(provider_timeout(5, [{"text": "x"}]), 20)
        with patch.dict(os.environ, {"PANTRY_LLM_PROVIDER": "gemini"}):
            self.assertEqual(provider_timeout(5, [{"text": "x"}]), 5)
