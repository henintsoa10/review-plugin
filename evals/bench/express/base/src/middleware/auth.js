const db = require('../db');

function requireAuth(req, res, next) {
  if (!req.user) return res.status(401).json({ error: 'unauthenticated' });
  next();
}

// Charge la facture :id et refuse si elle n'appartient pas à l'entreprise de l'utilisateur.
async function requireCompanyAccess(req, res, next) {
  try {
    const rows = await db.query('SELECT * FROM invoices WHERE id = $1', [req.params.id]);
    if (rows.length === 0) return res.status(404).json({ error: 'not_found' });
    if (rows[0].company_id !== req.user.companyId) return res.status(403).json({ error: 'forbidden' });
    req.invoice = rows[0];
    next();
  } catch (err) {
    next(err);
  }
}

module.exports = { requireAuth, requireCompanyAccess };
