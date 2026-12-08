import { needsGeminiFallback, parseReceiptText } from "./receipt_parser.mjs";
import { storagePreview } from "./storage_preview.mjs";
import { createActionKeyStore, locationExpiry, isAISuggestion, correctionConsent } from "./batch_actions.mjs";

const fileInput = document.getElementById("receipt-file");
const preview = document.getElementById("receipt-preview");
const receiptName = document.getElementById("receipt-name");
const receiptCount = document.getElementById("receipt-count");
const scanProgress = document.getElementById("scan-progress");
const scanFeedback = document.getElementById("scan-feedback");
const receiptDate = document.getElementById("receipt-date");
const draftEmpty = document.getElementById("draft-empty");
const draftTableWrap = document.getElementById("draft-table-wrap");
const draftRows = document.getElementById("draft-rows");
const draftCount = document.getElementById("draft-count");
const saveDraftButton = document.getElementById("save-draft");
const manualForm = document.getElementById("manual-form");
const manualFeedback = document.getElementById("manual-feedback");
const csrfToken = document.querySelector('[name="csrfmiddlewaretoken"]').value;
const geminiFallbackEnabled = fileInput.dataset.geminiFallback === "true";
let previewUrl = null;
let workerPromise = null;
let hasUploaded = false;
let scanVersion = 0;

// Menampilkan pesan status di elemen; class "error" dipasang bila isError true.
function feedback(element, message, isError = false) {
  element.textContent = message;
  element.classList.toggle("error", isError);
}

// Mengambil semua baris draft hasil struk yang sedang tampil di tabel.
function draftElements() {
  return [...draftRows.querySelectorAll("tr[data-draft]")];
}

// Memperbarui jumlah draft dan menampilkan tabel atau state kosong sesuai sudah unggah atau belum.
function refreshDraftCount() {
  const count = draftElements().length;
  draftCount.textContent = `${count} bahan`;
  receiptCount.textContent = `${count} bahan terdeteksi`;
  draftTableWrap.hidden = !count;
  draftEmpty.hidden = !!count;
  saveDraftButton.disabled = count === 0;
  draftEmpty.querySelector("p").textContent = hasUploaded
    ? "Belum ada bahan yang terdeteksi. Kamu bisa tambah baris secara manual."
    : "Belum ada struk yang diunggah. Unggah struk untuk mendeteksi bahan makanan secara otomatis.";
}

// Membungkus kontrol form dalam sel <td> baru lalu menambahkannya ke baris.
function addControlCell(row, control) {
  const cell = document.createElement("td");
  cell.append(control);
  row.append(cell);
}

// Menambah input wajib ke baris draft; field angka diberi min/step, nama dibatasi 255 karakter.
function addInput(row, field, type, value, label) {
  const input = document.createElement("input");
  input.dataset.field = field;
  input.type = type;
  input.value = value || "";
  input.required = true;
  input.setAttribute("aria-label", label);
  if (type === "number") {
    input.min = field === "shelf_life_days" ? "1" : "0.001";
    input.step = field === "shelf_life_days" ? "1" : "0.001";
    if (field === "shelf_life_days") input.max = "3650";
  }
  if (field === "name") input.maxLength = 255;
  addControlCell(row, input);
}

// Menambah select wajib ke baris draft dengan opsi disalin dari elemen sourceId di template.
function addSelect(row, field, sourceId, value, label) {
  const source = document.getElementById(sourceId);
  const select = document.createElement("select");
  select.dataset.field = field;
  select.required = true;
  select.setAttribute("aria-label", label);
  for (const option of source.options) select.append(option.cloneNode(true));
  select.value = value || "";
  addControlCell(row, select);
}

// Membuat baris draft (nama, jumlah, satuan, hapus); mengedit nama membuang saran dan kode bahan.
function addDraftRow(item = {}) {
  const row = document.createElement("tr");
  row.dataset.draft = "";
  row.dataset.originalName = item.raw || item.name || "";
  if (item.rawLine) row.title = `Teks struk: ${item.rawLine}`;
  addInput(row, "name", "text", item.name, "Nama bahan");
  const nameInput = row.querySelector('[data-field="name"]');
  const suggestion = document.createElement("div");
  suggestion.className = "name-suggestion";
  suggestion.hidden = true;
  nameInput.parentElement.append(suggestion);
  const confirmation = document.createElement("label");
  confirmation.className = "name-suggestion";
  confirmation.hidden = true;
  const accepted = document.createElement("input");
  accepted.type = "checkbox";
  accepted.className = "confirm-name";
  confirmation.append(accepted, document.createTextNode(" Nama ini sudah saya periksa (opsional)"));
  nameInput.parentElement.append(confirmation);
  if (item.method === "ai_foto_perlu_periksa") {
    if (item.ingredient_code) row.dataset.ingredientCode = item.ingredient_code;
    row.dataset.suggestionMethod = item.method;
    suggestion.textContent = `Dibaca dengan AI dari “${row.dataset.originalName}”. Periksa dan ubah jika keliru.`;
    suggestion.hidden = false;
    confirmation.hidden = false;
  }
  nameInput.addEventListener("input", () => {
    row.dataset.userEdited = "true";
    delete row.dataset.ingredientCode;
    delete row.dataset.location;
    delete row.dataset.minDays;
    suggestion.hidden = true;
    accepted.checked = false;
    confirmation.hidden = true;
  });
  addInput(row, "quantity", "number", item.quantity, "Jumlah bahan");
  addSelect(row, "unit", "ocr-unit-options", item.unit, "Satuan bahan");
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "remove-row";
  remove.textContent = "Hapus";
  remove.setAttribute("aria-label", `Hapus baris ${item.name || "bahan"}`);
  remove.addEventListener("click", () => {
    row.remove();
    refreshDraftCount();
  });
  addControlCell(row, remove);
  draftRows.append(row);
  refreshDraftCount();
  return row;
}

