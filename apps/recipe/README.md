# Modul 4 — Recipe Book

Catatan teknis yang tidak ada di README utama. Kode berada di `apps/recipe/`; label database tetap `recipe_book` agar tabel dan migrasi lama tetap dikenali.

## URL web

| Endpoint | Kegunaan |
| --- | --- |
| `GET /recipes/` | Daftar resep dengan filter; detail lewat `?recipe=<kode>` atau `?slot=<id>` dari rencana Modul 1. |
| `POST /recipes/favorite/` | Menambah atau menghapus favorit. |
| `POST /recipes/estimate/` | Menghitung estimasi biaya untuk 1 sampai 10 porsi. |
| `GET /recipes/reviews/<id>/photo/` | Menyajikan foto ulasan lama sesuai izin dan moderasi. |

Endpoint aplikasi mobile ada di `apps/recipe/api_urls.py` dan memakai aturan yang sama.

## Perilaku penting

- **Baca-saja terhadap Pantry.** Halaman resep hanya mencocokkan stok, tidak menguranginya.
- **Kuota sendiri.** Estimasi biaya memakai kuota Recipe Book (60 per 10 menit), terpisah dari kuota pratinjau Planner.
- **Biaya hanya dihitung untuk resep yang diperlukan.** Halaman biasa menghitung resep yang tampil; hanya filter harga yang menghitung semua kandidat.
- **Harga yang tidak tersedia bukan nol.** Resep tanpa data harga ditandai dan tidak ikut dibandingkan di filter harga.
- **Hampir kedaluwarsa** berarti dalam `SOON_DAYS` hari, konstanta yang sama dengan Pantry dan Dashboard.

## Data ulasan lama

Fitur ulasan, catatan, dan laporan data sudah tidak punya tampilan, tetapi tabelnya tetap ada. Foto ulasan yang sudah dimoderasi masih dipakai sebagai foto cadangan resep dan bisa ditinjau di `/admin/`. Bila sebuah ulasan dihapus, berkas fotonya masuk antrean `RecipePhotoCleanup`; yang gagal terhapus diulang dengan:

```bash
python manage.py cleanup_recipe_review_photos
```
