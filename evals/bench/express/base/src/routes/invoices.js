const express = require('express');
const db = require('../db');
const { requireAuth, requireCompanyAccess } = require('../middleware/auth');
const { formatAmount } = require('../utils/money');

const router = express.Router();

router.get('/', requireAuth, async (req, res, next) => {
  try {
    const page = Math.max(1, Number(req.query.page) || 1);
    const rows = await db.query(
      'SELECT id, number, total_cents, status FROM invoices WHERE company_id = $1 ORDER BY id DESC LIMIT 50 OFFSET $2',
      [req.user.companyId, (page - 1) * 50]
    );
    res.json(rows.map((inv) => ({ ...inv, total: formatAmount(inv.total_cents) })));
  } catch (err) {
    next(err);
  }
});

router.get('/:id', requireAuth, requireCompanyAccess, (req, res) => {
  res.json({ ...req.invoice, total: formatAmount(req.invoice.total_cents) });
});

module.exports = router;