// Meminta saran nama katalog ke server dan menerapkannya hanya ke baris yang belum diedit pengguna.
// Hasil scan lama (version berbeda) diabaikan; error jaringan didiamkan.
async function suggestRows(rows, version, allowLLM = true) {
  const draft = draftElements();
  try {
    const response = await fetch("/pantry/suggestions/", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
      credentials: "same-origin",
      body: JSON.stringify({ names: rows.map((row) => row.raw || row.name), allow_llm: allowLLM }),
    });
    if (!response.ok) return;
    const data = await response.json();
    if (version !== scanVersion) return;
    data.suggestions.forEach((result, index) => {
      const row = draft[index];
      if (!row || !row.isConnected || !result.suggested_name || row.dataset.originalName !== result.raw_name) return;
      const nameInput = row.querySelector('[data-field="name"]');
      if (row.dataset.userEdited || nameInput.value !== result.raw_name) return;
      const box = row.querySelector(".name-suggestion");
      const details = result.storage
        ? ` · ${result.storage.location === "chiller" ? "Kulkas" : "Suhu ruang"} · referensi ${result.storage.min_days}–${result.storage.max_days} hari sejak ${result.storage.starting_event === "mulai_disimpan" ? "mulai disimpan" : "dibeli"}`
        : " · acuan masa simpan suhu ruang belum tersedia";
      nameInput.value = result.suggested_name;
      row.dataset.ingredientCode = result.ingredient_code;
      row.dataset.suggestionMethod = result.method;
      const aiLabel = isAISuggestion(result.method) ? " dengan AI" : "";
      box.textContent = result.raw_name === result.suggested_name
        ? `Cocok dengan katalog${aiLabel}${details}`
        : `Diperbaiki otomatis${aiLabel} dari “${result.raw_name}”${details}. Periksa dan ubah jika keliru.`;
      box.hidden = false;
      row.querySelector(".confirm-name").parentElement.hidden = false;
    });
  } catch (_) {
  }
}

// Mengganti isi draft dengan rows; saran nama diminta kecuali hasil foto AI sudah berhasil.
function showDraftItems(rows, {photoAttempted = false, photoSucceeded = false} = {}) {
  draftRows.replaceChildren();
  rows.forEach(addDraftRow);
  if (rows.length && !photoSucceeded) suggestRows(rows, scanVersion, !photoAttempted);
  refreshDraftCount();
  return rows.length;
}

