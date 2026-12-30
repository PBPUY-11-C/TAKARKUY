"""Pembantu dokumentasi OpenAPI: bentuk error bersama dan ringkasan extend_schema per endpoint."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers


class ErrorSerializer(serializers.Serializer):
    """Bentuk semua error API (lihat config/api_errors.py)."""

    error = serializers.CharField(help_text="Pesan siap tampil dalam bahasa Indonesia.")
    code = serializers.CharField(
        help_text="Misalnya invalid, not_authenticated, not_found, conflict."
    )
    fields = serializers.DictField(
        required=False, help_text="Rincian per isian, hanya untuk error validasi."
    )
    retry_after = serializers.IntegerField(required=False, help_text="Detik, hanya untuk 429.")


def api_schema(responses, *error_statuses, public=False, **options):
    """extend_schema dengan `responses` sukses ditambah status error yang mungkin; endpoint yang
    bukan `public` selalu bisa membalas 403 bila belum masuk."""
    statuses = error_statuses if public else (403, *error_statuses)
    if public:
        options["auth"] = []
    return extend_schema(
        responses={**responses, **dict.fromkeys(statuses, ErrorSerializer)}, **options
    )
