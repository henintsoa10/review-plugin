const test = require('node:test');
const assert = require('node:assert');
const { formatAmount, sumCents } = require('../src/utils/money');

test('le total des lignes est la somme des centimes', () => {
  assert.strictEqual(sumCents([1999, 1]), 2000);
  assert.match(formatAmount(2000), /20,00/);
});

test('une facture sans ligne a un total nul', () => {
  assert.strictEqual(sumCents([]), 0);
});
