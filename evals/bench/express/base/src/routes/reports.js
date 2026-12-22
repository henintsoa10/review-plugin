const express = require('express');
const db = require('../db');
const { requireAuth } = require('../middleware/auth');
const { formatAmount, sumCents } = require('../utils/money');

const router = express.Router();

router.get('/monthly', requireAuth, async (req, res, next) => {
  try {
    const rows = await db.query(
      "SELECT total_cents FROM invoices WHERE company_id = $1 AND created_at >= date_trunc('month', now())",
      [req.user.companyId]
    );
    res.json({ total: formatAmount(sumCents(rows.map((r) => r.total_cents))) });
  } catch (err) {
    next(err);
  }
});

module.exports = router;
