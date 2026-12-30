import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {runInNewContext} from "node:vm";
import {createActionKeyStore, locationExpiry, isAISuggestion, correctionConsent} from "../../../apps/pantry/static/pantry/batch_actions.mjs";
import {storagePreview} from "../../../apps/pantry/static/pantry/storage_preview.mjs";

const script = readFileSync(new URL("../../../apps/pantry/static/pantry/pantry.js", import.meta.url), "utf8").replace(/^import .*;\n/gm, "");
class Element {
  constructor() { this.listeners = {}; this.dataset = {}; this.value = ""; this.textContent = ""; this.hidden = false; this.disabled = false; this.children = []; this.classList = {toggle() {}}; this.controls = new Map(); this.style = {}; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  append(...children) { for (const child of children) { child.parentElement = this; this.children.push(child); } }
  setAttribute() {}
  async trigger(name = "click") { return this.listeners[name]?.({currentTarget: this}); }
  querySelector(selector) { const found = this.querySelectorAll(selector)[0]; if (found) return found; if (!this.controls.has(selector)) this.controls.set(selector, new Element()); return this.controls.get(selector); }
  querySelectorAll(selector) {
    const descendants = this.children.flatMap(child => child instanceof Element ? [child, ...child.querySelectorAll("*")] : []);
    return descendants.filter(child => selector === "*" ||
      (selector === "tr[data-draft]" && "draft" in child.dataset) ||
      (selector === "[data-field]" && "field" in child.dataset) ||
      (selector === "input, select" && (child.type || child.dataset.field)) ||
      (selector.startsWith(".") && child.className === selector.slice(1)) ||
      (selector.startsWith('[data-field="') && child.dataset.field === selector.slice(13, -2)));
  }
  checkValidity() { return true; }
  replaceChildren(...children) { this.children = children; }
  remove() { this.removed = true; }
}
function setup({scan = false} = {}) {
  const elements = new Map();
  const get = (id) => { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); };
  const row = new Element();
  row.dataset = {pantryItem: "1", version: "1"};
  for (const [selector, value] of Object.entries({"[data-pantry-location]": "suhu_ruang", "[data-pantry-expiry]": "2026-10-06", "[data-expiry-source]": "manual", "[data-edit-name]": "Bayam", "[data-edit-quantity]": "100", "[data-edit-unit]": "g", "[data-edit-category]": "sayur_buah", "[data-edit-ingredient]": "ING-BAYAM"})) row.querySelector(selector).value = value;
  get("pantry-storage-data").textContent = JSON.stringify({1: {options: {freezer: {estimated_expires_on: "2026-10-20", message: "Estimasi"}}}});
  const requests = [];
  get("receipt-file").dataset.geminiFallback = scan ? "true" : "false";
  get("receipt-file").files = [{type: "image/jpeg", size: 10, name: "receipt.jpg"}];
  get("ocr-unit-options").options = [];
  let next = {ok: true, data: {version: 2, location: "suhu_ruang", expiry_source: "manual", estimated_expires_on: "2026-10-06", message: "Tersimpan"}};
  const context = {createActionKeyStore, locationExpiry, isAISuggestion, correctionConsent, storagePreview, needsGeminiFallback: () => true, parseReceiptText: () => [{name: "BYM", quantity: 1, unit: "g"}], URL: {createObjectURL: () => "blob:test", revokeObjectURL() {}}, crypto: {randomUUID: () => `key-${requests.length}`},
    document: {getElementById: get, createElement: () => new Element(), createTextNode: text => ({textContent: text}), querySelector: () => ({value: "csrf"}), querySelectorAll: () => row.removed ? [] : [row]},
    window: {Tesseract: {createWorker: async () => ({recognize: async () => ({data: {text: "BYM", confidence: 50}})})}, addEventListener() {}, confirm: () => true, TakarKuy: {confirm: async () => true, toast() {}, flash() {}}, location: {reload() {}}},
    fetch: async (url, options) => { requests.push({url, options}); return {ok: next.ok, json: async () => next.data}; },
    setInterval: () => 0, clearInterval() {}, performance: {now: () => 0},
  };
  runInNewContext(script, context);
  return {row, requests, get, context, response: (ok, data) => {next = {ok, data};}};
}

