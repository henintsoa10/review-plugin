// Montants stockés en centimes (entiers).
function formatAmount(cents, currency = 'EUR') {
  return new Intl.NumberFormat('fr-FR', { style: 'currency', currency }).format(cents / 100);
}

function sumCents(values) {
  return values.reduce((total, value) => total + value, 0);
}

module.exports = { formatAmount, sumCents };