// Mengirim foto struk ke endpoint OCR cadangan Gemini, mengembalikan item; gagal melempar Error.
async function readWithGemini(file) {
  const form = new FormData();
  form.append("image", file);
  const response = await fetch("/pantry/ocr-fallback/", {
    method: "POST",
    headers: { "X-CSRFToken": csrfToken },
    credentials: "same-origin",
    body: form,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Pemindaian cadangan gagal.");
  if (!Array.isArray(data.items)) throw new Error("Hasil pemindaian cadangan tidak valid.");
  return data.items;
}

// Memperbesar foto kecil (lebar < 600 px) atau saat enhance: grayscale, kontras naik, margin putih.
// Bila browser tidak mendukung atau gagal, file asli dipakai apa adanya.
async function prepareReceiptImage(file, enhance = false) {
  if (typeof createImageBitmap !== "function") return { image: file, width: null };
  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
    const widthBefore = bitmap.width;
    if (!enhance && widthBefore >= 600) return { image: file, width: widthBefore };
    const scale = Math.max(1, Math.min(1400 / bitmap.width, 6000 / bitmap.height, 6));
    const width = Math.round(bitmap.width * scale);
    const height = Math.round(bitmap.height * scale);
    const canvas = document.createElement("canvas");
    canvas.width = width + 32;
    canvas.height = height + 32;
    const context = canvas.getContext("2d");
    if (!context) return { image: file, width: widthBefore };
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    context.filter = "grayscale(1) contrast(1.3)";
    context.drawImage(bitmap, 16, 16, width, height);
    const enlarged = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    return { image: enlarged || file, width: widthBefore };
  } catch (_) {
    return { image: file, width: bitmap?.width || null };
  } finally {
    bitmap?.close();
  }
}

// Membuat worker Tesseract (ind+eng) sekali lalu dipakai ulang; promise direset bila gagal dibuat.
async function getWorker() {
  if (!window.Tesseract) throw new Error("Pustaka OCR gagal dimuat. Periksa koneksi internet lalu muat ulang halaman.");
  if (!workerPromise) {
    workerPromise = window.Tesseract.createWorker(["ind", "eng"], 1, {
      logger: (event) => {
        if (event.status === "recognizing text") {
          scanProgress.textContent = `Memindai struk… ${Math.round((event.progress || 0) * 100)}%`;
        }
      },
    }).catch((error) => {
      workerPromise = null;
      throw error;
    });
  }
  return workerPromise;
}

fileInput.addEventListener("change", async () => {
  const file = fileInput.files?.[0];
  if (!file) return;
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 10 * 1024 * 1024) {
    feedback(scanFeedback, "Pilih gambar JPG, PNG, atau WebP berukuran maksimal 10 MB.", true);
    return;
  }
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = URL.createObjectURL(file);
  preview.src = previewUrl;
  preview.hidden = false;
  receiptName.textContent = `Struk: ${file.name}`;
  scanVersion += 1;
  hasUploaded = true;
  draftRows.replaceChildren();
  refreshDraftCount();
  feedback(scanFeedback, "Menyiapkan pemindaian…");
  scanProgress.textContent = "Memuat mesin OCR…";
  fileInput.disabled = true;
  try {
    const prepared = await prepareReceiptImage(file);
    let rawText = "";
    let confidence = null;
    let ocrError = null;
    try {
      const worker = await getWorker();
      const result = await worker.recognize(prepared.image);
      rawText = result.data.text || "";
      confidence = result.data.confidence;
      let parsedCount = parseReceiptText(rawText).length;
      if (parsedCount < 2 || needsGeminiFallback(confidence, parsedCount)) {
        const retryImage = prepared.image === file
          ? (await prepareReceiptImage(file, true)).image
          : file;
        if (retryImage !== prepared.image) {
          try {
            scanProgress.textContent = "Mencoba pembacaan kedua…";
            const retry = await worker.recognize(retryImage);
            const retryText = retry.data.text || "";
            const retryCount = parseReceiptText(retryText).length;
            const retryConfidence = retry.data.confidence;
            if (retryCount > parsedCount || (retryCount === parsedCount && Number.isFinite(retryConfidence)
              && (!Number.isFinite(confidence) || retryConfidence > confidence))) {
              rawText = retryText;
              parsedCount = retryCount;
              confidence = retryConfidence;
            }
          } catch (_) {
          }
        }
      }
    } catch (error) {
      ocrError = error;
    }
    let rows = parseReceiptText(rawText);
    let usedGemini = false;
    let photoAttempted = false;
    let fallbackEmpty = false;
    let fallbackError = null;
    if (geminiFallbackEnabled && (ocrError || needsGeminiFallback(confidence, rows.length))) {
      photoAttempted = true;
      scanProgress.textContent = "Mencoba pembacaan cadangan dengan AI…";
      try {
        const aiRows = await readWithGemini(file);
        if (aiRows.length) {
          rows = aiRows;
          usedGemini = true;
        } else {
          fallbackEmpty = true;
        }
      } catch (error) {
        fallbackError = error;
      }
    }
    if (ocrError && !usedGemini) throw ocrError;
    const found = showDraftItems(rows, {photoAttempted, photoSucceeded: usedGemini});
    if (usedGemini) {
      feedback(scanFeedback, `${found} calon bahan dibaca ulang dengan AI. Periksa nama, jumlah, dan satuannya sebelum menyimpan.`);
    } else if (fallbackError) {
      feedback(scanFeedback, `${fallbackError.message} ${found ? `${found} hasil OCR awal masih tersedia untuk diperiksa.` : "Tambahkan baris manual atau coba foto lain."}`, !found);
    } else if (fallbackEmpty) {
      feedback(scanFeedback, found
        ? `AI belum menemukan bahan tambahan; ${found} hasil OCR awal masih tersedia untuk diperiksa.`
        : "OCR dan AI belum menemukan bahan. Coba foto lain atau tambah baris manual.", !found);
    } else if (Number.isFinite(confidence) && confidence < 80 && found) {
      feedback(scanFeedback, `Pembacaan struk kurang yakin (${Math.round(confidence)}%). Periksa ${found} calon bahan dengan teliti.`);
    } else if (prepared.width && prepared.width < 600) {
      feedback(scanFeedback, found
        ? `Foto kecil (${prepared.width} piksel) telah dipindai; ${found} calon bahan ditemukan. Periksa nama, jumlah, dan satuannya.`
        : rawText.trim()
          ? `Sebagian teks terbaca, tetapi barang belum dikenali. Lebar foto hanya ${prepared.width} piksel; coba foto asli yang lebih tajam.`
          : `Teks belum terbaca dari foto ${prepared.width} piksel. Gunakan foto asli, bukan gambar pratinjau kecil.`,
      !found);
    } else if (!found) {
      feedback(scanFeedback, rawText.trim()
        ? "Teks struk terbaca, tetapi baris barang belum dikenali. Coba foto yang lebih terang dan lurus."
        : "Teks struk belum terbaca. Coba foto yang lebih terang, fokus, dan memenuhi bingkai.", true);
    } else {
      feedback(scanFeedback, `${found} calon bahan ditemukan. Periksa dan koreksi baris yang keliru.`);
    }
    scanProgress.textContent = "Pemindaian selesai. Tidak ada item yang disimpan otomatis.";
  } catch (error) {
    feedback(scanFeedback, `Pemindaian gagal: ${error.message}. Kamu masih bisa menambah baris secara manual.`, true);
    scanProgress.textContent = "Pemindaian belum berhasil.";
  } finally {
    fileInput.disabled = false;
    fileInput.value = "";
  }
});

document.getElementById("add-draft-row").addEventListener("click", () => {
  const row = addDraftRow();
  row.querySelector('[data-field="name"]').focus();
});

const actionKey = createActionKeyStore();

// Menyimpan item ke server dengan operation_key idempoten; melempar error validasi pertama.
async function saveItems(items, source) {
  const response = await fetch("/pantry/items/", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
    credentials: "same-origin",
    body: JSON.stringify({ source, items, operation_key: actionKey(`create-${source}`, {source, items}) }),
  });
  const data = await response.json().catch(() => {
    throw new Error("Ada kendala di sistem kami. Muat ulang halaman lalu coba lagi, ya.");
  });
  if (!response.ok) {
    const firstRow = Object.values(data.rows || {})[0] || {};
    const firstFieldErrors = Object.values(firstRow)[0] || [];
    throw new Error(firstFieldErrors[0]?.message || data.error || "Bahan gagal disimpan. Coba lagi, ya.");
  }
  return data;
}

