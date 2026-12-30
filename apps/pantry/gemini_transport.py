"""Transport JSON ke Gemini API langsung, dengan model cadangan; kredensial tetap di server."""

import json
import os
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .ai_usage import GeminiResult

# Foto memakai VISION_MODEL dulu, teks memakai DEFAULT_MODEL dulu; yang lain jadi cadangan.
# Google mematikan gemini-3.1-flash-lite pada 7 Mei 2027; sesudahnya foto jatuh ke cadangan.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
VISION_MODEL = "gemini-3.1-flash-lite"
MODEL_PATTERN = re.compile(r"[a-zA-Z0-9._-]+")


class GeminiUnavailable(Exception):
    """Request AI opsional gagal menghasilkan objek JSON yang bisa dipakai."""


def gemini_ready():
    """True bila GEMINI_API_KEY terisi."""
    return bool(os.getenv("GEMINI_API_KEY", "").strip())


def models_for(parts=()):
    """Urutan model untuk parts ini: model utama lalu cadangan, tanpa duplikat."""
    models = [
        os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_MODEL,
        os.getenv("GEMINI_VISION_MODEL", "").strip() or VISION_MODEL,
    ]
    if any(isinstance(part, dict) and "inlineData" in part for part in parts):
        models.reverse()
    return list(dict.fromkeys(models))


def _worth_backup(exc):
    """False untuk penolakan yang akan terulang di model lain (key salah, request tidak valid)."""
    return not isinstance(exc, HTTPError) or exc.code in {404, 408, 429} or exc.code >= 500


def generate_json(parts, *, timeout, generation_config=None, backup=True):
    """Mengirim parts ke Gemini dan mem-parse jawabannya sebagai objek JSON.

    Tiap model dicoba sekali; timeout adalah batas total yang dibagi rata untuk model tersisa.
    backup=False hanya memakai model utama, untuk permintaan yang ditunggu pengguna.
    """
    if not gemini_ready():
        raise GeminiUnavailable("Gemini is not configured")
    models = models_for(parts)
    if not backup:
        models = models[:1]
    if not all(MODEL_PATTERN.fullmatch(model) for model in models):
        raise GeminiUnavailable("Invalid Gemini model")
    # shortcut: responseSchema sudah ditandai usang tetapi masih diterima; pindah ke responseFormat
    # bila Google mematikannya.
    config = {"responseMimeType": "application/json", "temperature": 0, **(generation_config or {})}
    body = json.dumps({"contents": [{"parts": parts}], "generationConfig": config}).encode("utf-8")
    deadline = time.monotonic() + timeout
    for index, model in enumerate(models):
        share = (deadline - time.monotonic()) / (len(models) - index)
        try:
            if share <= 0:
                raise TimeoutError
            return _ask(model, body, share)
        except (
            ValueError,
            RecursionError,
            KeyError,
            IndexError,
            TypeError,
            OSError,
            HTTPException,
        ) as exc:
            if model == models[-1] or not _worth_backup(exc):
                raise GeminiUnavailable("Gemini JSON request failed") from exc


def _ask(model, body, timeout):
    """Satu panggilan generateContent; respons dibatasi 256 KB dan bagian "thought" diabaikan."""
    request = Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": os.environ["GEMINI_API_KEY"].strip(),
        },
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(262145)
    if len(raw) > 262144:
        raise ValueError("Response too large")
    result = json.loads(raw)
    answer = "".join(
        part["text"]
        for part in result["candidates"][0]["content"]["parts"]
        if isinstance(part, dict) and isinstance(part.get("text"), str) and not part.get("thought")
    )
    payload = json.loads(answer)
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    return GeminiResult(payload, result.get("usageMetadata"))


if __name__ == "__main__":
    import sys

    try:
        data = json.loads(sys.stdin.buffer.read(15000000))
        result = generate_json(
            data["parts"],
            timeout=data["timeout"],
            generation_config=data.get("config"),
            backup=data.get("backup", True),
        )
        sys.stdout.write(
            json.dumps({"_pantry_transport_v": 1, "payload": result, "usage": result.usage})
        )
    except Exception:
        sys.exit(1)