function setupExpiryFilter(expiryDates) {
  const filter = {
    value: "all",
    listeners: {},
    addEventListener(name, fn) {
      this.listeners[name] = fn;
    },
    async trigger(name = "change") {
      return this.listeners[name]?.({ currentTarget: this });
    },
  };

  const result = { textContent: "" };

  const items = expiryDates.map((expiryDate) => ({
    dataset: expiryDate === undefined
      ? {}
      : { expiryDate },
    hidden: false,
  }));

  const context = {
    Date,
    document: {
      readyState: "complete",
      getElementById(id) {
        if (id === "expiry-filter") return filter;
        if (id === "expiry-filter-result") return result;
        return null;
      },
      querySelectorAll() {
        return items;
      },
      addEventListener() {},
    },
  };

  const start = script.indexOf(
    "(() => {\n  function initExpiryFilter()"
  );

  if (start === -1) {
    throw new Error("IIFE filter kedaluwarsa tidak ditemukan di pantry.js");
  }

  const closing = "\n})();";
  const end = script.indexOf(closing, start);

  if (end === -1) {
    throw new Error("Penutup IIFE filter kedaluwarsa tidak ditemukan");
  }

  runInNewContext(
    script.slice(start, end + closing.length),
    context
  );

  return { filter, result, items };
}

function expiryDateOffset(days) {
  const date = new Date();
  date.setHours(0, 0, 0, 0);
  date.setDate(date.getDate() + days);

  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");

  return `${year}-${month}-${day}`;
}


test("combined photo rows do not request name suggestions and keep raw for consent", () => {
  const app = setup();
  app.context.showDraftItems([{raw: "BYM", name: "Bayam", quantity: 1, unit: "g", ingredient_code: "ING-BAYAM", method: "ai_foto_perlu_periksa"}], {photoAttempted: true, photoSucceeded: true});
  assert.equal(app.requests.length, 0);
  const draft = app.get("draft-rows").children[0];
  assert.equal(draft.dataset.originalName, "BYM");
  assert.equal(draft.dataset.ingredientCode, "ING-BAYAM");
  // Hasil AI ditampilkan apa adanya tanpa label "dibaca AI".
  assert.equal(draft.querySelector(".name-suggestion").hidden, true);
});

test("photo failure or empty result only permits local name matching", async () => {
  const app = setup();
  app.response(true, {suggestions: []});
  app.context.showDraftItems([{name: "BYM", quantity: 1, unit: "g"}], {photoAttempted: true, photoSucceeded: false});
  await Promise.resolve();
  assert.equal(app.requests.length, 1);
  assert.equal(JSON.parse(app.requests[0].options.body).allow_llm, false);
});

test("actual low-confidence scan sends one photo, never a text-AI request afterwards", async () => {
  for (const outcome of ["success", "empty", "failure"]) {
    const app = setup({scan: true});
    app.response(outcome !== "failure", outcome === "success" ? {items: [{raw: "BYM", name: "Bayam", quantity: 1, unit: "g", ingredient_code: "ING-BAYAM", method: "ai_foto_perlu_periksa"}]} : {items: [], error: "Provider unavailable"});
    app.context.FormData = class { append() {} };
    await app.get("receipt-file").trigger("change");
    assert.equal(app.requests.filter(request => request.url === "/pantry/ocr-fallback/").length, 1);
    const suggestions = app.requests.filter(request => request.url === "/pantry/suggestions/");
    if (outcome === "success") assert.equal(suggestions.length, 0);
    else {
      assert.equal(suggestions.length, 1);
      assert.equal(JSON.parse(suggestions[0].options.body).allow_llm, false);
    }
  }
});

test("pantry UI preserves a manual date when storage location changes", async () => {
  const app = setup();
  app.row.querySelector("[data-pantry-location]").value = "freezer";
  await app.row.querySelector("[data-pantry-location]").trigger("change");
  assert.equal(app.row.querySelector("[data-pantry-expiry]").value, "2026-10-06");
});

