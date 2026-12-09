"""Ulasan publik hanya setelah memasak; kuota per akun dan optimistic locking."""

from urllib.parse import urlencode

from django.urls import reverse
from django.utils.crypto import salted_hmac


def public_username(user):
    """Nama penulis ulasan untuk publik; username yang mirip email diganti alias HMAC Penakar #."""
    if "@" in user.username or (user.email and user.username.casefold() == user.email.casefold()):
        alias = salted_hmac("recipe-review-public-author-v1", str(user.pk)).hexdigest()[:12]
        return f"Penakar #{alias}"
    return user.username


def review_photo_url(review):
    """URL foto ulasan diberi parameter version agar perubahan moderasi dan izin melewati cache lama."""
    path = reverse("recipe:show_review_photo", args=[review.pk])
    return f"{path}?{urlencode({'v': review.version})}"
