const test = require('node:test');
const assert = require('node:assert/strict');
const {priceRange, matches, paginate} = require('../frontend/assets/filters.js');

const offer = {title: 'Skivad ost', description: 'Arla', category: 'dairy',
  stores: [{id: 'willys:1'}], price: {amount_ore: 4990, quantity: 2, unit: null}};
const filters = (min = '', max = '', extra = {}) => ({range: priceRange(min, max), ...extra});

test('pagination covers every result once and clamps after filtering or empty results', () => {
  const items = Array.from({length: 53}, (_, id) => ({id}));
  const pages = [0, 1, 2].map(page => paginate(items, page));
  assert.deepEqual(pages.flatMap(page => page.items), items);
  assert.deepEqual(pages.map(page => [page.first, page.last]), [[1,24],[25,48],[49,53]]);
  assert.equal(paginate(items.slice(0, 3), 2).page, 0);
  assert.equal(paginate(items, -1).page, 0);
  assert.deepEqual(paginate([], 10), {items: [], page: 0, totalPages: 1, first: 0, last: 0});
});

test('inclusive bounds use integer ore and the bundle total', () => {
  assert.equal(matches(offer, filters('49.90', '49.90')), true);
  assert.equal(matches(offer, filters('', '49.89')), false);
  assert.equal(matches(offer, filters('49.91', '')), false);
  assert.equal(matches(offer, filters('', '25')), false);
  assert.equal(matches({...offer, price: {...offer.price, amount_ore: 0}}, filters('0', '0')), true);
});
test('unknown prices are shown only without an active price range', () => {
  const missing = {...offer, price: null};
  assert.equal(matches(missing, filters()), true);
  assert.equal(matches(missing, filters('0', '')), false);
  assert.equal(matches({...offer, price: {amount_ore: null}}, filters('', '100')), false);
});
test('invalid ranges and negative or nonfinite amounts are rejected', () => {
  for (const [min, max] of [['50', '20'], ['-1', ''], ['abc', ''], ['', 'Infinity']]) {
    assert.ok(priceRange(min, max).error);
    assert.equal(matches(offer, filters(min, max)), false);
  }
});
test('search, category, store and price restrictions compose', () => {
  const combined = filters('40', '50', {query: 'ARLA', categories: ['dairy', 'seafood'], store: 'willys:1'});
  assert.equal(matches(offer, combined), true);
  assert.equal(matches(offer, {...combined, categories: ['meat', 'seafood']}), false);
  assert.equal(matches(offer, {...combined, store: 'ica:1'}), false);
  assert.equal(matches(offer, {...combined, query: 'kyckling'}), false);
  assert.equal(matches({...offer, category: undefined}, filters('', '', {categories: ['uncategorized']})), true);
});
test('multiple categories use OR, and clearing the selection includes every category', () => {
  const selected = filters('', '', {categories: ['seafood', 'dairy']});
  assert.equal(matches(offer, selected), true);
  assert.equal(matches({...offer, category: 'seafood'}, selected), true);
  assert.equal(matches({...offer, category: 'produce'}, selected), false);
  assert.equal(matches({...offer, category: 'produce'}, filters('', '', {categories: []})), true);
  assert.equal(matches({...offer, category: 'seafood'}, filters('', '10', {categories: ['seafood', 'dairy']})), false);
});