test("save sends version, full editable fields and retry-stable operation key", async () => {
  const app = setup();
  app.response(false, {error: "Muat ulang stok"});
  await app.row.querySelector(".save-pantry-details").trigger();
  await app.row.querySelector(".save-pantry-details").trigger();
  const first = JSON.parse(app.requests[0].options.body);
  const again = JSON.parse(app.requests[1].options.body);
  assert.equal(first.version, 1);
  assert.equal(first.quantity, "100");
  assert.equal(first.ingredient_code, "ING-BAYAM");
  assert.equal(first.operation_key, again.operation_key);
  assert.match(app.row.querySelector(".pantry-edit .row-feedback").textContent, /Muat ulang/);
  assert.equal(app.row.dataset.version, "1");
  app.response(true, {version: 2, location: "freezer", expiry_source: "manual", estimated_expires_on: "2026-10-06", message: "Tersimpan"});
  await app.row.querySelector(".save-pantry-details").trigger();
  assert.equal(app.row.dataset.version, 2);
});

test("typing a new name lets the server re-match the catalog instead of unlinking", async () => {
  const app = setup();
  app.row.querySelector("[data-edit-name]").value = "bayam segar";
  await app.row.querySelector("[data-edit-name]").trigger("input");
  await app.row.querySelector(".save-pantry-details").trigger();
  assert.equal("ingredient_code" in JSON.parse(app.requests[0].options.body), false);
});

test("choosing 'Belum terhubung' after a rename still unlinks", async () => {
  const app = setup();
  app.row.querySelector("[data-edit-name]").value = "bayam segar";
  await app.row.querySelector("[data-edit-name]").trigger("input");
  app.row.querySelector("[data-edit-ingredient]").value = "";
  await app.row.querySelector("[data-edit-ingredient]").trigger("change");
  await app.row.querySelector(".save-pantry-details").trigger();
  assert.equal(JSON.parse(app.requests[0].options.body).ingredient_code, "");
});

test("delete carries a version and key", async () => {
  const app = setup();
  await app.row.querySelector(".delete-pantry-item").trigger();
  const body = JSON.parse(app.requests[0].options.body);
  assert.equal(body.version, 1);
  assert.ok(body.operation_key);
  assert.equal(app.row.removed, true);
});

test("cached AI autofill has an AI label and saving does not imply confirmation", async () => {
  const app = setup();
  const draft = app.context.addDraftRow({name: "BYM", quantity: 1, unit: "g"});
  draft.isConnected = true;
  app.response(true, {suggestions: [{raw_name: "BYM", suggested_name: "Bayam", ingredient_code: "ING-BAYAM", method: "ai_cache_perlu_periksa"}]});
  await app.context.suggestRows([{name: "BYM"}], 0);
  assert.match(draft.querySelector(".name-suggestion").textContent, /dengan AI/);
  assert.equal(draft.querySelector(".confirm-name").checked, undefined);
  app.response(true, {saved: 1});
  await app.get("save-draft").trigger();
  const item = JSON.parse(app.requests.at(-1).options.body).items[0];
  assert.equal(item.name, "Bayam");
  assert.equal(item.accepted, false);
  assert.equal(item.user_edited, false);
  draft.querySelector(".confirm-name").checked = true;
  await app.get("save-draft").trigger();
  assert.equal(JSON.parse(app.requests.at(-1).options.body).items[0].accepted, true);
});

test("editing a suggested name clears old consent and sends actual edit metadata", async () => {
  const app = setup();
  const draft = app.context.addDraftRow({name: "BYM", quantity: 1, unit: "g"});
  draft.dataset.ingredientCode = "ING-BAYAM";
  draft.querySelector(".confirm-name").checked = true;
  draft.querySelector('[data-field="name"]').value = "Bayam";
  await draft.querySelector('[data-field="name"]').trigger("input");
  assert.equal(draft.querySelector(".confirm-name").checked, false);
  app.response(true, {saved: 1});
  await app.get("save-draft").trigger();
  const item = JSON.parse(app.requests.at(-1).options.body).items[0];
  assert.equal(item.user_edited, true);
  assert.equal(item.accepted, false);
  assert.equal(item.ingredient_code, undefined);
});

