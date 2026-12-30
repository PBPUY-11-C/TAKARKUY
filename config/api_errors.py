"""Bentuk error seragam untuk seluruh API: {"error": pesan, "code": kode}, plus "fields" untuk
validasi. Aplikasi Flutter cukup membaca satu bentuk ini dari modul mana pun."""

import json

from django.http import JsonResponse
from rest_framework.exceptions import ValidationError
from rest_framework.views import exception_handler


def _first_message(detail):
    """Pesan pertama dari detail validasi yang bisa berupa dict, list, atau teks."""
    while isinstance(detail, (dict, list)) and detail:
        detail = next(iter(detail.values())) if isinstance(detail, dict) else detail[0]
    return str(detail) if detail else "Data tidak valid."


def api_exception_handler(exc, context):
    """Membungkus error bawaan DRF (403, 404, 405, 415, 400, 429, dsb.) ke bentuk seragam;
    header seperti Retry-After tetap dipertahankan."""
    response = exception_handler(exc, context)
    if response is None:
        return None
    detail = response.data
    if isinstance(exc, ValidationError):
        response.data = {"error": _first_message(detail), "code": "invalid", "fields": detail}
    else:
        message = detail.get("detail", detail) if isinstance(detail, dict) else detail
        response.data = {
            "error": str(message),
            "code": getattr(message, "code", None) or getattr(exc, "default_code", "error"),
        }
    return response


CODES = {
    400: "invalid",
    401: "unauthorized",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "too_large",
    415: "unsupported_media_type",
    429: "throttled",
    503: "unavailable",
}
FALLBACK_MESSAGES = {
    404: "Alamat API tidak ditemukan.",
    413: "Data terlalu besar.",
}


class ApiErrorMiddleware:
    """Melengkapi semua error /api/ yang tidak lewat api_exception_handler (view modul, view web yang
    dipakai ulang, middleware, dan halaman error HTML Django) supaya selalu berisi `error` dan `code`.
    Isi respons yang sudah ada tidak dihapus."""

    def __init__(self, get_response):
        """Menyimpan handler berikutnya dalam rantai middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Meneruskan request /api/ lalu melengkapi respons berstatus 400 ke atas."""
        if not request.path_info.startswith("/api/"):
            return self.get_response(request)
        # PostgreSQL menolak karakter NUL di parameter query; tidak ada alamat sah yang memakainya.
        if "\x00" in request.path_info or "%00" in request.META.get("QUERY_STRING", ""):
            return JsonResponse({"error": "Alamat tidak valid.", "code": "invalid"}, status=400)
        response = self.get_response(request)
        if response.status_code < 400:
            return response
        try:
            data = json.loads(response.content)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            data = {}
        if "error" not in data or "code" not in data:
            message = data.get("message") or FALLBACK_MESSAGES.get(
                response.status_code, "Ada kendala di sistem kami. Coba lagi nanti, ya."
            )
            code = CODES.get(response.status_code, "server_error")
            response.content = json.dumps({"error": message, "code": code, **data})
            response["Content-Type"] = "application/json"
        return response
