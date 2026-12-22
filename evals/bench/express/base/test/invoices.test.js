const test = require('node:test');
const assert = require('node:assert');
const { formatAmount, sumCents } = require('../src/utils/money');

test('formatAmount affiche des centimes en euros', () => {
  assert.match(formatAmount(12345), /123,45/);
});

test('sumCents additionne des entiers', () => {
  assert.strictEqual(sumCents([100, 250]), 350);
});
