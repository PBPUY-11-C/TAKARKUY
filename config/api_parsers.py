"""Parser JSON API dengan batas ukuran dan kedalaman."""

from rest_framework import status
from rest_framework.exceptions import APIException, ParseError
from rest_framework.parsers import JSONParser

from apps.pantry.json_input import load_payload

MAX_JSON_BYTES = 100_000


class BodyTooLarge(APIException):
    """Body JSON melewati MAX_JSON_BYTES."""

    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = "Data terlalu besar."
    default_code = "too_large"


class LimitedJSONParser(JSONParser):
    """JSONParser DRF membaca body tanpa batas dan gagal 500 pada JSON yang bersarang ribuan level."""

    def parse(self, stream, media_type=None, parser_context=None):
        raw = stream.read(MAX_JSON_BYTES + 1)
        if len(raw) > MAX_JSON_BYTES:
            raise BodyTooLarge()
        try:
            return load_payload(raw)
        except ValueError as exc:
            raise ParseError("Format JSON tidak valid.") from exc
