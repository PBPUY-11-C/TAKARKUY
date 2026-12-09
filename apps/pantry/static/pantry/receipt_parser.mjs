const NON_ITEM = /\b(?:sub\s*total|grand\s*total|total|hemat|disc(?:ount)?|diskon|potongan|voucher|ppn|pajak|bkp|dpp|pembayaran|tunai|cash|kembali|change|npwp|tanggal|kasir|member|nomor|invoice|receipt|telp|telepon|alamat|qty|harga|deskripsi|debit|kredit|master|visa|terima\s+kasih|layanan|konsumen|sms|call|hotline|whatsapp|website|www|kritik|saran)\b/i;
// Baris ringkasan "LABEL : angka" (TOTAL, TUNAI, salah baca OCR seperti TUNAT), voucher "VC ...",
// dan nomor telepon bukan barang belanja.
const SUMMARY_LINE = /:\s*\(?-?(?:Rp)?\s*[\d.,]+\)?\s*$|^vc\b|\b0\d{2,4}[\s-]\d{3,4}(?:[\s-]\d{2,4})?\b/i;
const SIZE_TOKEN = /^\d+(?:[.,]\d+)?(?:g|gr|kg|ml|l|lt|ltr)?$/i;
const UNIT_ALIASES = {
  g: "g", gr: "g", gram: "g", kg: "kg", ml: "ml", l: "liter", liter: "liter",
  buah: "buah", pcs: "buah", pc: "buah", ikat: "ikat", butir: "butir",
  papan: "pack", kotak: "pack", box: "pack", bungkus: "pack",
  bks: "pack", botol: "botol", pack: "pack", pak: "pack",
};

// Fallback Gemini dipakai bila confidence OCR lokal < 80 atau tidak valid, atau tidak ada item.
export function needsGeminiFallback(confidence, itemCount) {
  return !Number.isFinite(confidence) || confidence < 80 || itemCount === 0;
}

// Mengurai teks OCR struk jadi maks 30 item {rawLine, name, quantity, unit}; non-barang dibuang.
export function parseReceiptText(text) {
  if (typeof text !== "string") return [];
  const result = [];
  for (const original of text.slice(0, 20000).split(/\r?\n/)) {
    const line = original.replace(/\s+/g, " ").trim();
    if (!line || NON_ITEM.test(line) || SUMMARY_LINE.test(line) || !/[A-Za-z]/.test(line)) continue;

    // OCR sering membaca angka 0 sebagai huruf O pada kolom harga (mis. 4,9O0).
    const tokens = line.replace(/^\d{8,14}\s+/, "").split(" ")
      .map((token) => (/\d/.test(token) && /^[\dOo.,]+$/.test(token) ? token.replace(/[Oo]/g, "0") : token));
    let priceTokens = 0;
    while (tokens.length && priceTokens < 2 && /^(?:(?:Rp)?-?\d{1,3}(?:[.,]\d{3})+|\d{4,8})$/i.test(tokens.at(-1))) {
      tokens.pop();
      priceTokens += 1;
    }
    const hasExplicitUnit = UNIT_ALIASES[tokens.at(-1)?.toLowerCase().replace(/[^a-z]/g, "") || ""]
      && /^\d+(?:[.,]\d+)?$/.test(tokens.at(-2) || "");
    const hasQuantityOnly = tokens.length >= 3 && /^\d{1,3}(?:[.,]\d{1,2})?$/.test(tokens.at(-1) || "");
    if (!priceTokens && !hasExplicitUnit && !hasQuantityOnly) continue;
    if (tokens.at(-1)?.toLowerCase() === "rp") tokens.pop();

    let unit = "";
    let quantity = "";
    const last = tokens.at(-1)?.toLowerCase().replace(/[^a-z]/g, "") || "";
    if (UNIT_ALIASES[last] && /^\d+(?:[.,]\d+)?$/.test(tokens.at(-2) || "")) {
      unit = UNIT_ALIASES[last];
      quantity = tokens.at(-2).replace(",", ".");
      tokens.splice(-2);
    } else if (/^\d+(?:[.,]\d+)?$/.test(tokens.at(-1) || "")) {
      quantity = tokens.pop().replace(",", ".");
    }

    const name = tidyName(tokens.join(" ").replace(/^[^A-Za-z]+|[^A-Za-z0-9)]+$/g, "").trim());
    if (name.length < 3 || !/[A-Za-z]{2}/.test(name) || /^\d/.test(name)) continue;
    result.push({ rawLine: line, name, quantity, unit });
    if (result.length >= 30) break;
  }
  return result;
}

// Merapikan nama barang: buang ukuran kemasan di ujung (600ML, 48G, 250) lalu ubah ke Title Case.
function tidyName(raw) {
  const words = raw.split(" ").filter(Boolean);
  while (words.length > 1 && SIZE_TOKEN.test(words.at(-1))) words.pop();
  return words.map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase()).join(" ");
}
