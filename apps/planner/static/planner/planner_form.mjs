import { canSwap, swap } from "./navigation.mjs";

// Submit form planner lewat swap agar tanpa reload; jika swap tidak bisa, form dikirim biasa.
function bindAsyncSubmit() {
  const plannerForm = document.querySelector(".planner-form");
  plannerForm?.addEventListener("submit", async (event) => {
    if (!canSwap()) return;
    event.preventDefault();
    const button = plannerForm.querySelector('[type="submit"]');
    button.disabled = true;
    button.textContent = "Menyusun…";
    const swapped = await swap(plannerForm.action, { method: "POST", body: new FormData(plannerForm) });
    if (!swapped) HTMLFormElement.prototype.submit.call(plannerForm);
  });
}

// Memasang format titik ribuan otomatis pada input rupiah.
function bindRupiahInputs() {
  document.querySelectorAll(".js-rupiah-input").forEach((input) => {
    // Menyisakan digit lalu menambah titik ribuan; input yang berisi koma dibiarkan apa adanya.
    const format = () => {
      if (input.value.includes(",")) return;
      input.value = input.value.replace(/\D/g, "").replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    };
    input.addEventListener("input", format);
    format();
  });
}

// "Seimbang" dan target gizi spesifik saling meniadakan.
function bindTargets() {
  const targets = Array.from(document.querySelectorAll('input[name="targets"]'));
  const balanced = targets.find((input) => input.value === "seimbang");
  if (!balanced) return;
  const specific = targets.filter((input) => input !== balanced);
  // Mencentang "Seimbang" menghapus target lain; selain itu "Seimbang" aktif hanya jika tidak ada target spesifik.
  const sync = (changed) => {
    if (changed === balanced && balanced.checked) specific.forEach((input) => { input.checked = false; });
    else balanced.checked = !specific.some((input) => input.checked);
  };
  targets.forEach((input) => input.addEventListener("change", () => sync(input)));
  sync();
}

// Menampilkan tombol +/- pada input angka dan menjaga nilainya di antara min dan max.
function bindSteppers() {
  document.querySelectorAll("[data-stepper]").forEach((box) => {
    const input = box.querySelector("input");
    box.querySelectorAll("[data-step]").forEach((button) => {
      button.hidden = false;
      button.addEventListener("click", () => {
        const min = Number(input.min) || 1;
        const max = Number(input.max) || 99;
        const next = (Number(input.value) || min) + Number(button.dataset.step);
        input.value = String(Math.min(max, Math.max(min, next)));
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
  });
}

// Mengubah daftar hari menjadi tab; hari pertama tampil lebih dulu.
function bindDayTabs() {
  document.querySelectorAll("[data-day-tabs]").forEach((tabs) => {
    const buttons = Array.from(tabs.querySelectorAll("[data-day-tab]"));
    const section = tabs.closest("section");
    const panels = Array.from(section.querySelectorAll("[data-day-panel]"));
    if (!buttons.length) return;
    // Menandai tab aktif dan membuat panel hari lain tidak aktif (inert) agar tidak bisa difokus.
    const show = (day) => {
      buttons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.dayTab === day)));
      panels.forEach((panel) => {
        const inactive = panel.dataset.dayPanel !== day;
        panel.classList.toggle("is-inactive", inactive);
        panel.inert = inactive;
      });
    };
    tabs.hidden = false;
    section.classList.add("tabbed");
    buttons.forEach((button) => button.addEventListener("click", () => show(button.dataset.dayTab)));
    show(buttons[0].dataset.dayTab);
  });
}

// Tab Jadwal/Belanja/Gizi/Atur Ulang di rencana aktif; tanpa JS semua bagian tampil berurutan.
function bindPlanTabs() {
  const tabs = document.querySelector("[data-plan-tabs]");
  if (!tabs) return;
  const buttons = Array.from(tabs.querySelectorAll("[data-plan-tab]"));
  const panels = Array.from(document.querySelectorAll("[data-plan-panel]"));
  const show = (name) => {
    buttons.forEach((button) => button.setAttribute("aria-selected", String(button.dataset.planTab === name)));
    panels.forEach((panel) => { panel.hidden = panel.dataset.planPanel !== name; });
  };
  tabs.hidden = false;
  buttons.forEach((button) => button.addEventListener("click", () => show(button.dataset.planTab)));
  show(buttons[0].dataset.planTab);
}

// Chip budget cepat dan kartu pratinjau (porsi, budget, preferensi) mengikuti isi form.
function bindPreview() {
  const form = document.querySelector(".planner-form");
  if (!form) return;
  const budgetEl = form.querySelector('[name="budget"]');
  const servingsEl = form.querySelector('[name="servings"]');
  const presets = Array.from(form.querySelectorAll("[data-budget-preset]"));
  const out = (selector, text) => { const node = document.querySelector(selector); if (node) node.textContent = text; };
  const digits = (value) => Number(String(value || "").replace(/[^\d]/g, "")) || 0;
  const rupiah = (value) => "Rp " + Math.round(value).toLocaleString("id-ID");
  const sync = () => {
    const budget = digits(budgetEl?.value);
    const days = digits(form.querySelector('[name="days"]:checked')?.value) || 1;
    const servings = Math.max(1, digits(servingsEl?.value));
    const meals = form.querySelectorAll('[name="meal_types"]:checked').length;
    const prefs = Array.from(form.querySelectorAll('[name="targets"]:checked'), (box) => box.nextElementSibling?.textContent.trim());
    const avoid = String(form.querySelector('[name="exclude_ingredients"]')?.value || "").split(",").map((term) => term.trim()).filter(Boolean);
    if (avoid.length) prefs.push(`Tanpa ${avoid.join(", ")}`);
    out("[data-stitch-per-day]", budget ? `≈ ${rupiah(budget / (days * servings))} / orang / hari` : "");
    out("[data-stitch-portions]", `${days * servings * meals} porsi (${days} hari × ${meals} makan)`);
    out("[data-stitch-budget]", rupiah(budget));
    out("[data-stitch-prefs]", prefs.join(" · ") || "—");
    presets.forEach((button) => button.classList.toggle("is-active", Number(button.dataset.budgetPreset) === budget));
  };
  presets.forEach((button) => button.addEventListener("click", () => {
    if (!budgetEl) return;
    budgetEl.value = button.dataset.budgetPreset;
    budgetEl.dispatchEvent(new Event("input", { bubbles: true }));
  }));
  form.addEventListener("input", sync);
  form.addEventListener("change", sync);
  // Chip "Hindari" mengubah field tersembunyi tanpa event input.
  form.addEventListener("click", () => setTimeout(sync, 0));
  sync();
}

// Memasang semua perilaku form planner; menandai di sessionStorage jika ada rencana yang bisa disimpan.
export function initPlannerForm() {
  if (document.querySelector("[data-save-plan]")) {
    try { sessionStorage.setItem("takarkuy-planner", "1"); } catch (error) {  }
  }
  bindAsyncSubmit();
  bindRupiahInputs();
  bindTargets();
  bindSteppers();
  bindDayTabs();
  bindPlanTabs();
  bindPreview();
}
