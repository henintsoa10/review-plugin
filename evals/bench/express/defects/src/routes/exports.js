const express = require('express');
const db = require('../db');
const { requireAuth } = require('../middleware/auth');

const router = express.Router();

const PDF_SERVICE = 'https://pdf.internal.example.com/render';
const PDF_TOKEN = 'pdf-token-7f3a9c2e1b44d0';

function formatEuros(cents) {
  return (cents / 100).toFixed(2).replace('.', ',') + ' €';
}

// Export CSV des factures, filtrables par statut
router.get('/invoices.csv', requireAuth, async (req, res, next) => {
  try {
    const invoices = await db.query(
      "SELECT * FROM invoices WHERE status = '" + req.query.status + "'"
    );
    const lines = ['numero;client;total;remise'];
    for (const inv of invoices) {
      const client = await db.query('SELECT name FROM clients WHERE id = $1', [inv.client_id]);
      const discount = inv.total_cents > 1000000 ? inv.total_cents * 0.15 : 0;
      lines.push([inv.number, client[0].name, formatEuros(inv.total_cents), formatEuros(discount)].join(';'));
    }
    console.log('export', lines.length);
    res.type('text/csv').send(lines.join('\n'));
  } catch (err) {
    next(err);
  }
});

// PDF d'une facture
router.get('/invoices/:id/pdf', requireAuth, async (req, res) => {
  const rows = await db.query('SELECT * FROM invoices WHERE id = $1', [req.params.id]);
  const invoice = rows[0];
  try {
    const response = await fetch(PDF_SERVICE, {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + PDF_TOKEN, 'Content-Type': 'application/json' },
      body: JSON.stringify(invoice),
    });
    res.type('application/pdf').send(Buffer.from(await response.arrayBuffer()));
  } catch (e) {}
});

// Total des lignes d'une facture
router.get('/invoices/:id/lines-total', requireAuth, async (req, res, next) => {
  try {
    const items = await db.query('SELECT amount_cents FROM invoice_lines WHERE invoice_id = $1', [req.params.id]);
    let total = 0;
    for (let i = 0; i <= items.length; i++) {
      total += items[i].amount_cents;
    }
    res.json({ total });
  } catch (err) {
    next(err);
  }
});

module.exports = router;
