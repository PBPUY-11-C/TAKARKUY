import assert from "node:assert/strict";
import test from "node:test";
import { initAvoidChips } from "../../../apps/planner/static/planner/avoid_chips.mjs";
import { initPlanDialog } from "../../../apps/planner/static/planner/plan_dialog.mjs";
import { initSavedPlans } from "../../../apps/planner/static/planner/saved_plans.mjs";

class Element {
  constructor() {
    this.listeners = {};
    this.children = [];
    this.dataset = {};
    this.value = "";
    this.hidden = false;
    this.disabled = false;
    this.open = false;
    this.textContent = "";
  }
  get textContent() { return this.text || this.children.map((child) => child.textContent ?? "").join(" "); }
  set textContent(value) { this.text = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  async trigger(name = "click", event = {}) { return this.listeners[name]?.(event); }
  replaceChildren(...rows) { this.children = rows; this.value = ""; }
  append(...rows) { for (const child of rows) { this.children.push(child); if (!this.value && child.value) this.value = child.value; } }
  setAttribute(name, value) { this[name] = value; }
  showModal() { this.open = true; }
  close() { this.open = false; this.listeners.close?.(); }
}

function setup(overBudget = 5000, { pending = false, notes = [], targetsSet = false } = {}) {
  const elements = new Map();
  const get = (id) => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const replace = new Element();
  replace.dataset = { alternativesUrl: "/alternatives/", previewUrl: "/preview/", day: "1", meal: "sarapan", version: "1" };
  const close = new Element();
  const requests = [];
  const redirects = [];
  const proposal = { id: "server-preview", apply_url: "/apply/", before: 10000, after: 15000,
    delta: 5000, budget: overBudget ? 10000 : 20000, over_budget: overBudget, title: "Menu minggu ini",
    days: 2, servings: 1, previous_days: 1, previous_servings: 1,
    schedule: [{ number: 1, meals: [{ label: "Pagi", name: "Menu B", cost: 7000 }], protein: 10, calories: 100 },
      { number: 2, meals: [{ label: "Pagi", name: "Menu C", cost: 8000 }], protein: 12, calories: 120 }],
    summary: [{ key: "protein", label: "Protein", count: 1 }],
    nutrition: { calories: 1174, protein: 62, carbs: 182, fat: 29 },
    shopping_groups: [{ items: [{ name: "<script>test</script>", quantity: "100", cost: 15000 }] }],
    preference_notes: notes, nutrition_targets_set: targetsSet };
  const pendingPreview = pending ? { textContent: JSON.stringify(proposal) } : null;
  const context = {
    URL, document: {
      getElementById: (id) => id === "pending-plan-preview" ? pendingPreview : get(id),
      createElement: () => new Element(),
      querySelector: (selector) => selector.includes("csrfmiddlewaretoken") ? { value: "test-csrf" } : null,
      querySelectorAll: (selector) => selector === "[data-replace-menu]" ? [replace]
        : selector === "[data-close-dialog]" ? [close] : [],
    },
    window: { location: { origin: "http://localhost", pathname: "/elsewhere/", search: "",
      assign: (url) => redirects.push(url), reload: () => redirects.push("reload") } },
    fetch: async (url, options) => {
      requests.push({ url: String(url), options });
      return { ok: true, json: async () => options.method
        ? (String(url) === "/apply/" ? { url: "/planner/?plan=draft" } : proposal)
        : { version: 1, recipes: [{ recipe_code: "B", name: "Menu B" }] } };
    },
  };
  // The modules read document/window/fetch as globals when they run, so point those at the fakes.
  Object.assign(globalThis, context);
  initPlanDialog();
  return { get, replace, close, requests, redirects, context: globalThis, proposal };
}

test("replacement waits for preview and explicit budget approval before applying", async () => {
  const app = setup();
  await app.replace.trigger();
  assert.equal(app.requests.length, 1);
  assert.equal(app.requests[0].options.method, undefined);
  await app.get("request-preview").trigger();
  assert.equal(app.requests.length, 2);
  assert.deepEqual(JSON.parse(app.requests[1].options.body), { action: "replace", version: 1,
    day: 1, meal: "sarapan", recipe: "B" });
  assert.match(app.get("preview-cost").textContent, /Naik/);
  assert.match(app.get("preview-budget").textContent, /Melebihi budget/);
  assert.equal(app.get("budget-increase").hidden, false);
  assert.equal(app.redirects.length, 0);
  app.get("new-budget").value = "16000";
  await app.get("apply-preview").trigger();
  assert.deepEqual(JSON.parse(app.requests[2].options.body), { new_budget: "16000" });
  assert.equal(app.requests[2].options.headers["X-CSRFToken"], "test-csrf");
  assert.deepEqual(app.redirects, ["/planner/?plan=draft"]);
});

test("within-budget saved-plan preview applies without changing the budget", async () => {
  const app = setup(0, { pending: true });
  assert.equal(app.get("budget-increase").hidden, true);
  await app.get("apply-preview").trigger();
  assert.deepEqual(JSON.parse(app.requests[0].options.body), {});
});

test("preview explains relaxed preferences and only shows targeted daily nutrition", () => {
  const plain = setup(0, { pending: true, notes: ["Preferensi 60% dilonggarkan."] });
  assert.match(plain.get("preview-notes").textContent, /60%/);
  assert.doesNotMatch(plain.get("preview-day-note").textContent, /protein/);
  const targeted = setup(0, { pending: true, targetsSet: true });
  assert.match(targeted.get("preview-day-note").textContent, /10 g protein/);
});

test("whole-plan proposal is titled, shows what changed, and pages through days", async () => {
  const app = setup(0, { pending: true });
  assert.equal(app.get("preview-title").textContent, "Ganti semua menu");
  assert.equal(app.get("preview-eyebrow").textContent, "Menu minggu ini");
  assert.match(app.get("preview-chips").children[0].textContent, /1 → 2 hari/);
  assert.match(app.get("preview-schedule").children[0].textContent, /Menu B/);
  const tabs = app.get("preview-day-tabs").children;
  assert.equal(tabs.length, 2);
  await tabs[1].trigger();
  assert.match(app.get("preview-schedule").children[0].textContent, /Menu C/);
  assert.equal(tabs[1]["aria-pressed"], "true");
  assert.match(app.get("preview-summary").children[0].textContent, /Protein/);
  assert.match(app.get("picker-total").textContent, /2 hari · 2 menu/);
});

test("changing selected replacement invalidates the previous proposal", async () => {
  const app = setup();
  await app.replace.trigger();
  await app.get("request-preview").trigger();
  await app.get("replacement-recipe").trigger("change");
  assert.equal(app.get("preview-result").hidden, true);
  await app.get("apply-preview").trigger();
  assert.equal(app.requests.length, 2);
});

test("closing during alternatives fetch ignores the late response", async () => {
  const app = setup();
  let finish;
  app.context.fetch = () => new Promise((resolve) => { finish = resolve; });
  const pending = app.replace.trigger();
  await app.close.trigger();
  finish({ ok: true, json: async () => ({ version: 1, recipes: [{ recipe_code: "B", name: "B" }] }) });
  await pending;
  assert.equal(app.get("plan-dialog").open, false);
  assert.equal(app.get("replacement-picker").hidden, true);
});

test("receipt/ingredient names render as plain text, not HTML", () => {
  const app = setup(5000, { pending: true });
  assert.match(app.get("preview-shopping").children[0].textContent, /<script>test<\/script>/);
  assert.equal(app.get("preview-shopping").children[0].innerHTML, undefined);
});

test("within-budget replacement applies the server quote straight away", async () => {
  const app = setup(0);
  app.replace.dataset.total = "99000";
  app.replace.dataset.budget = "150000";
  await app.replace.trigger();
  assert.match(app.get("picker-total").textContent, /Total belanja jadi/);
  await app.get("replacement-recipe").trigger("change", { target: { value: "B" } });
  await app.get("request-preview").trigger();
  assert.deepEqual(JSON.parse(app.requests[1].options.body), { action: "replace", version: 1,
    day: 1, meal: "sarapan", recipe: "B" });
  assert.deepEqual(JSON.parse(app.requests[2].options.body), {});
  assert.deepEqual(app.redirects, ["/planner/?plan=draft"]);
});

test("a destination differing only by #fragment reloads instead of silently staying", async () => {
  const app = setup(0, { pending: true });
  app.context.window.location.pathname = "/planner/";
  app.context.window.location.search = "?plan=draft";
  await app.get("apply-preview").trigger();
  assert.deepEqual(app.redirects, ["reload"]);
  assert.equal(app.context.window.location.hash, "");
});

test("deleting a saved plan hides it at once and puts it back when the server refuses", async () => {
  const counter = { textContent: "2" };
  const list = { rows: [], insertBefore(row) { this.rows.push(row); }, querySelector: () => null };
  const row = { parentElement: list, nextSibling: null, remove() { list.rows = list.rows.filter((item) => item !== row); } };
  list.rows.push(row);
  const remove = new Element();
  remove.dataset = { title: "Minggu ini", url: "/delete/", version: "3", planId: "p1" };
  remove.closest = () => row;
  const feedback = new Element();
  let answer;
  Object.assign(globalThis, {
    document: {
      getElementById: () => feedback,
      querySelector: (selector) => selector.includes("csrfmiddlewaretoken") ? { value: "test-csrf" } : null,
      querySelectorAll: (selector) => selector === "[data-delete-plan]" ? [remove]
        : selector === "[data-saved-count]" ? [counter] : [],
    },
    window: { confirm: () => true },
    TakarKuy: { confirm: async () => true, toast() {}, flash() {} },
    fetch: () => new Promise((resolve) => { answer = resolve; }),
  });
  initSavedPlans();
  const pending = remove.trigger();
  await Promise.resolve();
  assert.deepEqual(list.rows, []);
  assert.equal(counter.textContent, "1");
  answer({ ok: false, status: 409, json: async () => ({ error: "Rencana berubah di tab lain." }) });
  await pending;
  assert.deepEqual(list.rows, [row]);
  assert.equal(counter.textContent, "2");
  assert.equal(feedback.textContent, "Rencana berubah di tab lain.");
});

test("an avoided ingredient typed without pressing Tambah is still submitted", () => {
  const field = new Element(); const chips = new Element(); const count = new Element(); const form = new Element();
  Object.assign(field, { id: "avoid", value: "udang", form, after(node) { this.adder = node; } });
  const box = { querySelector: (selector) => selector.startsWith("input[name") ? field
    : selector === "[data-avoid-chips]" ? chips : selector === "[data-avoid-count]" ? count : null };
  globalThis.document = { querySelectorAll: () => [box], createElement: () => new Element() };
  initAvoidChips();
  field.adder.children[0].value = "telur, Udang";
  form.trigger("submit");
  assert.equal(field.value, "udang, telur");
});
