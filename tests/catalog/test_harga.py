"""Pembaca harga diuji dengan potongan halaman; tidak ada panggilan jaringan."""

import csv
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from data.harga import perbarui_harga
from data.harga.perbarui_harga import garut_prices, page_text, pihps_price, shop_price


class PriceParserTests(SimpleTestCase):
    def test_garut_card_uses_today_price_and_date(self):
        page = (
            '<div class="col-6 commodity-col" nama_komoditi="kol/kubis"><img alt="Kol/Kubis">'
            "<span>Harga Hari Ini</span><div>Rp 13.643 <span>/ Kg</span></div>"
            "<span>Kemarin</span><span>Rp 13.500</span><i></i>30 Desember 2026</div>"
        )
        self.assertEqual(garut_prices(page), {"Kol/Kubis": (13643, "2026-12-30")})

    def test_pihps_skips_days_without_a_price(self):
        rows = [
            {"date": "2026-12-29T00:00:00", "nominal": 44650.0},
            {"date": "2026-12-30T00:00:00", "nominal": 0},
        ]
        self.assertEqual(pihps_price({"data": rows}), (44650, "2026-12-29"))

    def test_shop_price_matches_whole_name_and_pack(self):
        text = page_text(
            "<!-- <b>Kunyit</b> Rp 1 --><b>Daun Kunyit</b><i>Rp 2,600</i><i> / 200 Gram</i>"
            "<b>Kunyit</b><i>Rp 5,100</i><i> / 200 Gram</i><b>Anchor</b><b>40 x 227 Gr</b>Rp 2.086.000"
        )
        self.assertEqual(shop_price(text, "Kunyit", "200 Gram"), 5100)
        self.assertIsNone(shop_price(text, "Kunyit", "500 Gram"))
        self.assertEqual(shop_price(text, "Anchor 40 x 227 Gr", ""), 2086000)


class PriceUpdateTests(SimpleTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "harga.csv"
        self.path.write_text(
            "raw_name,price_rupiah,recorded_at,kind\n"
            "Bawang,10000,2026-12-30,garut\nKol,10000,2026-12-30,garut\n"
            "Cabai,10000,2026-12-30,toko\nTapioka,10000,2026-12-30,toko\n",
            encoding="utf-8",
        )

    def update(self, *prices):
        """Menjalankan main() dengan harga baru per baris (None = tidak ditemukan)."""
        found = [price and (price, "2027-01-04") for price in prices]
        output = StringIO()
        with (
            patch.object(perbarui_harga, "FILE", self.path),
            patch.object(perbarui_harga, "latest_prices", return_value=found),
            redirect_stdout(output),
        ):
            perbarui_harga.main()
        return output.getvalue()

    def test_report_marks_large_changes_and_skips_suspicious_jumps(self):
        report = self.update(10500, 10000, 14000, 40000)
        with self.path.open(encoding="utf-8") as handle:
            prices = [row["price_rupiah"] for row in csv.DictReader(handle)]
        self.assertEqual(prices, ["10500", "10000", "14000", "10000"])
        self.assertIn("- Bawang: 10000 -> 10500 (+5%)\n", report)
        self.assertIn("- Cabai: 10000 -> 14000 (+40%) ⚠️", report)
        self.assertNotIn("Kol", report)
        self.assertIn("- Tapioka: 10000 -> 40000 janggal, cek manual", report)

    def test_partial_garut_update_leaves_the_file_untouched(self):
        before = self.path.read_bytes()
        with self.assertRaises(SystemExit):
            self.update(10500, None, 14000, 12000)
        self.assertEqual(self.path.read_bytes(), before)
