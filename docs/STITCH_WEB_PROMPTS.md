# TAKARKUY Web — Paket Lengkap Prompt / Script Google Stitch

Dokumen ini disusun berdasarkan analisis seluruh template & alur halaman di repository web **TAKARKUY** (`templates/` dan `apps/*/templates/`). Total terdapat **13 Halaman Utama (termasuk state aktif & kosong)** serta **4 Modal/Dialog Interaktif** yang semuanya menggunakan satu bahasa desain terpadu: **Botanical Aurora** (selaras dengan versi Mobile Flutter).

---

## Cara Menggunakan di Google Stitch
1. **Paste Bagian 0 (Design System Global)** sebagai konteks/aturan dasar di project Stitch kamu (atau sertakan di awal prompt pertama).
2. Generate halaman satu per satu (mulai dari **Beranda**, **Rencana Makan**, **Pantry**, **Buku Resep**, **Pengaturan**, lalu **Landing/Auth**).
3. Setiap prompt sudah mendukung **Dark Mode** maupun **Light Mode** — cukup ganti frasa `"in Dark Mode"` menjadi `"in Light Mode"` jika ingin melihat kedua versi.

---

## 0. Design System Global (Wajib Dipakai di Semua Halaman)

```text
Design a modern, editorial-grade Indonesian web application named "TAKARKUY" (smart budget meal planner, pantry tracker, and recipe book).
Visual Aesthetic: "Botanical Aurora Gradient" — lush, atmospheric, organic multi-stop aurora mesh gradients layered behind translucent glassmorphism surfaces (inspired by Linear, Raycast, and modern culinary apps). NEVER use flat solid backgrounds on any page.
Viewport: Desktop Web 1440x900 (responsive down to 390px mobile).

Mandatory Aurora Gradient Rules (Apply to EVERY Page):
- Dark Mode Canvas: Deep Botanical Obsidian base (#07130F) layered with luminous, softly blurred multi-stop Aurora Mesh Gradients — glowing Emerald (#104E3B) radiating from top-left, Deep Teal-Forest (#0D382B) across the center, and warm Botanical Lime-Olive (#2E4D1F / #D4F45A at 12–16% opacity) drifting from top-right/bottom-right so the entire page feels alive and atmospheric.
- Light Mode Canvas: Soft Mint Mist base (#EEF7F1) layered with airy pastel Aurora Mesh Gradients — fresh Mint-Emerald (#C7F0DB) top-left, soft Sage-Aqua (#D8F3E5) center, and warm sunlit Lime-Cream (#ECF8B8 at 45% opacity) top-right/bottom-left.
- Glass Surfaces over Aurora: Cards MUST be semi-transparent frosted glass (`backdrop-filter: blur(16px)`) — in Dark Mode `#10231C` at 72–80% opacity with luminous 1px inner-glow border (`rgba(212, 244, 90, 0.14)` or `#1F3D31`); in Light Mode `#FFFFFF` at 78–85% opacity with crisp `#CFE6D8` border — allowing the aurora gradient to subtly breathe through.
- Hero & Featured Cards: Use rich directional Botanical Aurora Gradients (`linear-gradient(135deg, #0B3527 0%, #14533E 55%, #1D6442 100%)` with subtle lime aurora rim glow).
- Brand Colors: Deep Forest Green (#0F3D2E), Emerald Mid (#15503C), Vibrant Lime Accent (#D4F45A). NEVER use cold slate or blue-gray.
- Semantic Status: Success (#2E9E6B / #D4F45A), Warning/Expiring Soon (#E59A3C / #FFF3E0), Danger/Expired (#D9483B / #FDECEA).

Typography:
- Font Family: Plus Jakarta Sans (800 ExtraBold for display headings, 700 Bold for card titles, 600 SemiBold for labels/buttons, 400 Regular for body).
- Strict Indonesian copywriting using friendly "kamu" tone. No colons (:) on form labels.

Core UI Components:
- Sticky Top Navigation Bar (64px height, #0F3D2E Deep Forest Green): Left = TAKARKUY logo + wordmark; Center = pill tabs (Rencana Makan, Pantry, Buku Resep) with active tab in bright lime (#D4F45A) pill and #0F3D2E bold text; Right = Dark/Light toggle switch + user avatar chip ("Hai, AL!") + subtle "Keluar" button.
- Primary CTA Buttons: Pill-shaped (999px radius, min-height 44px). In Dark Mode: #D4F45A lime background with #0F3D2E bold text. In Light Mode: #0F3D2E forest green background with white/lime text.
- Secondary Buttons: Pill-shaped outline with botanical glass surface and #1F382E / #B8DCC7 border.
- Cards: 16px–20px border-radius, subtle elevation shadow, clean internal spacing (20px–24px padding).
```

---

## 1. Public & Autentikasi

### Page 01 — Landing Page (`templates/landing.html`)
```text
Create the Desktop Web Landing Page (1440x900, scrollable) for TAKARKUY in Light Mode (Botanical Aurora aesthetic).
Top Navigation: Clean transparent-to-white sticky header with TAKARKUY logo left, nav links ("Fitur", "Cara Kerja") center, and "Masuk" ghost pill + "Daftar Gratis" forest-green pill button right.
Hero Section (2-column split, generous whitespace):
- Left: Small emerald eyebrow pill "ASISTEN DAPUR HEMAT INDONESIA", bold 52px display headline "Masak hemat, stok dapur rapi, tanpa bingung mau makan apa.", concise subtitle explaining budget meal planning, receipt scanning, and Indonesian recipes. Two pill CTAs: "Mulai Gratis" (forest green) and "Lihat Cara Kerja" (outline).
- Right: Rich floating UI showcase mockup of the TAKARKUY dashboard & recipe card surrounded by soft mint/lime aurora glow and crisp fresh Indonesian produce accents.
Feature Bento Grid (3-column modern bento):
1. "Rencana Makan Sesuai Budget" — visual preview of Rp 150.000/3 hari planner + nutrition bar.
2. "Pindai Struk & Pantau Pantry" — visual preview of OCR receipt scan + expiry badges ("2 hari lagi").
3. "Buku Resep Lokal Terkurasi" — visual preview of Indonesian dishes matched with pantry stock.
Footer: Deep Forest Green (#0F3D2E) rounded top section with CTA "Siap masak lebih hemat mulai hari ini?" and clean links.
```

### Page 02 — Masuk / Login (`apps/login/templates/login/login.html`)
```text
Create the Desktop Web Login Page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Full-screen Botanical Aurora ambient backdrop with a centered elevated glass card (max-width 440px, rounded-24px, 32px padding).
Inside the card:
- Top-left subtle text link with clean back-arrow icon: "Kembali ke Beranda" (no ASCII arrow characters).
- Centered TAKARKUY logo + wordmark.
- Bold heading "Masak hemat mulai dari dapurmu" and muted subtitle "Masuk untuk lanjut mengatur menu dan stok dapurmu."
- Form fields (clean labels without colons):
  1. "Email atau Username" input.
  2. "Kata Sandi" input with inline "Tampilkan" text button on the right.
- Row below password: Modern pill toggle switch (NOT a checkbox) aligned cleanly with label "Ingat aku".
- Full-width bright lime pill CTA button "Masuk" (#D4F45A with #0F3D2E bold text).
- Footer text: "Belum punya akun TAKARKUY? Daftar sekarang" (with lime/emerald link).
```

### Page 03 — Daftar / Signup (`apps/login/templates/login/signup.html`)
```text
Create the Desktop Web Signup Page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Centered botanical glass card (max-width 480px, rounded-24px, 32px padding) over ambient aurora glow.
Inside the card:
- Top-left subtle link: "Kembali ke Beranda" (no ASCII arrow).
- Centered TAKARKUY logo + bold heading "Buat Akun Baru" + muted subtitle "Gratis untuk atur rencana makan, pantry, dan resep favoritmu."
- Clean form layout:
  - "Nama Lengkap" (full width)
  - 2-column row: "Username" (helper: "3–30 karakter, tanpa @") and "Alamat Email"
  - "Kata Sandi" with inline "Tampilkan" toggle and compact requirement hint ("Min. 8 karakter · kapital, angka, simbol")
  - "Konfirmasi Kata Sandi" with inline "Tampilkan" toggle
- Full-width bright lime pill CTA button "Buat Akun".
- Footer text: "Sudah punya akun? Masuk di sini".
```

---

## 2. Beranda & Resepku

### Page 04 — Beranda / Dashboard (`apps/home/templates/home/home.html`)
```text
Create the Desktop Web Dashboard (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Deep Forest Green sticky header with TAKARKUY logo, centered nav pills, theme switch, and user profile pill "Hai, AL!".
Main container (max-width 1180px):
- Header row: Small muted date "Selasa, 08 Desember 2026", large bold greeting "Hai, AL 👋" on the left; a refined glass pill button with map-pin icon "Pasar Terdekat" on the right.
- KPI Bento Row (3 equal botanical glass cards with tinted circular icons, hover lift):
  1. "Rencana Aktif Hari Ini" — big "1" + emerald calendar icon circle.
  2. "Hampir Kedaluwarsa" — big "1 bahan" + warm amber clock icon circle.
  3. "Resepku" — big "0 resep" + soft peach book icon circle + subtle "+ Tambah Resep" pill link.
- Main 2-Column Asymmetric Grid (1.25fr left / 1fr right):
  - Left Featured Hero Card ("Menu Hari Ini"): Rich Deep Forest Green gradient surface (#0F3D2E to #164C3A) with subtle inner glow, bright lime pill badge "MENU HARI INI" at top, title "Rencana Makan Saya" + "Estimasi sisa budget · Rp 53.000", and "Lihat Jadwal" lime link. Inside: 3 meal rows (Sarapan, Makan Siang, Makan Malam), each with a 48x48 rounded food thumbnail photo, meal badge + portion ("Sarapan · 2 porsi"), bold dish title ("Nasi + Tempe Tumis dan Telur"), and a subtle lime "Lihat Resep" pill button.
  - Right Card ("7 Hari ke Depan"): Botanical glass card with clean vertical timeline grouped by date pill chips ("Rabu, 09 Des", "Kamis, 10 Des"), showing compact meal rows with colored dot indicators (Breakfast lime, Lunch emerald, Dinner amber).
```

### Page 05 — Detail Resepku (`apps/home/templates/home/my_recipe_detail.html`)
```text
Create the Desktop Web "Detail Resepku" (User's Personal Recipe Detail) page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Sticky TAKARKUY header.
Main container (max-width 960px):
- Top breadcrumb/action bar: Left "Kembali ke Beranda" back-arrow link; Right two pill buttons: "Edit Resep" (outline) and "Hapus" (subtle red outline).
- Hero Recipe Card: Rounded-24px botanical glass card with recipe title "Tempe Orek Kecap Andalan", pill tags ("Makan Siang", "2 Porsi", "25 Menit"), and warm personal description.
- 2-Column Content Grid (40% Ingredients / 60% Steps):
  - Left Card ("Bahan-Bahan"): Clean checklist of ingredients with quantities aligned right in tabular numbers.
  - Right Card ("Langkah Memasak"): Numbered steps with circular emerald step badges (1, 2, 3...) and generous line-height.
```

### Page 06 — Form Tambah / Edit Resepku (`apps/home/templates/home/my_recipe_form.html`)
```text
Create the Desktop Web "Tambah Resepku" (Create/Edit Personal Recipe Form) page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Sticky TAKARKUY header.
Main container (max-width 820px):
- Back link "Kembali ke Beranda", bold heading "Tambah Resep Baru", subtitle "Simpan resep andalanmu agar mudah dibuka kapan saja."
- Elevated botanical glass form card (rounded-24px, 28px padding):
  - "Nama Resep" full-width input.
  - 3-column metadata row: "Waktu Makan" (pill selector: Sarapan/Siang/Malam), "Porsi" (stepper), "Durasi Masak (menit)".
  - "Daftar Bahan" textarea with clean helper text ("Tulis satu bahan per baris, mis. 200 g tempe").
  - "Langkah Memasak" textarea with helper text ("Tulis urutan langkah per baris").
  - "Catatan Tambahan (Opsional)" compact input.
  - Bottom action bar: "Batal" ghost button + bright lime pill CTA "Simpan Resep".
```

### Modal A — Popup Pasar Terdekat (di `home.html`)
```text
Create a Desktop Modal Dialog ("Pasar Terdekat") overlaid on the TAKARKUY Dashboard in Dark Mode with blurred dark-green backdrop.
Modal width 760px, rounded-24px botanical glass surface:
- Header: Map-pin icon + "Pasar Terdekat" + circular close "×" button.
- Search bar row: Input "Cari nama kota atau kabupaten (mis. Depok, Bandung)" + lime "Cari" button + secondary outline button with GPS icon "Pakai Lokasiku".
- Interactive Map container (rounded-16px, 260px height) showing clean market pins in emerald/lime.
- Results list below: 3 clean market cards showing market name ("Pasar Kemiri Muka"), address, distance badge ("1,2 km dari lokasimu"), and external link pill "Buka Peta ↗".
```

---

## 3. Rencana Makan (Meal Planner)

### Page 07A — Rencana Makan: Empty / Configurator State (`apps/planner/templates/planner/planner.html`)
```text
Create the Desktop Web "Rencana Makan" (Empty/Configurator State) page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Sticky TAKARKUY header with "Rencana Makan" active in bright lime pill (#D4F45A).
Header row: Bold title "Rencana Makan" + subtitle "Susun menu harian hemat sesuai budget dan kebutuhan gizimu." Right side: outline pill button "Rencana Tersimpan · 1".
Main Configurator Card (elevated botanical glass panel, rounded-24px):
- Row 1 (4 input groups):
  1. "Budget" — currency input "Rp 150.000" + subtle quick-preset chips ("Rp 100rb", "Rp 150rb", "Rp 250rb").
  2. "Hari" — pill stepper "−  3  +".
  3. "Orang" — pill stepper "−  2  +".
  4. "Waktu Makan" — 3 toggleable pill chips: "Pagi", "Siang", "Malam" (selected in emerald/lime tint).
- Row 2:
  - "Target Gizi" — segmented pill control: "Seimbang" (active), "Tinggi Protein", "Rendah Kalori".
  - "Karbohidrat" — selectable chips: "Nasi" (active), "Kentang", "Ubi", "Tanpa Nasi".
  - Right actions: Outline pill "Hindari" + prominent bright lime CTA "Buat Rencana".
Below Configurator — Inviting Starter Card:
- Centered botanical bowl/calendar icon, heading "Rencanamu siap disusun", subtitle "Atur budget di atas atau pilih preset cepat untuk langsung mulai.", and 3 clickable starter cards ("Hemat Anak Kos · Rp 100rb/3 hari", "Tinggi Protein · Rp 180rb/3 hari", "Keluarga Seimbang · Rp 250rb/5 hari").
```

### Page 07B — Rencana Makan: Active Plan & Daftar Belanja (`planner.html` — Filled State)
```text
Create the Desktop Web "Rencana Makan" (Active Generated Plan State) page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Sticky TAKARKUY header with "Rencana Makan" active in bright lime.
Compact collapsible Configurator summary bar at top ("Rp 150.000 · 3 Hari · 2 Orang · Seimbang" + "Ubah Pengaturan" button).
Plan Overview Banner (Deep Forest Green gradient hero card):
- Left: Plan title "Rencana Makan Saya" + date range "8 – 10 Des 2026" + "Simpan Rencana" lime pill CTA.
- Right: Budget progress bar ("Terpakai Rp 97.000 dari Rp 150.000 · Sisa Rp 53.000") + 3 compact nutrition badges (Kalori, Protein, Karbo).
2-Column Main Workspace (65% Left Meal Schedule / 35% Right Shopping List):
- Left Column ("Jadwal Menu"):
  - Day tabs ("Hari 1 · Sel 8 Des" active lime pill, "Hari 2 · Rab 9 Des", "Hari 3 · Kam 10 Des").
  - 3 Meal Cards (Sarapan, Makan Siang, Makan Malam), each with 64x64 food photo, dish title, portion & estimated cost ("2 porsi · ≈ Rp 14.000"), and 2 action buttons: "Ganti Menu" (outline) and "Lihat Resep" (subtle link).
- Right Column ("Daftar Belanja"):
  - Header with "Ekspor PDF" outline button + "Masukkan ke Pantry" emerald pill button.
  - Collapsible category accordions ("Protein (4)", "Sayuran (5)", "Karbohidrat (2)", "Bumbu (3)") with clean item rows showing ingredient name, weight ("250 g"), and estimated price.
```

### Modal B — Dialog Pratinjau Ganti Menu (`apps/planner/templates/planner/preview_dialog.html`)
```text
Create a Desktop Modal Dialog ("Ganti Menu — Makan Siang Hari 1") in Dark Mode (Botanical Aurora glass).
Width 640px, rounded-24px:
- Header: "Pilih Menu Pengganti" + close "×".
- Comparison strip: "Menu lama → Menu baru" with budget delta pill ("Hemat Rp 3.500" in lime or "+Rp 2.000" in amber).
- 3 selectable alternative recipe cards (radio-card style with food photo, name, price, and protein badge).
- Footer: "Batal" ghost button + bright lime CTA "Terapkan Menu Ini".
```

---

## 4. Pantry (Stok Dapur)

### Page 08 — Pantry (`apps/pantry/templates/pantry/pantry.html`)
```text
Create the Desktop Web "Pantry" (Kitchen Stock & Receipt Scanner) page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Sticky TAKARKUY header with "Pantry" active in bright lime pill (#D4F45A).
Header row: Eyebrow "PANTRY", bold heading "Stok Dapur Kamu", subtitle "Pindai struk belanja atau catat manual untuk pantau kedaluwarsa bahan."
Top 2-Column Input Grid (1.3fr Left / 1fr Right):
- Left Card ("Pindai Struk Belanja"):
  - Header with emerald receipt icon circle + title + subtle "Panduan foto struk" info button.
  - Dashed botanical dropzone area ("Tarik foto struk ke sini atau klik Pilih Foto Struk") + primary lime button "Pilih Foto Struk" + optional date input "Tanggal Belanja".
  - Footer bar: "0 bahan siap diperiksa" on left, "+ Tambah Baris" outline pill + "Simpan ke Pantry" primary pill on right.
- Right Card ("Isi Manual"):
  - Clean 2-row form (Nama Bahan Makanan, Kategori custom select, Jumlah, Satuan custom select) with botanical dark inputs and full-width lime CTA "+ Tambah ke Pantry".
Bottom Full-Width Section ("Stok Pantry"):
- Toolbar row: Full-width segmented filter pills ("Semua (12)" active, "Segera Habis (2)", "Kedaluwarsa (1)", "Tanpa Tanggal (3)") + secondary button "✨ Ide Menu dari Stok".
- Clean modern stock table/list cards: Each row shows bold ingredient name + category subtitle, quantity pill ("250 g"), storage location badge ("Kulkas"), color-coded expiry pill ("3 hari lagi" amber / "Aman · 10 hari" emerald / "Kedaluwarsa" red), and "Ubah" outline pill button.
```

### Modal C — Panduan Foto Struk (`apps/pantry/templates/pantry/partials/receipt_guide.html`)
```text
Create a Desktop Modal Dialog ("Panduan Foto Struk") in Dark Mode (Botanical Aurora glass, width 680px, rounded-24px).
- Header: "Tips Foto Struk yang Jelas" + close "×".
- Side-by-side 2-column comparison cards:
  - Left Card (emerald border, "✓ Contoh Baik"): Clean flat, well-lit receipt illustration + 3 short bullet tips (cahaya cukup, rata tidak terlipat, tulisan terbaca).
  - Right Card (red-tinted border, "✕ Hindari"): Blurry/crumpled receipt illustration + 3 short warnings (buram, gelap, terpotong).
- Footer: Bright lime pill button "Mengerti".
```

---

## 5. Buku Resep (Recipe Book)

### Page 09A — Buku Resep: Katalog & Filter (`apps/recipe/templates/recipe/recipe.html`)
```text
Create the Desktop Web "Buku Resep" (Recipe Catalog) page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Sticky TAKARKUY header with "Buku Resep" active in bright lime pill (#D4F45A).
2-Column Layout (Main 72% Left, Slim Sticky Sidebar 28% Right):
- Left Main Column:
  - Unified Search & Filter Glass Card: Rounded search input "Cari resep atau bahan..." with bright lime "Cari" pill button inside right edge. Below: compact horizontal filter pills ("Waktu: Semua ▾", "Stok Pantry: Semua ▾", "Batas Harga: Tanpa Batas ▾", toggle chips "♥ Favorit", "📖 Ada Panduan").
  - Results Bar: Bold "294 Resep Cocok" + compact "?" info icon.
  - 3-Column Recipe Card Grid: Each card features a 16:10 appetizing Indonesian food photo, floating top-left meal badge ("Makan Siang"), top-right circular heart button, bottom-left stock match pill ("✓ Bahan cukup" in lime/emerald), bold dish title ("Asam Padeh Ikan Tongkol"), and clean metadata ("≈ Rp 14.000 / porsi · 30 mnt").
  - Bottom clean pill pagination ("Sebelumnya · 1 2 3 ... · Berikutnya").
- Right Sticky Sidebar:
  - Card 1 ("Resep Favorit · 5"): Clean list with 36x36 food thumbnails, dish name, and subtle muted trash icon on hover (no underlined text links).
  - Card 2 ("Status Bahan"): Compact collapsible mini-legend with crisp status dots (Tersedia, Kurang, Perlu dicek, Dari luar Pantry, Tidak dilacak).
```

### Page 09B — Buku Resep: Detail Resep, Mode Memasak & Ulasan (`recipe_detail.html` + `reviews.html`)
```text
Create the Desktop Web "Detail Resep" page (1440x900, scrollable) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Top bar: Sticky TAKARKUY header with "Buku Resep" active.
Main Container (max-width 1120px):
- Hero Split Header Card (rounded-24px botanical glass):
  - Left (45%): High-res 4:3 Indonesian food photo with floating heart favorite button.
  - Right (55%): Meal badge ("Makan Siang"), bold 32px dish title ("Ayam Balado Padang"), 4 compact metric pills (Estimasi Rp 16.500, 35 Menit, 480 kkal, 32g Protein), interactive Portion Stepper ("Porsi: −  2  +"), and 2 prominent CTAs: "Mulai Mode Memasak" (outline emerald) + "Sudah Masak" (bright lime pill).
- 2-Column Content (40% Bahan / 60% Langkah):
  - Left ("Daftar Bahan"): Clean list showing ingredient name, scaled quantity ("250 g"), and Pantry stock status badge ("✓ Cukup" emerald or "Kurang 62,5 g" amber).
  - Right ("Langkah Memasak"): Interactive numbered steps with checkboxes so users can tick off completed steps.
- Bottom Section ("Catatan Pribadi & Ulasan"):
  - Collapsible personal note box + Community Reviews card with star rating summary (4.8 ★), user review cards with optional food photos, and a clean "Tulis Ulasan" form.
```

### Modal D — Dialog Catat Masak / Cek Stok (`apps/recipe/templates/recipe/partials/cooking_dialog.html`)
```text
Create a Desktop Modal Dialog ("Catat Masak — Ayam Balado Padang") in Dark Mode (Botanical Aurora glass, width 560px, rounded-24px).
- Header: "Catat Masak & Kurangi Stok" + close "×".
- Portion selector row ("Porsi yang dimasak: − 2 +") + "Periksa Stok" outline button.
- Single clear helper sentence: "Stok Pantry belum mencukupi untuk bahan berikut. Centang bahan yang kamu punya di luar Pantry:"
- Action pill: "Tandai semua dari luar Pantry".
- Compact checklist of missing items: each row has checkbox + bold ingredient name + right-aligned shortage in Indonesian comma format ("Daging Ayam Broiler · kurang 62,5 g").
- Footer: "Batal" ghost button + full-width bright lime CTA "Konfirmasi & Catat Masak".
```

---

## 6. Pengaturan Akun

### Page 10 — Pengaturan: Edit Profil & Avatar (`apps/login/templates/login/profile.html`)
```text
Create the Desktop Web "Pengaturan — Edit Profil" page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic — strictly Deep Forest Obsidian #0A1612 and #12221C glass surfaces, NO blue-gray).
Top bar: Sticky TAKARKUY header.
2-Column Settings Layout (240px left sidebar, flexible right card):
- Left Sidebar: Bold "Pengaturan", vertical pill tabs ("Edit Profil" active in emerald tint with lime accent, "Keamanan Akun", "Preferensi Makanan & Alergi"), and bottom red-outline pill button "Keluar dari Akun".
- Right Main Card ("Profil & Avatar"):
  - Subtitle "Atur nama, username, email, dan teman dapurmu."
  - Avatar Picker Grid (7 rounded-16px tiles: Inisial, Si Takar, Koki, Nasi, Daun, Tempe, Wortel) with NO native radio dots. Selected tile ("Si Takar") has a 2px bright lime (#D4F45A) border and a tiny lime checkmark badge at top-right.
  - 2-Column Form Fields (clean labels without colons): "Nama Lengkap", "Username", "Alamat Email", "Kata Sandi Saat Ini (wajib untuk ganti email)".
  - Footer: Right-aligned bright lime pill CTA "Simpan Profil".
```

### Page 11 — Pengaturan: Keamanan Akun (`apps/login/templates/login/password_change.html`)
```text
Create the Desktop Web "Pengaturan — Keamanan Akun" page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Same 2-Column Settings Layout with "Keamanan Akun" active in left sidebar.
Right Main Card ("Ubah Kata Sandi"):
- Subtitle "Gunakan kata sandi yang kuat untuk menjaga keamanan akunmu."
- Vertical form (max-width 480px, clean labels without colons):
  - "Kata Sandi Lama" (with inline "Tampilkan" toggle)
  - "Kata Sandi Baru" (with inline "Tampilkan" toggle + clean checklist hint: "Min. 8 karakter · huruf besar, angka, simbol")
  - "Konfirmasi Kata Sandi Baru" (with inline "Tampilkan" toggle)
- Footer: Bright lime pill CTA "Simpan Kata Sandi".
```

### Page 12 — Pengaturan: Preferensi Makanan & Alergi (`apps/login/templates/login/food_preferences.html`)
```text
Create the Desktop Web "Pengaturan — Preferensi Makanan & Alergi" page (1440x900) for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Same 2-Column Settings Layout with "Preferensi Makanan & Alergi" active in left sidebar.
Right Main Card ("Preferensi Makanan & Alergi"):
- Subtitle "Pilihanmu otomatis dipakai saat menyusun Rencana Makan."
- 3 Clean Sections using ONE unified pill-chip style (selected chip = #0F3D2E emerald fill + bright lime border/checkmark ✓; unselected = dark glass outline; NO visible native checkboxes):
  1. "Target Gizi Default": Seimbang, Tinggi Protein, Rendah Kalori.
  2. "Waktu Makan Rutin": Sarapan, Makan Siang, Makan Malam.
  3. "Alergi & Bahan yang Dihindari": Kacang, Susu, Telur, Seafood, Gluten, Kedelai, Pedas + custom text input "Bahan lain yang ingin dihindari...".
- Footer: Bright lime pill CTA "Simpan Preferensi".
```

---

## 7. Halaman Sistem & Error

### Page 13 — Halaman Error & Status (`404.html`, `500.html`, `403.html`, `rate_limited.html`, `maintenance.html`)
```text
Create a unified Desktop Web Error Page ("404 — Halaman Tidak Ditemukan") for TAKARKUY in Dark Mode (Botanical Aurora aesthetic).
Centered botanical glass card (max-width 480px, rounded-24px, text-centered):
- Large stylized lime/emerald status code "404" with subtle cooking/bowl icon.
- Bold heading "Halaman tidak ditemukan".
- Friendly Indonesian copy: "Tautan yang kamu buka mungkin sudah pindah atau tidak tersedia."
- Two pill buttons: bright lime CTA "Kembali ke Beranda" and subtle outline button "Buka Buku Resep".
```
