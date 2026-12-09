"""Konfigurasi gunicorn yang dibaca otomatis dari root proyek.

PWS tidak meneruskan opsi dari Procfile, sehingga worker memakai timeout bawaan 30 detik dan
dibunuh saat OCR struk lewat GATER (5–60 detik) masih berjalan. Nilai di sini berlaku apa pun
perintah gunicorn yang dipakai PWS; batas OCR foto di kode (90 detik) harus tetap di bawahnya.
"""

timeout = 120
graceful_timeout = 30

# Wadah PWS kecil: 2 worker + subprocess OCR sempat memicu SIGKILL (out of memory).
# preload_app memuat Django sekali di master lalu dibagi ke worker (copy-on-write);
# max_requests mengganti worker secara berkala agar memori tidak terus menumpuk.
preload_app = True
max_requests = 300
max_requests_jitter = 50


def post_fork(server, worker):
    """Tutup koneksi DB warisan master agar tiap worker membuka koneksinya sendiri."""
    from django.db import connections

    connections.close_all()
