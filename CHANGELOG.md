# Changelog

## 1.0.0 — 2026-12-22

Première version.
- `/review-gate:audit` : audit en lecture seule, passes internes jusqu'à convergence, checklist
  fermée de 63 contrôles, vérification de chaque problème, rapport unique avec empreinte.
- `/review-gate:fix` : correction en un lot, vérification des corrections et des régressions
  qu'elles introduisent, au plus 2 boucles.
- `/review-gate:init` : configuration versionnée par projet et carte d'architecture.
- Moteur déterministe `scripts/rg.py`, garde de lecture seule `scripts/guard.py`, tests et banc
  d'évaluation (rappel, faux positifs, stabilité).
