"""Transport JSON AI bersama (Gemini langsung atau GATER); kredensial tetap di server."""

import base64
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .ai_usage import GeminiResult

DEFAULT_MODEL = "gemini-3.5-flash-lite"
GATER_DEFAULT_MODEL = "gemini-3.8-flash"
GATER_DEFAULT_BASE_URL = "https://api.gater.ai.id/v1"
# Waktu respons GATER naik-turun karena antrean (2 koneksi/key, antre di atas 40 RPM): foto bisa
# 5–60 dtk. Batas bawah ini tetap di bawah timeout gunicorn (120 dtk, lihat Procfile).
GATER_MIN_TIMEOUT = {"photo": 90, "text": 20}
MODEL_PATTERN = re.compile(r"[a-zA-Z0-9._-]+")


class GeminiUnavailable(Exception):
    """Request AI opsional gagal menghasilkan objek JSON yang bisa dipakai."""


def provider():
    """Nama provider AI aktif dari PANTRY_LLM_PROVIDER ("gemini", "gater", atau kosong)."""
    return os.getenv("PANTRY_LLM_PROVIDER", "").strip().lower()


def gemini_ready():
    """True bila provider "gemini" punya GEMINI_API_KEY, atau provider "gater" punya GATER_API_KEY."""
    key = {"gemini": "GEMINI_API_KEY", "gater": "GATER_API_KEY"}.get(provider())
    return bool(key and os.getenv(key, "").strip())


def has_image(parts):
    """True bila parts berisi foto (inlineData), dipakai untuk memilih model dan batas waktu."""
    return any(isinstance(part, dict) and "inlineData" in part for part in parts)


def provider_timeout(timeout, parts):
    """Batas waktu efektif: GATER diberi waktu minimum lebih panjang, Gemini langsung apa adanya."""
    if provider() != "gater":
        return timeout
    return max(timeout, GATER_MIN_TIMEOUT["photo" if has_image(parts) else "text"])


def active_model(parts=()):
    """Model untuk parts ini: tugas teks di GATER boleh memakai PANTRY_LLM_TEXT_MODEL terpisah."""
    default = GATER_DEFAULT_MODEL if provider() == "gater" else DEFAULT_MODEL
    model = os.getenv("PANTRY_LLM_MODEL", "").strip() or default
    if provider() == "gater" and not has_image(parts):
        model = os.getenv("PANTRY_LLM_TEXT_MODEL", "").strip() or model
    return model


def generate_json(parts, *, timeout, generation_config=None):
    """Mengirim parts ke provider aktif dan mem-parse jawabannya sebagai objek JSON.

    Respons dibatasi 256 KB; bagian "thought" diabaikan; error apa pun jadi GeminiUnavailable.
    """
    if not gemini_ready():
        raise GeminiUnavailable("Gemini is not configured")
    model = active_model(parts)
    if not MODEL_PATTERN.fullmatch(model):
        raise GeminiUnavailable("Invalid Gemini model")
    if provider() == "gater":
        return _gater_json(parts, model, timeout, generation_config or {})
    config = {"responseMimeType": "application/json", "temperature": 0}
    if model in {"gemini-2.5-flash", "gemini-2.5-flash-lite"}:
        config["thinkingConfig"] = {"thinkingBudget": 0}
    config.update(generation_config or {})
    body = json.dumps(
        {
            "contents": [{"parts": parts}],
            "generationConfig": config,
        }
    ).encode("utf-8")
    request = Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": os.environ["GEMINI_API_KEY"].strip(),
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(262145)
            if len(raw) > 262144:
                raise ValueError("Response too large")
            result = json.loads(raw)
        answer_parts = result["candidates"][0]["content"]["parts"]
        answer = "".join(
            part["text"]
            for part in answer_parts
            if isinstance(part, dict)
            and isinstance(part.get("text"), str)
            and not part.get("thought")
        )
        payload = json.loads(answer)
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        return GeminiResult(payload, result.get("usageMetadata"))
    except (
        HTTPError,
        URLError,
        TimeoutError,
        ValueError,
        RecursionError,
        KeyError,
        IndexError,
        TypeError,
        OSError,
    ) as exc:
        raise GeminiUnavailable("Gemini JSON request failed") from exc


