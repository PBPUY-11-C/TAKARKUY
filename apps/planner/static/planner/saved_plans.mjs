import { request } from "./api.mjs";
import { visit } from "./navigation.mjs";

// Menambah atau mengurangi angka jumlah rencana tersimpan di semua penghitung, minimal 0.
function changeSavedCount(delta) {
  document.querySelectorAll("[data-saved-count]").forEach((counter) => {
    counter.textContent = String(Math.max(0, Number(counter.textContent) + delta));
  });
}

// Baris pengganti saat daftar "Rencana Saya" kosong setelah rencana terakhir dihapus.
function emptySavedRow() {
  const row = document.createElement("li");
  row.className = "muted empty-state";
  row.textContent = "Belum ada rencana tersimpan. Buat rencana, lalu tekan Simpan Rencana.";
  return row;
}

// Menyimpan draft ke "Rencana Saya" dan menghapus rencana secara optimistis, dikembalikan jika server menolak.
export function initSavedPlans() {
  const feedback = document.getElementById("plan-feedback");

  document.querySelectorAll("[data-save-plan]").forEach((form) => form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const replaceOriginal = event.submitter?.name === "replace_original";
    if (replaceOriginal) {
      const ok = globalThis.TakarKuy?.confirm
        ? await globalThis.TakarKuy.confirm({
            title: "Ganti rencana asal?",
            body: "Isi rencana asal akan diganti dengan draft ini.",
            confirmLabel: "Ganti",
          })
        : false;
      if (!ok) return;
    }
    const buttons = [...form.querySelectorAll('button[type="submit"]')];
    const status = form.querySelector(".status");
    const title = form.querySelector('[name="title"]');
    const error = form.querySelector("[data-save-error]");
    const before = status?.textContent;
    buttons.forEach((button) => { button.disabled = true; });
    if (status) status.textContent = "· Menyimpan…";
    title?.removeAttribute("aria-invalid");
    if (error) error.hidden = true;
    try {
      const values = new FormData(form);
      const data = await request(form.dataset.url, { version: Number(form.dataset.version),
        title: values.get("title"), starts_on: values.get("starts_on") || null, replace_original: replaceOriginal });
      await visit(data.url, "Rencana tersimpan.");
    } catch (failure) {
      if (status) status.textContent = before;
      if (error) { error.textContent = failure.message; error.hidden = false; }
      if (!title?.value.trim()) { title?.setAttribute("aria-invalid", "true"); title?.focus(); }
      globalThis.TakarKuy?.toast(failure.message, "error");
    }
    finally { buttons.forEach((button) => { button.disabled = false; }); }
  }));

  document.querySelectorAll("[data-delete-plan]").forEach((button) => button.addEventListener("click", async () => {
    const ok = globalThis.TakarKuy?.confirm
      ? await globalThis.TakarKuy.confirm({
          title: "Hapus rencana makan?",
          body: `Rencana “${button.dataset.title}” akan dihapus. Stok pantry tidak berubah.`,
          confirmLabel: "Hapus",
          danger: true,
        })
      : false;
    if (!ok) return;
    const row = button.closest("li");
    const list = row.parentElement;
    const next = row.nextSibling;
    const message = `Rencana “${button.dataset.title}” dihapus.`;
    row.remove();
    changeSavedCount(-1);
    try {
      const data = await request(button.dataset.url, { version: Number(button.dataset.version) });
      if (document.querySelector('.planner-form [name="plan_id"]')?.value === button.dataset.planId) {
        await visit(data.url, message);
        return;
      }
      if (!list.querySelector("[data-delete-plan]")) list.append(emptySavedRow());
      feedback.textContent = message;
      globalThis.TakarKuy?.toast(message);
    } catch (error) {
      list.insertBefore(row, next);
      changeSavedCount(1);
      feedback.textContent = error.message;
      globalThis.TakarKuy?.toast(error.message, "error");
    }
  }));
}