saveDraftButton.addEventListener("click", async () => {
  const rows = draftElements();
  if (!rows.length) {
    feedback(scanFeedback, "Belum ada bahan untuk disimpan.", true);
    window.TakarKuy?.toast("Belum ada bahan untuk disimpan.", "error");
    return;
  }
  for (const row of rows) {
    const invalid = [...row.querySelectorAll("input, select")].find((control) => !control.checkValidity());
    if (invalid) {
      invalid.reportValidity();
      feedback(scanFeedback, "Lengkapi nama, jumlah, dan satuan setiap baris.", true);
      return;
    }
  }
  const items = rows.map((row) => Object.fromEntries(
    [...row.querySelectorAll("[data-field]")].map((control) => [control.dataset.field, control.value])
  ));
  if (receiptDate.value && !receiptDate.checkValidity()) {
    receiptDate.reportValidity();
    return;
  }
  items.forEach((item, index) => {
    const row = rows[index];
    item.original_name = row.dataset.originalName || "";
    Object.assign(item, correctionConsent(row.dataset, row.querySelector(".confirm-name")?.checked));
    if (row.dataset.ingredientCode) {
      item.ingredient_code = row.dataset.ingredientCode;
    }
    if (receiptDate.value) item.starting_on = receiptDate.value;
  });
  saveDraftButton.disabled = true;
  feedback(scanFeedback, "Menyimpan stok…");
  try {
    await saveItems(items, "ocr");
    window.TakarKuy?.flash(`${items.length} bahan disimpan ke Pantry.`, "success");
    window.location.reload();
  } catch (error) {
    feedback(scanFeedback, error.message, true);
    window.TakarKuy?.toast(error.message, "error");
    saveDraftButton.disabled = false;
  }
});

const MANUAL_FIELD_MESSAGES = {
  name: "Nama bahan wajib diisi.",
  category: "Pilih kategori bahan.",
  quantity: "Jumlah harus lebih dari 0.",
  unit: "Pilih satuan bahan.",
};

function clearManualErrors() {
  manualForm.querySelectorAll(".is-invalid").forEach((el) => el.classList.remove("is-invalid"));
  manualForm.querySelectorAll(".field-error").forEach((el) => el.remove());
}

function validateManualForm() {
  clearManualErrors();
  let firstInvalid = null;
  for (const field of manualForm.querySelectorAll("input[required], select[required]")) {
    const val = field.value.trim();
    const invalid = !val || (field.type === "number" && !(Number(val) > 0));
    if (invalid) {
      field.classList.add("is-invalid");
      const err = document.createElement("p");
      err.className = "field-error";
      err.textContent = MANUAL_FIELD_MESSAGES[field.name] || "Isian ini wajib diisi.";
      field.closest(".field")?.append(err);
      if (!firstInvalid) firstInvalid = field;
    }
  }
  if (firstInvalid) {
    firstInvalid.focus();
    return false;
  }
  return true;
}

manualForm.addEventListener("input", (event) => {
  const target = event.target;
  if (!target.classList?.contains("is-invalid")) return;
  target.classList.remove("is-invalid");
  target.closest(".field")?.querySelector(".field-error")?.remove();
});

manualForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!validateManualForm()) return;
  const item = Object.fromEntries(new FormData(manualForm).entries());
  delete item.csrfmiddlewaretoken;
  const submit = manualForm.querySelector('button[type="submit"]');
  submit.disabled = true;
  feedback(manualFeedback, "Menyimpan stok…");
  try {
    await saveItems([item], "manual");
    window.TakarKuy?.flash(`${item.name} disimpan ke Pantry.`, "success");
    window.location.reload();
  } catch (error) {
    feedback(manualFeedback, error.message, true);
    window.TakarKuy?.toast(error.message, "error");
    submit.disabled = false;
  }
});

const MS_PER_DAY = 86400000;
const dateFormat = new Intl.DateTimeFormat("id-ID", { day: "numeric", month: "short", year: "numeric" });

// Mengubah string YYYY-MM-DD menjadi Date waktu lokal; format lain menghasilkan null.
function parseIsoDate(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
  return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
}

// Menentukan warna dan label badge kedaluwarsa: lewat (bad), 0 s.d. 3 hari (warn), sisanya ok.
function expiryBadge(value) {
  const target = parseIsoDate(value);
  if (!target) return { tone: "unknown", label: "Tanpa tanggal" };
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const days = Math.round((target - today) / MS_PER_DAY);
  if (days < 0) return { tone: "bad", label: "Kedaluwarsa" };
  if (days === 0) return { tone: "warn", label: "Hari ini" };
  if (days <= 3) return { tone: "warn", label: `${days} hari lagi` };
  return { tone: "ok", label: `Segar · ${days} hari` };
}

// Teks label opsi yang sedang dipilih pada select, atau string kosong.
function selectedText(select) {
  return select.selectedOptions?.[0]?.textContent?.trim() || "";
}

