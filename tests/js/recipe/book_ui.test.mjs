import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('../../../apps/recipe/static/recipe/book.js', import.meta.url), 'utf8').replace(/^import .*;\n/, '');
class Element {
  constructor() { this.dataset = {}; this.children = []; this.listeners = {}; this.controls = new Map(); this.value = ''; this.disabled = false; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  async trigger(type = 'click') { await this.listeners[type]?.({preventDefault() {}}); }
  querySelector(key) { if (!this.controls.has(key)) this.controls.set(key, new Element()); return this.controls.get(key); }
  querySelectorAll() { return [this.querySelector('[type=submit]')]; }
  append(...elements) { this.children.push(...elements); }
  replaceChildren(...elements) { this.children = elements; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  getAttribute() { return 'false'; }
  set innerHTML(value) { throw new Error(`Unsafe HTML: ${value}`); }
}
function setup({emptyPage = false, missingCsrf = false} = {}) {
  const elements = new Map();
  const get = selector => { if (!elements.has(selector)) elements.set(selector, new Element()); return elements.get(selector); };
  if (!emptyPage) {
    get('#recipe-detail').dataset = {code: 'TEST', servings: '2', favoriteUrl: '/recipes/favorite/'};
  }
  const favoriteRemove = new Element();
  favoriteRemove.dataset = {removeFavorite: 'RECIPE', url: '/recipes/favorite/'};
  let next = {favorite: true};
  const requests = [];
  let key = 0;
  let reloads = 0;
  const querySelector = selector => {
    if (missingCsrf && selector.includes('csrfmiddlewaretoken')) return null;
    if (emptyPage && selector === '#recipe-detail') return null;
    return get(selector);
  };
  runInNewContext(script, {
    document: {
      querySelector,
      querySelectorAll: selector => selector === '[data-remove-favorite]' ? [favoriteRemove] : [],
      createElement: () => new Element(),
    },
    crypto: {randomUUID: () => `key-${++key}`}, location: {reload: () => reloads++},
    fetch: async (url, options) => {
      requests.push({url, payload: JSON.parse(options.body)});
      if (next instanceof Error) throw next;
      return {ok: true, json: async () => next};
    }});
  return {get, requests, favoriteRemove, setNext: value => { next = value; }, reloads: () => reloads};
}
test('empty recipe results initialize favorite controls if a CSRF field is absent', () => {
  const ui = setup({emptyPage: true, missingCsrf: true});

  assert.equal(typeof ui.favoriteRemove.listeners.click, 'function');
});
test('favorite button toggles the current recipe and reloads', async () => {
  const ui = setup();
  await ui.get('#favorite-button').trigger();
  assert.deepEqual(ui.requests.at(-1), {url: '/recipes/favorite/', payload: {recipe_code: 'TEST', favorite: true}});
  assert.equal(ui.reloads(), 1);
});
test('removing a favorite from the sidebar posts favorite false', async () => {
  const ui = setup();
  await ui.favoriteRemove.trigger();
  assert.deepEqual(ui.requests.at(-1), {url: '/recipes/favorite/', payload: {recipe_code: 'RECIPE', favorite: false}});
});