test("expiry filter shows only expired items", () => {
  const { filter, items, result } = setupExpiryFilter([
    expiryDateOffset(-2),
    expiryDateOffset(0),
    expiryDateOffset(5),
    undefined,
  ]);

  assert.equal(items.every((item) => !item.hidden), true);
  assert.equal(result.textContent, "Menampilkan 4 dari 4 bahan.");
});

test("expiry filter shows items expiring within seven days", async () => {
  const { filter, items, result } = setupExpiryFilter([
    expiryDateOffset(-2),
    expiryDateOffset(0),
    expiryDateOffset(5),
    undefined,
  ]);

  filter.value = "expired";
  await filter.trigger();

  assert.deepEqual(
    items.map((item) => item.hidden),
    [false, true, true, true]
  );
  assert.equal(result.textContent, "Menampilkan 1 dari 4 bahan.");
});

test("expiry filter shows items with unknown expiry dates", async () => {
  const { filter, items, result } = setupExpiryFilter([
    expiryDateOffset(-1),
    expiryDateOffset(0),
    expiryDateOffset(7),
    expiryDateOffset(8),
  ]);

  filter.value = "next7";
  await filter.trigger();

  assert.deepEqual(
    items.map((item) => item.hidden),
    [true, false, false, true]
  );
  assert.equal(result.textContent, "Menampilkan 2 dari 4 bahan.");
});

test("expiry filter updates when the selection changes", async () => {
  const { filter, items, result } = setupExpiryFilter([
    expiryDateOffset(3),
    undefined,
    "",
    "2026-02-30",
  ]);

  filter.value = "unknown";
  await filter.trigger();

  assert.deepEqual(
    items.map((item) => item.hidden),
    [true, false, false, false]
  );
  assert.equal(result.textContent, "Menampilkan 3 dari 4 bahan.");
});

test("expiry filter updates when the selection changes", async () => {
  const { filter, items, result } = setupExpiryFilter([
    expiryDateOffset(-1),
    expiryDateOffset(3),
    undefined,
  ]);

  filter.value = "expired";
  await filter.trigger();

  assert.deepEqual(
    items.map((item) => item.hidden),
    [false, true, true]
  );

  filter.value = "all";
  await filter.trigger();

  assert.deepEqual(
    items.map((item) => item.hidden),
    [false, false, false]
  );
  assert.equal(result.textContent, "Menampilkan 3 dari 3 bahan.");
});

test("expiry filter shows zero when no items match", async () => {
  const { filter, items, result } = setupExpiryFilter([
    expiryDateOffset(3),
    expiryDateOffset(8),
  ]);

  filter.value = "expired";
  await filter.trigger();

  assert.deepEqual(
    items.map((item) => item.hidden),
    [true, true]
  );
  assert.equal(result.textContent, "Menampilkan 0 dari 2 bahan.");
});

test("decimal comma is sent as a dot and the row summary follows the new date", async () => {
  const app = setup();
  app.row.querySelector("[data-edit-quantity]").value = "62,5";
  const near = expiryDateOffset(6);
  app.row.querySelector("[data-pantry-expiry]").value = near;
  app.response(true, {version: 2, location: "suhu_ruang", expiry_source: "manual", estimated_expires_on: near, message: "Tersimpan"});
  await app.row.querySelector(".save-pantry-details").trigger();
  assert.equal(JSON.parse(app.requests[0].options.body).quantity, "62.5");
  assert.match(app.row.querySelector("[data-sum-qty]").textContent, /^62,5 /);
  // Filter "7 hari" dan badge harus sepakat dengan hitungan server.
  assert.equal(app.row.dataset.expiryDate, near);
  assert.equal(app.row.dataset.tone, "warn");
});

test("dropped connection and expired session give an actionable message", async () => {
  const app = setup();
  const save = () => app.row.querySelector(".save-pantry-details").trigger();
  const shown = () => app.row.querySelector(".pantry-edit .row-feedback").textContent;
  app.context.fetch = async () => { throw new TypeError("Failed to fetch"); };
  await save();
  assert.match(shown(), /Koneksi terputus/);
  app.context.fetch = async () => ({ok: false, status: 403, json: async () => { throw new SyntaxError("<"); }});
  await save();
  assert.match(shown(), /Muat ulang halaman/);
});
