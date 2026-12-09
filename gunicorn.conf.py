"""Konfigurasi gunicorn yang dibaca otomatis dari root proyek.

PWS tidak meneruskan opsi dari Procfile, sehingga worker memakai timeout bawaan 30 detik dan
dibunuh saat OCR struk lewat GATER (5–60 detik) masih berjalan. Nilai di sini berlaku apa pun
perintah gunicorn yang dipakai PWS; batas OCR foto di kode (90 detik) harus tetap di bawahnya.
"""

timeout = 120
graceful_timeout = 30
