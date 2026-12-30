#!/usr/bin/env python3
"""Memperbarui harga_terbaru.csv, satu-satunya sumber harga TAKARKUY, dari situs aslinya.

Pakai: python data/harga/perbarui_harga.py   (hanya standard library)
Setelah itu jalankan data/build_final.py supaya fixture ikut harga baru.
"""

import csv
import html
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

FILE = Path(__file__).resolve().parent / "harga_terbaru.csv"
GARUT_URL = "https://bapokting.disperindag.garutkab.go.id/Bapokting/"
BI_URL = "https://www.bi.go.id/hargapangan/Website/Home/Index/widget"
BI_DATA_URL = "https://www.bi.go.id/hargapangan/Website/Home/GetChartData?"
MONTHS = (
    "januari februari maret april mei juni juli agustus september oktober november desember".split()
)
# Lonjakan di atas 3x hampir selalu salah ketik di situs asal, bukan perubahan harga.
MAX_CHANGE = 3
# Perubahan mulai 30% tetap ditulis, tetapi ditandai di laporan supaya diperiksa orang.
REVIEW_CHANGE = 0.3


def fetch(url):
    """Mengunduh satu halaman sebagai teks."""
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    with urlopen(request, timeout=40) as response:
        return response.read().decode("utf-8", "replace")


def page_text(page):
    """Membuang komentar, skrip, dan tag HTML; tiap potongan teks menjadi satu baris."""
    page = re.sub(r"<!--.*?-->|<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    lines = html.unescape(re.sub(r"<[^>]+>", "\0", re.sub(r"\s+", " ", page))).split("\0")
    return "\n".join(line.strip() for line in lines if line.strip())


def rupiah(text):
    """Mengubah "15.769" atau "10,200" menjadi 15769 atau 10200."""
    return int(re.sub(r"[.,]", "", text))


def garut_prices(page):
    """Membaca {nama komoditas: (harga, tanggal ISO)} dari halaman Bapokting Garut."""
    prices = {}
    for card in re.split(r'<div class="[^"]*commodity-col"', page)[1:]:
        text = page_text("<div " + card)
        name = html.unescape(re.search(r'alt="([^"]*)"', card).group(1)).strip()
        price = re.search(r"Harga Hari Ini\s+Rp ([\d.]+)", text)
        day = re.search(r"(\d{1,2}) ([A-Z][a-z]+) (\d{4})", text)
        if price and day and rupiah(price.group(1)):
            month = MONTHS.index(day.group(2).lower()) + 1
            prices[name] = (
                rupiah(price.group(1)),
                f"{day.group(3)}-{month:02d}-{int(day.group(1)):02d}",
            )
    return prices


def pihps_price(data):
    """Mengambil (harga, tanggal ISO) terakhir yang terisi dari respons PIHPS Bank Indonesia."""
    filled = [row for row in data["data"] if row["nominal"] > 0]
    last = max(filled, key=lambda row: row["date"])
    return round(last["nominal"]), last["date"][:10]


def shop_price(text, name, pack):
    """Mencari harga tepat setelah baris bernama persis sama; kemasan ikut dicocokkan bila diisi."""
    # Nama dan ukuran kadang dipisah tag, jadi spasi di nama boleh berupa ganti baris.
    exact = r"\s+".join(map(re.escape, name.split()))
    pattern = (
        r"^"
        + exact
        + r"$(?:(?!Rp).){0,80}?Rp\.?\s*(\d[\d.,]*\d)"
        + (r"\s*/\s*" + re.escape(pack) + r"$" if pack else "")
    )
    match = re.search(pattern, text, flags=re.I | re.M | re.S)
    return rupiah(match.group(1)) if match else None


def latest_prices(rows, today):
    """Mengembalikan daftar (harga, tanggal) baru sejajar dengan rows; None bila tidak ditemukan."""
    shop_urls = {row["source_url"] for row in rows if row["kind"] == "toko"}
    bi_names = {row["raw_name"] for row in rows if row["kind"] == "pihps"}
    widget = fetch(BI_URL)
    token = re.search(r'id="temp_id"[^>]*value="([^"]+)"', widget).group(1)
    # Sebagian nama di situs BI berakhiran spasi dan pencariannya harus persis sama.
    bi_exact = {name.strip(): name for name in re.findall(r"openDetailCom\(\d+, '([^']+)'", widget)}

    def shop(url):
        try:
            return url, page_text(fetch(url))
        except OSError as exc:
            print(f"  gagal membuka {url}: {exc}")
            return url, ""

    def bank(name):
        query = urlencode({"tempId": token, "comName": bi_exact[name]})
        return name, pihps_price(json.loads(fetch(BI_DATA_URL + query)))

    with ThreadPoolExecutor(5) as pool:
        pages, banks = dict(pool.map(shop, shop_urls)), dict(pool.map(bank, bi_names))
    garut = garut_prices(fetch(GARUT_URL))
    found = []
    for row in rows:
        if row["kind"] == "garut":
            found.append(garut.get(row["raw_name"]))
        elif row["kind"] == "pihps":
            found.append(banks[row["raw_name"]])
        elif row["kind"] == "toko":
            price = shop_price(
                pages[row["source_url"]], row["search_text"] or row["raw_name"], row["pack"]
            )
            found.append((price, today) if price else None)
        else:
            found.append(None)
    return found


def main():
    """Memperbarui harga dan tanggal di tempat; baris yang tidak ditemukan tetap memakai data lama."""
    with open(FILE, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    today = datetime.now(timezone(timedelta(hours=7))).date().isoformat()
    updated, changes, skipped = 0, [], []
    for row, new in zip(rows, latest_prices(rows, today)):
        if new is None:
            skipped.append(
                f"{row['raw_name']}: tidak ada di situs, tetap harga {row['recorded_at']}"
            )
            continue
        ratio = new[0] / float(row["price_rupiah"])
        if not 1 / MAX_CHANGE <= ratio <= MAX_CHANGE:
            skipped.append(
                f"{row['raw_name']}: {row['price_rupiah']} -> {new[0]} janggal, cek manual"
            )
            continue
        if ratio != 1:
            mark = " ⚠️" if abs(ratio - 1) >= REVIEW_CHANGE else ""
            line = f"{row['raw_name']}: {row['price_rupiah']} -> {new[0]} ({ratio - 1:+.0%}){mark}"
            changes.append((abs(ratio - 1), line))
        row["price_rupiah"], row["recorded_at"] = str(new[0]), new[1]
        updated += 1
    # Planner hanya memakai tanggal Garut terbaru, jadi baris Garut harus diperbarui bersama.
    if len({row["recorded_at"] for row in rows if row["kind"] == "garut"}) != 1:
        print("\n".join(skipped))
        sys.exit("BATAL: sebagian harga Garut tidak ikut diperbarui; file tidak diubah.")
    with open(FILE, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{updated} dari {len(rows)} harga dicek ulang, {len(changes)} berubah.")
    print("\n## Harga berubah\n")
    print("\n".join(f"- {line}" for _, line in sorted(changes, reverse=True)) or "Tidak ada.")
    print("\n## Tidak diperbarui\n")
    print("\n".join(f"- {line}" for line in skipped) or "Tidak ada.")


if __name__ == "__main__":
    main()
