import { request } from "./api.mjs";
import { visit } from "./navigation.mjs";

// Memasukkan item daftar belanja yang dicentang ke Pantry setelah user membelinya.
export function initPantryPurchases() {
  const button = document.getElementById("add-to-pantry");
  if (!button) return;
  const feedback = document.getElementById("plan-feedback");
  button.addEventListener("click", async () => {
    const items = Array.from(document.querySelectorAll(".pantry-pick:checked")).map((box) => ({
      ingredient_code: box.dataset.ingredient,
      grams: Number(box.dataset.grams),
    }));
    if (!items.length) {
      feedback.textContent = "Centang minimal satu bahan yang sudah dibeli.";
      globalThis.TakarKuy?.toast(feedback.textContent, "error");
      return;
    }
    button.disabled = true;
    feedback.textContent = "Memasukkan belanjaan ke Pantry…";
    try {
      const body = await request(button.dataset.url, { version: Number(button.dataset.version), items });
      button.closest("dialog")?.close();
      await visit(window.location.href, `${body.saved} bahan masuk ke Pantry. Atur lokasi/tanggal di Pantry bila perlu.`);
    } catch (error) {
      feedback.textContent = error.message;
      globalThis.TakarKuy?.toast(error.message, "error");
      button.disabled = false;
    }
  });
}
