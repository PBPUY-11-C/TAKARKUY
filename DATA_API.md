# Data dan API TAKARKUY

Dokumen ini menjelaskan dataset yang dipakai aplikasi, asal dan lisensinya, cara memperbaruinya, serta API eksternal yang dipanggil. Angka di tabel dicek otomatis oleh `data/validate_docs.py` di CI.

## Struktur folder `data/`

| Folder / file | Isi | Dibaca aplikasi? |
|---|---|---|
| `fixtures/catalog_seed.json` | Katalog lengkap (bahan, harga, resep, tag, alergen) untuk `import_catalog` | Ya |
| `mapping/recipe_image_mapping.csv` | Foto resep berlisensi terbuka beserta kredit | Ya |
| `mapping/fruit_purchase_units.json` | Berat dan bagian termakan per buah utuh | Ya |
| `authored_instructions.json` | Langkah masak semua resep yang dipakai planner; satu-satunya sumber langkah | Ya, saat impor |
| `mapping/recipe_corrections.json` | Koreksi takaran, porsi, dan bahan dari audit resep 30 Desember 2026, beserta alasannya. Perkiraan juru masak, belum diuji masak. | Tidak; dibaca `build_final.py` |
| `harga/harga_terbaru.csv` | **Satu-satunya sumber harga** (164 harga, sumber dan tanggal per baris); harga lama ada di `harga/arsip/` | Tidak langsung (sumber build) |
| `processed/`, `mapping/` | Tabel hasil olahan yang membentuk fixture | Tidak (sumber build) |
| `staging/`, `scratch/` | Kandidat dan audit kurasi | Tidak |
| `raw/` | Snapshot sumber asli; `raw/manifest.json` mencatat URL, ukuran, dan SHA-256 | Tidak |
| `*.py` | Skrip build dan validasi pipeline data | Tidak |

## Dataset aktif

