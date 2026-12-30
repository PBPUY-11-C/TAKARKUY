"""Pembaca harga diuji dengan potongan halaman; tidak ada panggilan jaringan."""

from django.test import SimpleTestCase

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
