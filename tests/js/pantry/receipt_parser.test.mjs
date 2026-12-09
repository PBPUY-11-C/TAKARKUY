import assert from "node:assert/strict";
import { test } from "node:test";
import { needsGeminiFallback, parseReceiptText } from "../../../apps/pantry/static/pantry/receipt_parser.mjs";

test("Gemini fallback uses the 80 percent boundary and empty-result guard", () => {
  assert.equal(needsGeminiFallback(79.99, 2), true);
  assert.equal(needsGeminiFallback(80, 2), false);
  assert.equal(needsGeminiFallback(90, 0), true);
  assert.equal(needsGeminiFallback(undefined, 1), true);
});

test("reads a simple item with explicit weight and skips total", () => {
  assert.deepEqual(parseReceiptText("DAGING AYAM FILLET 350 GR 24.500\nTOTAL 24.500"), [
    { rawLine: "DAGING AYAM FILLET 350 GR 24.500", name: "Daging Ayam Fillet", quantity: "350", unit: "g" },
  ]);
});

test("keeps package count without inventing its unit", () => {
  const rows = parseReceiptText("SEDAAP KARI SPC75 160 2.590 414.400\nHEMAT -62.400\nULTRA PLN 1L 6 16.990 101.940");
  assert.equal(rows.length, 2);
  assert.equal(rows[0].quantity, "160");
  assert.equal(rows[0].unit, "");
  assert.equal(rows[1].name, "Ultra Pln");
  assert.equal(rows[1].quantity, "6");
});

test("maps printed packaging units to the simplified pantry unit", () => {
  const rows = parseReceiptText("TEMPE 2 PAPAN 8.000\nTAHU 1 KOTAK 6.000");
  assert.deepEqual(rows.map(({ quantity, unit }) => [quantity, unit]), [["2", "pack"], ["1", "pack"]]);
});

test("does not guess missing quantity and ignores receipt metadata", () => {
  const rows = parseReceiptText("PT LION SUPER INDO\nTanggal: 06-06-97\nBAYAM HIJAU 4.500\nSubtotal 4.500");
  assert.equal(rows.length, 1);
  assert.equal(rows[0].name, "Bayam Hijau");
  assert.equal(rows[0].quantity, "");
});

test("keeps an item with a clear quantity and unit when OCR misses its price", () => {
  assert.deepEqual(parseReceiptText("BAYAM HIJAU 1 IKAT\nTOTAL 8.000"), [
    { rawLine: "BAYAM HIJAU 1 IKAT", name: "Bayam Hijau", quantity: "1", unit: "ikat" },
  ]);
});

test("keeps a supermarket item with quantity when its price is unreadable", () => {
  assert.deepEqual(parseReceiptText("SEDAAP KARI SPC75 160\nPT LION SUPER INDO"), [
    { rawLine: "SEDAAP KARI SPC75 160", name: "Sedaap Kari Spc75", quantity: "160", unit: "" },
  ]);
});

test("reads item rows from the large supermarket receipt without tax or discounts", () => {
  const rows = parseReceiptText(`DESKRIPSI QTY HARGA TOTAL
SEDAAP KARI SPC75 160 2.590 414.400
HEMAT -62.400
ULTRA PLN 1L 6 16.990 101.940
INDOMI GORENG BW/ 160 2.600 416.000
Sub Total (Termasuk PPN) 1.002.500
Pembayaran-UOB MASTER ELE 1.002.500`);
  assert.deepEqual(rows.map(({ name, quantity }) => [name, quantity]), [
    ["Sedaap Kari Spc75", "160"], ["Ultra Pln", "6"], ["Indomi Goreng Bw", "160"],
  ]);
});

test("ignores tax summary rows on the busy-background receipt", () => {
  const rows = parseReceiptText(`LACT T/PASTE T&CF 2 16.990 33.980
NUVO FAMILY NAT/P 1 16.590 16.590
HEMAT -16.990
BKP 105.140 POT.BRG 35.120
DPP 63.081 PPN 6.939
TOTAL 70.000`);
  assert.deepEqual(rows.map(({ name, quantity }) => [name, quantity]), [
    ["Lact T/paste T&cf", "2"], ["Nuvo Family Nat/p", "1"],
  ]);
});

test("skips footer, payment, voucher, and hotline rows on a minimarket receipt", () => {
  const rows = parseReceiptText(`TLOGOMAS 44 MALANG 08113336422
POP MIE AYAM 75G 1 4900 4,900
LE MINERALE 600ML 2 3500 7,000
ULTRA KCNG HIJAU 250 1 4900 4,9O0
KANZLR BAKSO ORI 48G 2 8700 17,400
HARGA JUAL : 77,400
VC NUTRIJEL KONNYAKU/FORISA NU : (2,000)
TOTAL : 75,400
TUNAT : 100,500
ANDA HEMAT : 2,000
LAYANAN KONSUMEN SMS 0811 1500 280`);
  assert.deepEqual(rows.map(({ name, quantity }) => [name, quantity]), [
    ["Pop Mie Ayam", "1"], ["Le Minerale", "2"], ["Ultra Kcng Hijau", "1"], ["Kanzlr Bakso Ori", "2"],
  ]);
});
