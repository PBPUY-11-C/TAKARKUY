"""Konfigurasi gunicorn yang dibaca otomatis dari root proyek.

PWS tidak meneruskan opsi dari Procfile, sehingga worker memakai timeout bawaan 30 detik dan
dibunuh saat OCR struk lewat Gemini (sampai 90 detik) masih berjalan. Nilai di sini berlaku apa pun
perintah gunicorn yang dipakai PWS; batas OCR foto di kode (90 detik) harus tetap di bawahnya.
"""

import subprocess
import sys

timeout = 120
graceful_timeout = 30

# Wadah PWS kecil: 2 worker sync berulang kali dibunuh SIGKILL (out of memory), juga saat tidak
# ada OCR. Satu proses dengan 4 thread memakai kira-kira separuh memori dan tetap melayani
# beberapa request bersamaan (termasuk OCR yang lama). preload_app memuat Django sekali;
# max_requests mengganti worker secara berkala agar memori tidak terus menumpuk.
workers = 1
threads = 4
preload_app = True
max_requests = 300
max_requests_jitter = 50


def post_fork(server, worker):
    """Tutup koneksi DB warisan master agar tiap worker membuka koneksinya sendiri."""
    from django.db import connections

    connections.close_all()


def on_starting(server):
    """PWS menjalankan gunicorn dengan --workers 2 dari perintahnya sendiri, yang mengalahkan
    `workers` di file ini; jumlah worker dikunci di sini agar hanya satu proses yang memakan memori."""
    server.num_workers = workers


def when_ready(server):
    """PWS hanya menjalankan `migrate` lalu gunicorn, jadi impor katalog dimulai dari sini: sekali
    per server menyala (bukan per worker), di proses terpisah agar situs tidak menunggu impor dan
    tetap jalan bila impor gagal. Hasilnya tercetak di log server."""
    try:
        subprocess.Popen([sys.executable, "manage.py", "startup_tasks"])
    except OSError as exc:
        server.log.error("startup_tasks tidak dapat dijalankan: %s", exc)
