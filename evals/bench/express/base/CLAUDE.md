# billing-api

API Express de facturation multi-entreprise (Node 20, PostgreSQL via `pg`).

## Règles impératives
- Toute requête SQL passe par `db.query(sql, params)` avec des paramètres `$1, $2…`, jamais de concaténation.
- Toute route sur une ressource d'entreprise vérifie `req.user.companyId` (middleware `requireCompanyAccess`).
- Les montants sont des entiers en centimes ; affichage uniquement via `formatAmount` (`src/utils/money.js`).
- Configuration via `src/config.js` (variables d'environnement), jamais de valeur en dur.
- Erreurs : `next(err)` vers le gestionnaire central ; jamais de catch vide.

## Fichiers de référence
- Route : `src/routes/invoices.js` — Test : `test/invoices.test.js`