USAGE_MAP = {
    "prompt_tokens": "promptTokenCount",
    "completion_tokens": "candidatesTokenCount",
    "total_tokens": "totalTokenCount",
}


def _gater_usage(usage):
    """Memetakan usage gaya OpenAI dari GATER ke nama field token Gemini yang dicatat telemetri."""
    if not isinstance(usage, dict):
        return {}
    mapped = {USAGE_MAP[key]: value for key, value in usage.items() if key in USAGE_MAP}
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict) and "reasoning_tokens" in details:
        mapped["thoughtsTokenCount"] = details["reasoning_tokens"]
    cached = usage.get("prompt_tokens_details")
    if isinstance(cached, dict) and "cached_tokens" in cached:
        mapped["cachedContentTokenCount"] = cached["cached_tokens"]
    return mapped


def _gater_content(parts, schema):
    """Mengubah parts Gemini (text/inlineData) menjadi content chat OpenAI; schema ditempel ke prompt."""
    content = []
    for part in parts:
        if not isinstance(part, dict):
            raise ValueError("Invalid part")
        if isinstance(part.get("text"), str):
            content.append({"type": "text", "text": part["text"]})
        elif isinstance(part.get("inlineData"), dict):
            data = part["inlineData"]
            mime, encoded = data.get("mimeType"), data.get("data")
            if not isinstance(mime, str) or not isinstance(encoded, str):
                raise ValueError("Invalid inline data")
            base64.b64decode(encoded, validate=True)
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}
            )
    # GATER belum konsisten mendukung json_schema; schema dikirim sebagai instruksi + json_object.
    instruction = "Balas HANYA dengan satu objek JSON valid, tanpa teks lain."
    if schema:
        instruction += " Ikuti schema ini: " + json.dumps(schema, ensure_ascii=False)
    content.append({"type": "text", "text": instruction})
    return content


def _gater_json(parts, model, timeout, config):
    """Memanggil chat/completions GATER (format OpenAI) dan mengembalikan GeminiResult."""
    base_url = os.getenv("GATER_BASE_URL", "").strip() or GATER_DEFAULT_BASE_URL
    if not base_url.startswith("https://"):
        raise GeminiUnavailable("Invalid GATER base URL")
    try:
        body = {
            "model": model,
            "messages": [
                {"role": "user", "content": _gater_content(parts, config.get("responseSchema"))}
            ],
            "temperature": config.get("temperature", 0),
            "response_format": {"type": "json_object"},
            # Tanpa tahap "berpikir": saat antrean sepi struk terbaca ±5 dtk (vs 10–45 dtk), hasil sama.
            "reasoning_effort": "none",
            "stream": False,
        }
        if isinstance(config.get("maxOutputTokens"), int):
            body["max_tokens"] = config["maxOutputTokens"]
        request = Request(
            base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + os.environ["GATER_API_KEY"].strip(),
                "Content-Type": "application/json",
                # Cloudflare GATER menolak User-Agent bawaan Python-urllib (403 error 1010).
                "User-Agent": os.getenv("MAP_USER_AGENT", "").strip() or "TAKARKUY/1.0",
            },
            method="POST",
        )
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(262145)
            if len(raw) > 262144:
                raise ValueError("Response too large")
        result, _ = json.JSONDecoder().raw_decode(raw.decode("utf-8").strip())
        answer = result["choices"][0]["message"]["content"]
        if not isinstance(answer, str):
            raise ValueError("Empty answer")
        answer = re.sub(r"^```(?:json)?\s*|\s*```$", "", answer.strip())
        payload = json.loads(answer)
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        return GeminiResult(payload, _gater_usage(result.get("usage")))
    except (
        HTTPError,
        URLError,
        TimeoutError,
        ValueError,
        RecursionError,
        KeyError,
        IndexError,
        TypeError,
        OSError,
    ) as exc:
        raise GeminiUnavailable("GATER JSON request failed") from exc


if __name__ == "__main__":
    import sys

    try:
        data = json.loads(sys.stdin.buffer.read(15000000))
        result = generate_json(
            data["parts"], timeout=data["timeout"], generation_config=data.get("config")
        )
        sys.stdout.write(
            json.dumps({"_pantry_transport_v": 1, "payload": result, "usage": result.usage})
        )
    except Exception:
        sys.exit(1)