// Menyalin nilai form edit ke ringkasan baris stok: nama, kategori, jumlah, lokasi, badge, tanggal.
function refreshSummary(row) {
  // Pintasan querySelector di dalam baris ini.
  const get = (selector) => row.querySelector(selector);
  const name = get("[data-edit-name]").value.trim();
  get("[data-sum-name]").textContent = name;
  get(".delete-pantry-item").dataset.itemName = name;

  const category = get("[data-edit-category]");
  const categoryLabel = category.value ? selectedText(category) : "";
  const categoryNode = get("[data-sum-category]");
  categoryNode.textContent = categoryLabel;
  categoryNode.hidden = !categoryLabel;

  const rawQuantity = get("[data-edit-quantity]").value;
  const quantity = Number(String(rawQuantity).replace(",", "."));
  const quantityText = rawQuantity !== "" && Number.isFinite(quantity)
    ? quantity.toLocaleString("id-ID", { maximumFractionDigits: 3 })
    : rawQuantity;
  const unit = get("[data-edit-unit]").value;
  get("[data-sum-qty]").textContent = `${quantityText} ${unit === "pack" ? "bungkus" : unit}`.trim();
  get("[data-sum-location]").textContent = selectedText(get("[data-pantry-location]"));

  const expiry = get("[data-pantry-expiry]").value;
  const badge = expiryBadge(expiry);
  const badgeNode = get("[data-sum-badge]");
  badgeNode.className = `exp-badge ${badge.tone}`;
  badgeNode.textContent = badge.label;
  row.dataset.tone = badge.tone;
  const dateNode = get("[data-sum-date]");
  const date = parseIsoDate(expiry);
  dateNode.textContent = date ? dateFormat.format(date) : "";
  dateNode.hidden = !date;
}

