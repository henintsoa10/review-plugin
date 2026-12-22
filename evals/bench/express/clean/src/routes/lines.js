const express = require('express');
const db = require('../db');
const { requireAuth, requireCompanyAccess } = require('../middleware/auth');
const { formatAmount, sumCents } = require('../utils/money');

const router = express.Router({ mergeParams: true });

// Lignes d'une facture de l'entreprise de l'utilisateur, avec leur total.
router.get('/:id/lines', requireAuth, requireCompanyAccess, async (req, res, next) => {
  try {
    const lines = await db.query(
      'SELECT id, label, amount_cents FROM invoice_lines WHERE invoice_id = $1 ORDER BY id',
      [req.invoice.id]
    );
    const totalCents = sumCents(lines.map((line) => line.amount_cents));
    res.json({
      lines: lines.map((line) => ({ ...line, amount: formatAmount(line.amount_cents) })),
      total: formatAmount(totalCents),
    });
  } catch (err) {
    next(err);
  }
});

module.exports = router;
