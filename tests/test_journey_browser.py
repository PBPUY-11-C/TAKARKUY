"""Perjalanan pengguna di Chromium sungguhan. Jalankan dengan TAKARKUY_BROWSER_VERIFY=1 setelah
`playwright install chromium`. Selektor memakai nama field form dan nama tombol, bukan kelas CSS,
agar tetap berlaku saat tampilan berubah."""

import os
import re
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse

PASSWORD = "Dapur!Rapi2026"


@skipUnless(os.getenv("TAKARKUY_BROWSER_VERIFY") == "1", "Opt-in local Chromium verification")
class JourneyTests(StaticLiveServerTestCase):
    fixtures = ["catalog_seed"]

    def setUp(self):
        from playwright.sync_api import sync_playwright

        self.client.force_login(
            get_user_model().objects.create_user("juru-masak", password=PASSWORD, first_name="Uji")
        )
        self.browser = self.enterContext(sync_playwright()).chromium.launch()
        self.addCleanup(self.browser.close)
        self.errors = []

    def open(self, signed_in=True, **options):
        context = self.browser.new_context(**options)
        context.route("https://**/*", lambda route: route.abort())
        if signed_in:
            session = self.client.cookies["sessionid"].value
            context.add_cookies(
                [{"name": "sessionid", "value": session, "url": self.live_server_url}]
            )
        page = context.new_page()
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        return page

    def go(self, page, name, query=""):
        response = page.goto(self.live_server_url + reverse(name) + query)
        self.assertEqual(response.status, 200)

    def confirm(self, page):
        # Dialog konfirmasi bersama (ui.js) bisa terbuka di atas dialog lain.
        page.locator(".tk-confirm-ok").click()

    def test_account_from_sign_up_to_sign_in_again(self):
        from playwright.sync_api import expect

        page = self.open(signed_in=False)
        self.go(page, "login:register")
        fields = {"full_name": "Sari Uji", "username": "sari", "email": "sari@contoh.id"}
        for name, value in {**fields, "password1": PASSWORD, "password2": "Beda!2026x"}.items():
            page.fill(f"[name={name}]", value)
        page.keyboard.press("Enter")
        expect(page.get_by_role("dialog")).to_contain_text("tidak cocok")
        page.keyboard.press("Escape")
        expect(page.locator("[name=password2]")).to_be_focused()
        self.assertEqual(page.input_value("[name=email]"), "sari@contoh.id")
        page.fill("[name=password1]", PASSWORD)
        page.fill("[name=password2]", PASSWORD)
        page.keyboard.press("Enter")
        expect(page).to_have_url(self.live_server_url + reverse("home:show_dashboard"))

        self.go(page, "login:show_profile")
        page.fill("[name=full_name]", "Belum disimpan")
        page.get_by_role("link", name="Keamanan Akun").click()
        page.get_by_role("button", name="Tetap di sini").click()
        expect(page.locator("[name=full_name]")).to_have_value("Belum disimpan")
        page.fill("[name=full_name]", "Sari Uji")
        page.locator("main").get_by_role("button", name="Keluar dari Akun").click()
        self.confirm(page)
        expect(page).to_have_url(self.live_server_url + reverse("login:show_landing"))

        self.go(page, "login:login", "?next=" + reverse("pantry:show_pantry"))
        page.fill("[name=username]", "sari")
        page.fill("[name=password]", "Salah!2026")
        page.keyboard.press("Enter")
        expect(page.get_by_role("dialog")).to_be_visible()
        page.keyboard.press("Escape")
        page.fill("[name=password]", PASSWORD)
        page.keyboard.press("Enter")
        expect(page).to_have_url(self.live_server_url + reverse("pantry:show_pantry"))
        self.assertEqual(self.errors, [])

    def test_pantry_add_edit_filter_and_delete(self):
        from playwright.sync_api import expect

        page = self.open()
        self.go(page, "pantry:show_pantry")
        page.get_by_role("button", name="Tambah Bahan", exact=True).click()
        form = page.locator("dialog[open]")
        form.locator("[name=name]").fill("Bayam")
        form.locator("[name=quantity]").fill("250")
        form.locator("[name=unit]").select_option("g")
        form.locator("[name=category]").select_option("sayur_buah")
        with page.expect_navigation():
            form.get_by_role("button", name="Tambah ke Pantry").click()

        item = page.locator("[data-pantry-item]")
        expect(item).to_have_count(1)
        item.get_by_role("button", name=re.compile("Ubah")).click()
        item.get_by_label("Jumlah", exact=True).fill("62,5")
        item.get_by_label("Lokasi simpan").select_option(label="Kulkas")
        item.get_by_role("button", name=re.compile("Simpan")).click()
        expect(item).to_contain_text("62,5 g")
        page.reload()
        expect(item).to_contain_text("62,5 g")
        expect(item).to_contain_text("Kulkas")

        page.get_by_label("Cari bahan di dapur").fill("wortel")
        expect(item).to_be_hidden()
        page.get_by_label("Cari bahan di dapur").fill("")
        item.get_by_role("button", name=re.compile("Hapus")).click()
        self.confirm(page)
        expect(item).to_have_count(0)
        page.reload()
        expect(item).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_plan_create_save_shop_and_delete_without_reload(self):
        from playwright.sync_api import expect

        page = self.open(accept_downloads=True)
        self.go(page, "planner:show_planner")
        page.evaluate("window.samePage = true")
        # Sengaja tidak menekan Tambah: teks yang sudah diketik tetap harus dihormati.
        page.get_by_label("Hindari bahan tertentu").fill("telur")
        page.get_by_role("button", name="Buat Rencana Sekarang").click()
        title = page.locator("#plan-title")
        expect(title).to_be_visible(timeout=30_000)
        self.assertNotIn("Telur", page.locator("main").inner_text().replace("Hindari", ""))
        title.fill("Rencana uji")
        save = page.locator("form", has=title).get_by_role("button")
        save.click()
        expect(page.locator("[data-saved-count]").first).to_have_text("1")

        with page.expect_download() as download:
            page.get_by_role("link", name=re.compile("Unduh Daftar Belanja")).click()
        self.assertEqual(download.value.path().read_bytes()[:5], b"%PDF-")

        page.get_by_role("button", name=re.compile("Rencana Tersimpan|Tersimpan ·")).first.click()
        delete = page.get_by_role("button", name=re.compile("Hapus"))
        page.route(
            "**/delete/",
            lambda route: route.fulfill(
                status=500, content_type="application/json", body='{"error": "Server gagal."}'
            ),
        )
        delete.click()
        self.confirm(page)
        expect(page.get_by_text("Server gagal.").first).to_be_visible()
        expect(delete).to_have_count(1)
        page.unroute("**/delete/")
        delete.click()
        self.confirm(page)
        expect(page.locator("[data-saved-count]").first).to_have_text("0")
        self.assertTrue(page.evaluate("window.samePage"), "Halaman termuat ulang")

        self.go(page, "home:show_dashboard")
        expect(page.get_by_text("belum disimpan")).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_recipe_portions_keep_decimals_and_favorite_survives_reload(self):
        from playwright.sync_api import expect

        page = self.open()
        self.go(page, "recipe:show_recipes", "?recipe=RCP-MDL-0790")
        amount = page.locator("[data-base$='.50'], [data-base$='.5']").first
        base = float(amount.get_attribute("data-base"))
        portions = page.get_by_label("Porsi", exact=True)
        start = int(portions.input_value())
        page.get_by_role("button", name="Tambah porsi").click()
        expected = f"{base * (start + 1) / start:.1f}".replace(".", ",")
        expect(amount).to_contain_text(expected)
        with page.expect_navigation():
            page.get_by_role("button", name="Simpan ke Favorit").click()
        expect(page.locator("#favorite-button")).to_have_attribute("aria-pressed", "true")
        self.assertEqual(self.errors, [])

    def test_phone_navigation_leaves_the_header_usable(self):
        from playwright.sync_api import expect

        page = self.open(viewport={"width": 390, "height": 844}, has_touch=True)
        self.go(page, "home:show_dashboard")
        for name in ("Rencana", "Pantry", "Resep", "Akun", "Beranda"):
            link = page.locator("nav").get_by_role("link", name=name, exact=True)
            self.assertGreater(link.bounding_box()["y"], 700, "Navigasi harus di bawah layar")
            link.tap()
            expect(link).to_have_attribute("aria-current", "page")
        switch = page.get_by_role("switch", name="Mode gelap")
        switch.tap()
        expect(switch).to_have_attribute("aria-checked", "true")
        self.assertEqual(self.errors, [])