const pantryStorage = JSON.parse(document.getElementById("pantry-storage-data").textContent);
document.querySelectorAll("[data-pantry-item]").forEach((row) => {
  const button = row.querySelector(".save-pantry-details");
  const deleteButton = row.querySelector(".delete-pantry-item");
  const rowFeedback = row.querySelector(".row-feedback");
  const locationInput = row.querySelector("[data-pantry-location]");
  const expiryInput = row.querySelector("[data-pantry-expiry]");
  const storageFeedback = row.querySelector("[data-storage-feedback]");
  const sourceInput = row.querySelector("[data-expiry-source]");
  let expiryMode = "";
  const panel = row.querySelector(".pantry-edit");
  const toggle = row.querySelector(".pantry-edit-toggle");
  const cancelButton = row.querySelector(".cancel-pantry-edit");
  const summaryFeedback = row.querySelector("[data-summary-feedback]");
  // Semua input dan select di panel edit, dipakai untuk snapshot dan pemulihan nilai.
  const editControls = () => [...panel.querySelectorAll("input, select")];
  let snapshot = null;
  let storageSnapshot = "";
  refreshSummary(row);
  // Membuka atau menutup panel edit sekaligus memperbarui aria-expanded dan label tombol.
  function setPanel(open) {
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "Tutup" : "Ubah";
    syncStepper();
  }
  // Stepper +/- memakai simpan yang sama; dimatikan saat panel edit terbuka agar isian setengah jadi tidak ikut tersimpan.
  const stepButtons = [...row.querySelectorAll("[data-qty-step]")];
  const quantityInput = row.querySelector("[data-edit-quantity]");
  const stepSize = () => (["g", "ml"].includes(row.querySelector("[data-edit-unit]").value) ? 50 : 1);
  const currentQuantity = () => Number(String(quantityInput.value).replace(",", "."));
  function syncStepper() {
    stepButtons.forEach((stepButton) => {
      stepButton.disabled = !panel.hidden || (stepButton.dataset.qtyStep === "-1" && !(currentQuantity() - stepSize() > 0));
    });
  }
  // Menyimpan snapshot nilai form agar bisa dibatalkan, lalu membuka panel dan fokus ke nama.
  function openEdit() {
    snapshot = editControls().map((control) => control.value);
    storageSnapshot = storageFeedback.textContent;
    feedback(rowFeedback, "");
    setPanel(true);
    row.querySelector("[data-edit-name]").focus();
  }
    // Mengembalikan nilai form dari snapshot, mereset mode kedaluwarsa, lalu menutup panel.
    function cancelEdit() {
    if (snapshot) editControls().forEach((control, index) => { control.value = snapshot[index]; });
    expiryMode = "";
    renamed = false;
    storageFeedback.textContent = storageSnapshot;
    feedback(rowFeedback, "");
    setPanel(false);
    toggle.focus();
  }
  toggle.addEventListener("click", () => (panel.hidden ? openEdit() : cancelEdit()));
  cancelButton.addEventListener("click", cancelEdit);
  locationInput.addEventListener("change", () => {
    const estimate = storagePreview(pantryStorage[row.dataset.pantryItem], locationInput.value);
    const change = locationExpiry(sourceInput.value, expiryInput.value, estimate);
    expiryMode = change.mode;
    expiryInput.value = change.date;
    storageFeedback.textContent = estimate.message;
    feedback(rowFeedback, "Perkiraan diperbarui. Tekan Simpan untuk menyimpan perubahan.");
  });
  expiryInput.addEventListener("input", () => {
    expiryMode = "manual";
    if (sourceInput.value !== "label") sourceInput.value = "manual";
    storageFeedback.textContent = "Tanggal diisi manual; utamakan label kemasan.";
  });
  sourceInput.addEventListener("change", () => {
    expiryMode = sourceInput.value === "estimate" ? "auto" : "manual";
  });
  let renamed = false;
  row.querySelector("[data-edit-name]").addEventListener("input", () => {
    renamed = true;
    row.querySelector("[data-edit-ingredient]").value = "";
  });
  row.querySelector("[data-edit-ingredient]").addEventListener("change", () => {
    renamed = false;
  });
  async function saveDetails() {
    const location = locationInput.value;
    if (!expiryInput.checkValidity()) {
      expiryInput.reportValidity();
      return;
    }
    button.disabled = true;
    locationInput.disabled = true;
    expiryInput.disabled = true;
    feedback(rowFeedback, "Menyimpan…");
    const changes = {
      location, estimated_expires_on: expiryInput.value, expiry_mode: expiryMode,
      expiry_source: sourceInput.value, version: Number(row.dataset.version),
      name: row.querySelector("[data-edit-name]").value,
      quantity: row.querySelector("[data-edit-quantity]").value,
      unit: row.querySelector("[data-edit-unit]").value,
      category: row.querySelector("[data-edit-category]").value,
      ingredient_code: row.querySelector("[data-edit-ingredient]").value,
      pack_weight_g: row.querySelector("[data-edit-weight]").value,
    };
    if (renamed && !changes.ingredient_code) delete changes.ingredient_code;
    try {
      const response = await fetch(`/pantry/items/${row.dataset.pantryItem}/`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
        credentials: "same-origin",
        body: JSON.stringify({ ...changes, operation_key: actionKey(`edit-${row.dataset.pantryItem}`, changes) }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Perubahan gagal disimpan. Coba lagi, ya.");
      row.dataset.version = data.version;
      sourceInput.value = data.expiry_source;
      locationInput.value = data.location;
      expiryInput.value = data.estimated_expires_on;
      storageFeedback.textContent = data.message;
      expiryMode = "";
      feedback(rowFeedback, "");
      refreshSummary(row);
      setPanel(false);
      updateStockView();
      toggle.focus();
      feedback(summaryFeedback, "Tersimpan");
      setTimeout(() => feedback(summaryFeedback, ""), 4000);
    } catch (error) {
      feedback(rowFeedback, error.message || "Perubahan gagal disimpan. Coba lagi, ya.", true);
    } finally {
      button.disabled = false;
      locationInput.disabled = false;
      expiryInput.disabled = false;
      syncStepper();
    }
  }
  button.addEventListener("click", saveDetails);
  stepButtons.forEach((stepButton) => stepButton.addEventListener("click", async () => {
    if (!panel.hidden || button.disabled) return;
    const before = quantityInput.value;
    const next = Math.round((currentQuantity() + Number(stepButton.dataset.qtyStep) * stepSize()) * 1000) / 1000;
    if (!(next > 0)) return;
    quantityInput.value = String(next);
    const version = row.dataset.version;
    stepButtons.forEach((other) => { other.disabled = true; });
    await saveDetails();
    if (row.dataset.version === version) {
      quantityInput.value = before;
      feedback(summaryFeedback, rowFeedback.textContent || "Jumlah gagal disimpan.", true);
      window.TakarKuy?.toast(rowFeedback.textContent || "Jumlah gagal disimpan.", "error");
    }
    updateStockView();
    syncStepper();
    stepButton.focus?.();
  }));
  syncStepper();
  row.querySelector(".pantry-history").addEventListener("click", async () => {
    const output = row.querySelector("[data-history-output]");
    try {
      const response = await fetch(`/pantry/items/${row.dataset.pantryItem}/movements/`, {credentials: "same-origin"});
      const data = await response.json();
      if (!response.ok) throw new Error("Riwayat tidak tersedia.");
      output.replaceChildren(...data.movements.map((entry) => {
        const line = document.createElement("p");
        line.textContent = `${new Date(entry.created_at).toLocaleString("id-ID")} · ${entry.kind}: ${entry.before} → ${entry.after}`;
        return line;
      }));
      output.hidden = !output.hidden;
    } catch (error) { feedback(rowFeedback, error.message, true); }
  });
  deleteButton.addEventListener("click", async () => {
    const confirmed = window.TakarKuy?.confirm
      ? await window.TakarKuy.confirm({
          title: "Hapus stok Pantry?",
          body: `${deleteButton.dataset.itemName} akan dihapus dari daftar stok kamu.`,
          confirmLabel: "Hapus",
          danger: true,
        })
      : false;
    if (!confirmed) return;
    deleteButton.disabled = true;
    feedback(rowFeedback, "Menghapus…");
    try {
      const response = await fetch(`/pantry/items/${row.dataset.pantryItem}/delete/`, {
        method: "DELETE",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
        credentials: "same-origin",
        body: JSON.stringify({ version: Number(row.dataset.version), operation_key: actionKey(`delete-${row.dataset.pantryItem}`, {version: Number(row.dataset.version)}) }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Bahan gagal dihapus. Coba lagi, ya.");
      row.remove();
      updateStockView();
      window.TakarKuy?.toast(`${deleteButton.dataset.itemName} dihapus dari Pantry.`, "success");
      if (!document.querySelector("[data-pantry-item]")) window.location.reload();
    } catch (error) {
      feedback(rowFeedback, error.message || "Bahan gagal dihapus. Coba lagi, ya.", true);
      window.TakarKuy?.toast(error.message || "Bahan gagal dihapus. Coba lagi, ya.", "error");
      deleteButton.disabled = false;
    }
  });
});

document.getElementById("stock-recipes-button").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const output = document.getElementById("stock-recipes-output");
  button.disabled = true;
  try {
    const servings = document.getElementById("stock-recipe-servings").value;
    const response = await fetch(`/pantry/recipes/?servings=${encodeURIComponent(servings)}`, {credentials: "same-origin"});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Tidak dapat membaca kecocokan stok.");
    if (!data.recipes.length) {
      const unconvertedRow = [...document.querySelectorAll("[data-pantry-item]")].find((row) => {
        const unit = row.querySelector('[data-edit="unit"]')?.value || "";
        const conv = row.querySelector('[data-edit="recipe_equivalent_quantity"]')?.value || "";
        return unit && !["g", "kg", "ml", "l"].includes(unit.toLowerCase()) && !conv;
      });
      if (unconvertedRow) {
        const name = unconvertedRow.querySelector(".c-name strong")?.textContent?.trim() || "Bahan ini";
        const unit = unconvertedRow.querySelector('[data-edit="unit"]')?.value || "satuan";
        const p = document.createElement("p");
        p.textContent = `${name} (${unit}) belum bisa dihitung karena beratnya belum diketahui. `;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "button secondary";
        btn.style.marginLeft = "6px";
        btn.textContent = `Isi berat per ${unit}`;
        btn.addEventListener("click", () => {
          const editBtn = unconvertedRow.querySelector(".edit-toggle, [data-edit-toggle]");
          if (editBtn) editBtn.click();
          const details = unconvertedRow.querySelector("details");
          if (details) details.open = true;
          const convInput = unconvertedRow.querySelector('[data-edit="recipe_equivalent_quantity"]');
          unconvertedRow.scrollIntoView({ behavior: "smooth", block: "center" });
          if (convInput) convInput.focus();
        });
        p.append(btn);
        output.replaceChildren(p);
      } else {
        output.textContent = "Belum ada menu yang cocok dengan stok saat ini. Coba tambah bahan atau lengkapi berat bahan di Pantry.";
      }
    }
    else output.replaceChildren(...data.recipes.map((recipe) => {
      const line = document.createElement("div");
      line.className = "stock-recipe-match";
      const link = document.createElement("a");
      const requestedServings = Number(data.servings || document.getElementById("stock-recipe-servings").value);
      const maxServings = Number(recipe.max_servings);
      const hasServingEstimate = Number.isInteger(maxServings);
      const targetServings = hasServingEstimate && maxServings > 0
        ? Math.min(requestedServings, maxServings)
        : requestedServings;
      link.href = `/recipes/?recipe=${encodeURIComponent(recipe.recipe_code)}`
        + (hasServingEstimate ? `&servings=${targetServings}` : "");
      link.textContent = `${recipe.name} · ${recipe.complete ? "Bahan cukup" : "Sebagian bahan tersedia"}${recipe.unknown_expiry ? " · tanggal stok belum diketahui" : ""}`;
      line.append(link);
      if (hasServingEstimate) {
        const portion = document.createElement("p");
        portion.className = recipe.max_servings > 0 && recipe.max_servings < requestedServings
          ? "stock-recipe-portion stock-recipe-portion-limited"
          : "stock-recipe-portion";
        if (recipe.max_servings < 1) {
          portion.textContent = "Stok belum cukup untuk 1 porsi.";
        } else if (recipe.max_servings < requestedServings) {
          portion.textContent = `Stok cukup untuk paling banyak ${recipe.max_servings} porsi. Tautan membuka resep dengan porsi tersebut.`;
        } else {
          portion.textContent = `Stok cukup untuk ${requestedServings} porsi${recipe.max_servings > requestedServings ? `; dapat dibuat hingga ${recipe.max_servings} porsi` : ""}.`;
        }
        line.append(portion);
      }
      // Menambah daftar bahan (terpenuhi/kurang, gram) ke kartu resep; daftar kosong dilewati.
      const appendIngredientGroup = (title, rows, className) => {
        if (!rows?.length) return;
        const group = document.createElement("section");
        group.className = `stock-recipe-ingredients ${className}`;
        const heading = document.createElement("strong");
        heading.textContent = title;
        const list = document.createElement("ul");
        for (const item of rows) {
          const entry = document.createElement("li");
          const grams = Number(item.grams);
          const amount = Number.isFinite(grams)
            ? grams.toLocaleString("id-ID", {maximumFractionDigits: 1})
            : item.grams;
          if (item.required_grams !== undefined) {
            const required = Number(item.required_grams);
            const requiredAmount = Number.isFinite(required)
              ? required.toLocaleString("id-ID", {maximumFractionDigits: 1})
              : item.required_grams;
            entry.textContent = `${item.name}: ${amount} g dari ${requiredAmount} g`;
          } else {
            entry.textContent = `${item.name}: kurang ${amount} g`;
          }
          list.append(entry);
        }
        group.append(heading, list);
        line.append(group);
      };
      appendIngredientGroup("Terpenuhi dari stok untuk porsi ini:", recipe.available, "available");
      appendIngredientGroup("Masih kurang untuk porsi ini:", recipe.missing_ingredients, "missing");
      return line;
    }));
  } catch (error) { output.textContent = error.message; }
  finally { button.disabled = false; }
});

window.addEventListener("pagehide", () => {
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  if (workerPromise) workerPromise.then((worker) => worker.terminate()).catch(() => {});
});

// initExpiryFilter: memasang filter stok per kedaluwarsa (semua, lewat, 7 hari, tanpa tanggal).
// Komentar ditaruh di luar IIFE karena tes JS mencari teks "(() => {" yang langsung diikuti fungsi.
(() => {
  function initExpiryFilter() {
    const filter = document.getElementById("expiry-filter");
    const result = document.getElementById("expiry-filter-result");

    if (!filter || !result) return;

    const items = [
      ...document.querySelectorAll(
        ".stock-table [data-pantry-item]"
      ),
    ];

    // Parse YYYY-MM-DD dan menolak tanggal tidak nyata (mis. 31 Februari) dengan null.
    function parseDate(value) {
      const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
      if (!match) return null;

      const [, y, m, d] = match;
      const date = new Date(Number(y), Number(m) - 1, Number(d));

      if (
        date.getFullYear() !== Number(y) ||
        date.getMonth() !== Number(m) - 1 ||
        date.getDate() !== Number(d)
      ) {
        return null;
      }

      return date;
    }

    // Menyembunyikan baris yang tidak cocok dengan filter dan menampilkan jumlah yang terlihat.
    function applyFilter() {
      const now = new Date();
      const today = new Date(
        now.getFullYear(),
        now.getMonth(),
        now.getDate()
      );
      const oneDay = 86400000;
      let visible = 0;

      items.forEach((item) => {
        const expiry = parseDate(item.dataset.expiryDate);
        let show = filter.value === "all";

        if (filter.value === "unknown") {
          show = expiry === null;
        } else if (expiry && filter.value !== "all") {
          const days = Math.round(
            (expiry.getTime() - today.getTime()) / oneDay
          );

          switch (filter.value) {
            case "expired":
              show = days < 0;
              break;
            case "next7":
              show = days >= 0 && days <= 7;
              break;
            default:
              show = false;
          }
        }

        item.hidden = !show;

        if (show) visible++;
      });

      result.textContent =
        `Menampilkan ${visible} dari ${items.length} bahan.`;
    }

    filter.addEventListener("change", applyFilter);
    applyFilter();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initExpiryFilter, {
      once: true,
    });
  } else {
    initExpiryFilter();
  }
})();

// Filter chip lokasi + pencarian nama (client-side) di atas filter kedaluwarsa; ikut menghitung badge hampir kedaluwarsa.
let activeLocation = "all";
function updateStockView() {
  const rows = [...document.querySelectorAll(".stock-table [data-pantry-item]")].filter((row) => row.isConnected !== false && !row.removed);
  const query = (document.getElementById("pantry-search")?.value || "").trim().toLowerCase();
  const counts = { all: rows.length };
  let visible = 0;
  let expiring = 0;
  rows.forEach((row) => {
    const location = row.querySelector("[data-pantry-location]")?.value || "";
    counts[location] = (counts[location] || 0) + 1;
    if (row.dataset.tone === "warn") expiring += 1;
    const name = (row.querySelector("[data-sum-name]")?.textContent || "").toLowerCase();
    const match = (activeLocation === "all" || location === activeLocation) && (!query || name.includes(query));
    row.classList?.toggle("is-filtered", !match);
    if (match && !row.hidden) visible += 1;
  });
  document.querySelectorAll("[data-location-filter]").forEach((chip) => {
    const count = chip.querySelector?.("[data-location-count]");
    if (count && chip.dataset?.locationFilter) count.textContent = String(counts[chip.dataset.locationFilter] || 0);
  });
  const badge = document.getElementById("pantry-expiring");
  if (badge) {
    badge.textContent = `${expiring} bahan hampir kedaluwarsa`;
    badge.hidden = !expiring;
  }
  const empty = document.getElementById("pantry-filter-empty");
  if (empty) empty.hidden = !rows.length || visible > 0;
  const result = document.getElementById("expiry-filter-result");
  if (result && rows.length) result.textContent = `Menampilkan ${visible} dari ${rows.length} bahan.`;
}

document.querySelectorAll("[data-location-filter]").forEach((chip) => {
  if (!chip.dataset?.locationFilter) return;
  chip.addEventListener("click", () => {
    activeLocation = chip.dataset.locationFilter;
    document.querySelectorAll("[data-location-filter]").forEach((other) => {
      other.setAttribute("aria-pressed", String(other === chip));
    });
    updateStockView();
  });
});
document.getElementById("pantry-search")?.addEventListener("input", updateStockView);
// Terdaftar setelah filter kedaluwarsa (IIFE di atas) sehingga hitungan akhir menggabungkan semua filter.
document.getElementById("expiry-filter")?.addEventListener("change", updateStockView);
updateStockView();

// Tombol "Tambah Bahan" membuka form manual dalam dialog.
const manualDialog = document.getElementById("manual-dialog");
if (manualDialog && typeof manualDialog.showModal === "function") {
  const manualOpener = document.getElementById("manual-open");
  manualOpener.addEventListener("click", () => {
    manualDialog.showModal();
    document.getElementById("ingredient-name").focus();
  });
  manualDialog.querySelectorAll("[data-dialog-close]").forEach((button) => button.addEventListener("click", () => manualDialog.close()));
  manualDialog.addEventListener("click", (event) => { if (event.target === manualDialog) manualDialog.close(); });
  manualDialog.addEventListener("close", () => manualOpener.focus());
}

// "Pindai Struk" (header) dan "Pilih Foto Struk Sekarang" (panduan) membuka pemilih foto; kartu pindai digulir ke layar.
const scanCard = document.getElementById("scan-card");
function pickReceipt() {
  scanCard?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  if (!fileInput.disabled) fileInput.click?.();
}
document.getElementById("pantry-scan-open")?.addEventListener("click", pickReceipt);
document.getElementById("receipt-guide-pick")?.addEventListener("click", pickReceipt);

// Seret-lepas foto struk ke zona unggah memakai alur change yang sama.
const dropZone = document.getElementById("receipt-drop");
if (dropZone && typeof DataTransfer !== "undefined") {
  ["dragenter", "dragover"].forEach((name) => dropZone.addEventListener(name, (event) => {
    event.preventDefault();
    dropZone.classList.add("is-over");
  }));
  ["dragleave", "drop"].forEach((name) => dropZone.addEventListener(name, () => dropZone.classList.remove("is-over")));
  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    const file = event.dataTransfer?.files?.[0];
    if (!file || fileInput.disabled) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    fileInput.files = transfer.files;
    fileInput.dispatchEvent(new Event("change"));
  });
}