| Dataset | Baris | Isi |
|---|---:|---|
| `processed/ingredients.csv` | 202 | Bahan; 164 punya empat makro. Sumber Bapanas, USDA, TKPI (lewat mirror/Mendeley), label produk, Open Food Facts. |
| `processed/ingredient_allergens.csv` | 202 | 9 kelompok alergen ([FSA](https://www.food.gov.uk/business-guidance/allergen-guidance-for-food-businesses)); bukan sertifikasi. |
| `processed/ingredient_prices.csv` | 164 | 79 harga Kabupaten Garut + 21 PIHPS + 64 referensi toko daring non-Garut, dibangun dari `harga/harga_terbaru.csv`. Tanggal tiap harga ada di kolom `recorded_at`. Harga Garut diutamakan. |
| `processed/ingredient_shelf_life.csv` | 149 | Rentang lama simpan berbasis [USDA FoodKeeper](https://catalog.data.gov/dataset/fsis-foodkeeper-data); bukan tanggal kedaluwarsa kemasan. |
| `processed/recipes.csv` | 516 | **303 siap dihitung**: 87 internal, 18 adaptasi Kaggle, 7 TheMealDB, 191 Mendeley. 213 lainnya masih diblokir. |
| `processed/recipe_ingredients.csv` | 3.296 | Bahan dan gram per resep; takaran perkiraan ditandai `quantity_status=estimated`. |
| `processed/recipe_tags.csv` | 2.378 | Tag resep; label diet/halal bukan sertifikasi. |
| `mapping/ingredient_aliases.csv` | 381 | Alias nama bahan untuk pencocokan stok dan OCR. |
| `mapping/unit_conversions.csv` | 615 | Konversi satuan dan massa standar. |

Fixture `fixtures/catalog_seed.json` berisi **7.701 objek**. Resep yang siap dihitung punya gram, empat makro, dan harga untuk semua bahannya. Angka gizi yang tidak diketahui tidak diisi nol, dan semua estimasi atau proksi diberi label.

## Sumber dan lisensi

| Sumber | Dipakai untuk | Lisensi / catatan |
|---|---|---|
| [Purwanto, Wibawa & Devi — Mendeley Data v3](https://data.mendeley.com/datasets/8b4ztns76h/3) (DOI `10.17632/8b4ztns76h.3`) | 191 resep siap dihitung | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Teks langkah asli ditahan; aplikasi hanya memakai langkah yang ditulis tim. |
| [Bapanas — Tabel Komposisi Pangan Segar](https://badanpangan.go.id/tabel-komposisi-pangan-segar-indonesia) | Gizi bahan segar | Data pemerintah |
| [Bapokting Kabupaten Garut](https://bapokting.disperindag.garutkab.go.id/Bapokting/) dan PIHPS Bank Indonesia | Harga bahan | Data pemerintah; bukan harga real-time |
| [USDA FoodData Central](https://fdc.nal.usda.gov/download-datasets/) dan [FoodKeeper](https://catalog.data.gov/dataset/fsis-foodkeeper-data) | Gizi cadangan, konversi ukuran, lama simpan | CC0 / domain publik |
| [TheMealDB](https://www.themealdb.com/docs_api_guide.php) | 7 resep internasional yang diadaptasi | [Ketentuan API](https://themealdb.com/terms_of_use.php) |
| [Open Food Facts](https://openfoodfacts.github.io/documentation/docs/Product-Opener/api/) | Kandidat produk kemasan | ODbL, wajib atribusi |
| Kaggle Indonesian Food Recipes | 18 resep; langkahnya ditulis ulang tim | Arsip di `raw/` |
| Openverse / Wikimedia Commons / Flickr / WordPress Photo Directory | Foto resep di `mapping/recipe_image_mapping.csv` | CC0, CC BY, CC BY-SA; kredit tampil di halaman Resep |
| Toko daring (UbiFresh, Hemat.id, Pasar Segar, dll.) | Harga pelengkap bahan yang tidak ada di Garut | URL, harga, kemasan, dan tanggal per baris di `harga/harga_terbaru.csv` |

## Memperbarui harga

`python data/harga/perbarui_harga.py` mengambil harga hari ini dari situs aslinya dan menulisnya ke `data/harga/harga_terbaru.csv`. Setelah itu jalankan langkah di bagian berikutnya supaya fixture dan database ikut berubah.

- **Otomatis tiap Senin** (`.github/workflows/harga.yml`, bisa juga dijalankan lewat tab *Actions*): workflow mengambil harga, membangun ulang dan memvalidasi katalog, menjalankan tes katalog dan planner, lalu membuka pull request `harga-mingguan`. Jika situs sumber mati atau pemeriksaan gagal, job gagal dan tidak ada pull request. Harga baru dipakai setelah pull request di-merge oleh anggota tim.
- Harga yang berubah lebih dari 3 kali lipat tidak ditulis dan dilaporkan untuk dicek manual. Jika ada harga Garut yang tidak bisa diperbarui, seluruh pembaruan dibatalkan.
- Baris `kind=manual` tidak punya halaman yang bisa dibaca otomatis, jadi tanggalnya tidak ikut maju: paprika bubuk, petai, bihun, kelapa parut, dan ati ampela. Ubah harga dan tanggalnya langsung di CSV bila ada data baru.
- Bahan baru cukup ditambah sebagai baris baru. `search_text` diisi hanya bila teks di halaman berbeda dari nama produk, dan `quantity` adalah berat terpakai dalam satuan `unit`.

## Memperbarui data

Dari root proyek:

```bash
python data/build_candidate_indexes.py
python data/build_final.py
python data/validate_candidates.py
python data/validate_catalog.py
python data/validate_docs.py
python manage.py import_catalog data/fixtures/catalog_seed.json --sync-generated-relations
```

`build_final.py` membangun ulang `processed/` dan fixture dari snapshot lokal tanpa mengakses internet. `import_catalog` memperbarui katalog dalam satu transaksi; data pengguna (stok, rencana, riwayat masak) tidak ikut terhapus. Dengan `--sync-generated-relations`, harga yang sudah tidak ada di fixture dibuang, sehingga membatalkan perubahan harga di Git juga mengembalikan harga di aplikasi. Setelah mengubah tabel aktif, perbarui angka di dokumen ini supaya `validate_docs.py` lolos.

**Di server produksi (PWS) perintah impor tidak perlu dijalankan manual.** Setiap kali server menyala, `gunicorn.conf.py` memulai `python manage.py startup_tasks` di proses terpisah: katalog diimpor hanya bila isi fixture berbeda dari impor terakhir (tabel `CatalogImport`), lalu sesi login dan pratinjau rencana yang kedaluwarsa dibersihkan. Hasilnya ada di log server; bila impor gagal, situs tetap jalan dengan katalog lama dan dicoba lagi saat server menyala berikutnya.

## API eksternal saat aplikasi berjalan

| API | Modul | Cara kerja | Pengaturan |
|---|---|---|---|
| [Nominatim](https://nominatim.org/) dan [Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API) (OpenStreetMap) | Home (Dashboard) — pencarian pasar terdekat | Cache server 7 hari (`MapLookupCache`), kuota 10 pencarian per akun per 10 menit, jeda antar panggilan, timeout 8 detik. Jika server luar gagal atau dimatikan, daftar pasar kurasi tetap tampil. | `MAP_LOOKUP_ENABLED=true`, `MAP_USER_AGENT` (wajib berisi "TAKARKUY" dan URL/email) |
| [Gemini](https://ai.google.dev/gemini-api/docs) — `generateContent` (`gemini-3.1-flash-lite` untuk foto, `gemini-3.5-flash-lite` untuk teks; saling menjadi cadangan) | Pantry — baca foto struk, pencocokan nama bahan, perkiraan masa simpan | Dipanggil dari server; jawaban diminta sebagai JSON dan divalidasi ulang. Hasil pencocokan di-cache 30 hari, kuota 10 panggilan per akun per hari untuk tiap jenis, foto maksimal 10 MB dan tidak disimpan. Batas waktu total 90 detik untuk foto dan 10–16 detik untuk teks (gunicorn `--timeout 120`). | `GEMINI_API_KEY`, `GEMINI_MODEL` dan `GEMINI_VISION_MODEL` (opsional) |
| [Tesseract.js](https://github.com/naptha/tesseract.js) 7.0.0 | Pantry — cadangan OCR struk di browser | Library di sisi browser (bukan API server); dimuat dengan SRI. | — |

Tanpa pengaturan di atas, aplikasi tetap berjalan: peta memakai daftar pasar kurasi dan Pantry memakai Tesseract.js serta input manual.
